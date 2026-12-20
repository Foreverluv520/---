import asyncio
import logging
import sqlite3
import time
from collections.abc import Sequence
from collections import defaultdict, deque
from contextlib import closing
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands


DEFAULT_THRESHOLD = 3
DEFAULT_WINDOW_SECONDS = 10
ALERT_COOLDOWN_SECONDS = 30
GUILD_SECURITY_FIELDS = (
    "verification_level",
    "explicit_content_filter",
    "mfa_level",
    "system_channel_id",
    "rules_channel_id",
    "public_updates_channel_id",
)


def has_security_sensitive_guild_change(
    before: discord.Guild,
    after: discord.Guild,
) -> bool:
    return any(
        getattr(before, field, None) != getattr(after, field, None)
        for field in GUILD_SECURITY_FIELDS
    )


def initialize_antinuke_database(database_path: Path) -> None:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database_path)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS antinuke_settings (
                guild_id INTEGER PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 1,
                threshold INTEGER NOT NULL DEFAULT 3,
                window_seconds INTEGER NOT NULL DEFAULT 10
            )
            """
        )


def _read_settings(database_path: Path, guild_id: int) -> tuple[bool, int, int]:
    with closing(sqlite3.connect(database_path, timeout=10)) as connection, connection:
        connection.execute(
            "INSERT OR IGNORE INTO antinuke_settings (guild_id) VALUES (?)",
            (guild_id,),
        )
        enabled, threshold, window_seconds = connection.execute(
            """
            SELECT enabled, threshold, window_seconds
            FROM antinuke_settings WHERE guild_id = ?
            """,
            (guild_id,),
        ).fetchone()
    return bool(enabled), threshold, window_seconds


def _save_settings(
    database_path: Path,
    guild_id: int,
    enabled: bool,
    threshold: int,
    window_seconds: int,
) -> None:
    if not 2 <= threshold <= 10:
        raise ValueError("偵測次數需介於 2 到 10。")
    if not 5 <= window_seconds <= 60:
        raise ValueError("偵測時間需介於 5 到 60 秒。")
    with closing(sqlite3.connect(database_path, timeout=10)) as connection, connection:
        connection.execute(
            """
            INSERT INTO antinuke_settings (
                guild_id, enabled, threshold, window_seconds
            ) VALUES (?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                enabled = excluded.enabled,
                threshold = excluded.threshold,
                window_seconds = excluded.window_seconds
            """,
            (guild_id, int(enabled), threshold, window_seconds),
        )


def register_antinuke(
    client: commands.Bot,
    database_path: Path,
    logger: logging.Logger,
    send_log,
    make_log_embed,
    admin_command_name: str = "admin",
) -> None:
    actor_events: dict[tuple[int, int], deque[float]] = defaultdict(deque)
    last_alert: dict[tuple[int, int], float] = {}
    seen_audit_entries: dict[int, float] = {}

    async def find_executor(
        guild: discord.Guild,
        target_id: int | None,
        action: discord.AuditLogAction,
        window_seconds: int,
    ) -> discord.User | discord.Member | None:
        bot_member = guild.me
        if bot_member is None or not bot_member.guild_permissions.view_audit_log:
            logger.warning(
                "Anti-nuke cannot inspect guild=%s: View Audit Log permission missing",
                guild.id,
            )
            return None

        for attempt in range(5):
            try:
                async for entry in guild.audit_logs(limit=5, action=action):
                    target = entry.target
                    if (
                        target_id is not None
                        and getattr(target, "id", None) != target_id
                    ):
                        continue
                    age = (discord.utils.utcnow() - entry.created_at).total_seconds()
                    if age < -2 or age > window_seconds + 3:
                        continue
                    if entry.id in seen_audit_entries:
                        return None
                    seen_audit_entries[entry.id] = time.time()
                    if len(seen_audit_entries) > 5000:
                        cutoff = time.time() - 120
                        for seen_id, seen_at in tuple(seen_audit_entries.items()):
                            if seen_at < cutoff:
                                del seen_audit_entries[seen_id]
                    return entry.user
            except discord.Forbidden:
                logger.warning(
                    "Anti-nuke cannot inspect audit log for guild=%s",
                    guild.id,
                )
                return None
            except discord.HTTPException as error:
                logger.error(
                    "Anti-nuke audit log request failed (HTTP %s)",
                    error.status,
                )
                return None
            if attempt < 4:
                await asyncio.sleep(0.75)
        return None

    async def inspect_action(
        guild: discord.Guild,
        target_id: int | None,
        action: discord.AuditLogAction,
        description: str,
    ) -> None:
        try:
            enabled, threshold, window_seconds = _read_settings(
                database_path,
                guild.id,
            )
        except sqlite3.Error:
            logger.exception("Could not read anti-nuke settings")
            return
        if not enabled:
            return

        actor = await find_executor(guild, target_id, action, window_seconds)
        if actor is None or actor.id == guild.owner_id:
            return
        if client.user is not None and actor.id == client.user.id:
            return

        now = time.time()
        key = (guild.id, actor.id)
        events = actor_events[key]
        events.append(now)
        while events and events[0] < now - window_seconds:
            events.popleft()
        if len(events) < threshold:
            return
        if now - last_alert.get(key, 0) < ALERT_COOLDOWN_SECONDS:
            return

        last_alert[key] = now
        logger.warning(
            "Anti-nuke alert guild=%s actor=%s actions=%s/%s seconds",
            guild.id,
            actor.id,
            len(events),
            window_seconds,
        )
        embed = make_log_embed(
            "反核爆警報",
            f"執行者：{actor.mention}（ID：`{actor.id}`）\n"
            f"最近 {window_seconds} 秒內偵測到 {len(events)} 次高風險管理操作。\n"
            f"最近操作：{description}\n"
            "目前採通知模式，沒有自動處罰或變更伺服器設定。",
        )
        delivered = await send_log(guild.id, embed)
        if not delivered:
            logger.warning(
                "Anti-nuke alert has no working webhook for guild=%s",
                guild.id,
            )

    async def channel_created(channel: discord.abc.GuildChannel) -> None:
        await inspect_action(
            channel.guild,
            channel.id,
            discord.AuditLogAction.channel_create,
            "建立頻道",
        )

    async def channel_deleted(channel: discord.abc.GuildChannel) -> None:
        await inspect_action(
            channel.guild,
            channel.id,
            discord.AuditLogAction.channel_delete,
            "刪除頻道",
        )

    async def channel_updated(
        before: discord.abc.GuildChannel,
        after: discord.abc.GuildChannel,
    ) -> None:
        if before.overwrites != after.overwrites:
            await inspect_action(
                after.guild,
                after.id,
                discord.AuditLogAction.channel_update,
                "修改頻道權限",
            )

    async def role_created(role: discord.Role) -> None:
        await inspect_action(
            role.guild,
            role.id,
            discord.AuditLogAction.role_create,
            "建立身分組",
        )

    async def role_deleted(role: discord.Role) -> None:
        await inspect_action(
            role.guild,
            role.id,
            discord.AuditLogAction.role_delete,
            "刪除身分組",
        )

    async def role_updated(before: discord.Role, after: discord.Role) -> None:
        if before.permissions != after.permissions:
            await inspect_action(
                after.guild,
                after.id,
                discord.AuditLogAction.role_update,
                "修改身分組權限",
            )

    async def member_banned(
        guild: discord.Guild,
        user: discord.User,
    ) -> None:
        await inspect_action(
            guild,
            user.id,
            discord.AuditLogAction.ban,
            "封鎖成員",
        )

    async def member_removed(member: discord.Member) -> None:
        await inspect_action(
            member.guild,
            member.id,
            discord.AuditLogAction.kick,
            "踢出成員",
        )

    async def member_roles_updated(
        before: discord.Member,
        after: discord.Member,
    ) -> None:
        if before.roles != after.roles:
            await inspect_action(
                after.guild,
                after.id,
                discord.AuditLogAction.member_role_update,
                "修改成員身分組",
            )

    async def bot_joined(member: discord.Member) -> None:
        if member.bot:
            await inspect_action(
                member.guild,
                member.id,
                discord.AuditLogAction.bot_add,
                "新增機器人",
            )

    async def guild_updated(
        before: discord.Guild,
        after: discord.Guild,
    ) -> None:
        if has_security_sensitive_guild_change(before, after):
            await inspect_action(
                after,
                after.id,
                discord.AuditLogAction.guild_update,
                "修改伺服器安全設定",
            )

    async def channel_webhooks_updated(
        channel: discord.abc.GuildChannel,
    ) -> None:
        for action, description in (
            (discord.AuditLogAction.webhook_create, "建立 Webhook"),
            (discord.AuditLogAction.webhook_update, "修改 Webhook"),
            (discord.AuditLogAction.webhook_delete, "刪除 Webhook"),
        ):
            await inspect_action(channel.guild, None, action, description)

    async def guild_integrations_updated(guild: discord.Guild) -> None:
        for action, description in (
            (discord.AuditLogAction.integration_create, "新增伺服器整合"),
            (discord.AuditLogAction.integration_update, "修改伺服器整合"),
            (discord.AuditLogAction.integration_delete, "移除伺服器整合"),
        ):
            await inspect_action(guild, None, action, description)

    async def guild_emojis_updated(
        guild: discord.Guild,
        before: Sequence[discord.Emoji],
        after: Sequence[discord.Emoji],
    ) -> None:
        old_emojis = {emoji.id: emoji for emoji in before}
        new_emojis = {emoji.id: emoji for emoji in after}
        for emoji_id in old_emojis.keys() - new_emojis.keys():
            await inspect_action(
                guild,
                emoji_id,
                discord.AuditLogAction.emoji_delete,
                "刪除伺服器表情符號",
            )
        for emoji_id in new_emojis.keys() - old_emojis.keys():
            await inspect_action(
                guild,
                emoji_id,
                discord.AuditLogAction.emoji_create,
                "建立伺服器表情符號",
            )
        for emoji_id in old_emojis.keys() & new_emojis.keys():
            if any(
                getattr(old_emojis[emoji_id], field, None)
                != getattr(new_emojis[emoji_id], field, None)
                for field in ("name", "roles", "available")
            ):
                await inspect_action(
                    guild,
                    emoji_id,
                    discord.AuditLogAction.emoji_update,
                    "修改伺服器表情符號",
                )

    async def guild_stickers_updated(
        guild: discord.Guild,
        before: Sequence[discord.GuildSticker],
        after: Sequence[discord.GuildSticker],
    ) -> None:
        old_stickers = {sticker.id: sticker for sticker in before}
        new_stickers = {sticker.id: sticker for sticker in after}
        for sticker_id in old_stickers.keys() - new_stickers.keys():
            await inspect_action(
                guild,
                sticker_id,
                discord.AuditLogAction.sticker_delete,
                "刪除伺服器貼圖",
            )
        for sticker_id in new_stickers.keys() - old_stickers.keys():
            await inspect_action(
                guild,
                sticker_id,
                discord.AuditLogAction.sticker_create,
                "建立伺服器貼圖",
            )
        for sticker_id in old_stickers.keys() & new_stickers.keys():
            if any(
                getattr(old_stickers[sticker_id], field, None)
                != getattr(new_stickers[sticker_id], field, None)
                for field in ("name", "description", "tags", "format")
            ):
                await inspect_action(
                    guild,
                    sticker_id,
                    discord.AuditLogAction.sticker_update,
                    "修改伺服器貼圖",
                )

    client.add_listener(channel_created, "on_guild_channel_create")
    client.add_listener(channel_deleted, "on_guild_channel_delete")
    client.add_listener(channel_updated, "on_guild_channel_update")
    client.add_listener(role_created, "on_guild_role_create")
    client.add_listener(role_deleted, "on_guild_role_delete")
    client.add_listener(role_updated, "on_guild_role_update")
    client.add_listener(member_banned, "on_member_ban")
    client.add_listener(member_removed, "on_member_remove")
    client.add_listener(member_roles_updated, "on_member_update")
    client.add_listener(bot_joined, "on_member_join")
    client.add_listener(guild_updated, "on_guild_update")
    client.add_listener(channel_webhooks_updated, "on_webhooks_update")
    client.add_listener(
        guild_integrations_updated,
        "on_guild_integrations_update",
    )
    client.add_listener(guild_emojis_updated, "on_guild_emojis_update")
    client.add_listener(guild_stickers_updated, "on_guild_stickers_update")

    class SettingsModal(discord.ui.Modal, title="反核爆偵測設定"):
        threshold = discord.ui.TextInput(
            label="警報次數（2 到 10）",
            max_length=2,
        )
        window = discord.ui.TextInput(
            label="時間範圍秒數（5 到 60）",
            max_length=2,
        )

        def __init__(
            self,
            enabled: bool,
            current_threshold: int,
            current_window: int,
        ) -> None:
            super().__init__()
            self.enabled = enabled
            self.threshold.default = str(current_threshold)
            self.window.default = str(current_window)

        async def on_submit(self, interaction: discord.Interaction) -> None:
            if not _is_admin(interaction) or interaction.guild_id is None:
                await interaction.response.send_message(
                    "此設定只允許具備「管理伺服器」權限的成員使用。",
                    ephemeral=True,
                )
                return
            try:
                _save_settings(
                    database_path,
                    interaction.guild_id,
                    self.enabled,
                    int(self.threshold.value),
                    int(self.window.value),
                )
            except ValueError as error:
                await interaction.response.send_message(
                    str(error),
                    ephemeral=True,
                )
                return
            await interaction.response.send_message(
                "已儲存反核爆偵測門檻。偵測到異常時只會通知，不會自動處罰。",
                ephemeral=True,
            )

    class AdminPanel(discord.ui.View):
        def __init__(self, owner_id: int) -> None:
            super().__init__(timeout=180)
            self.owner_id = owner_id

        async def interaction_check(self, interaction: discord.Interaction) -> bool:
            if interaction.user.id != self.owner_id:
                await interaction.response.send_message(
                    "此管理面板只屬於開啟它的管理員。",
                    ephemeral=True,
                )
                return False
            if not _is_admin(interaction):
                await interaction.response.send_message(
                    "你需要「管理伺服器」權限。",
                    ephemeral=True,
                )
                return False
            return True

        @discord.ui.button(label="調整警報門檻", style=discord.ButtonStyle.primary)
        async def edit_settings(
            self,
            interaction: discord.Interaction,
            _button: discord.ui.Button,
        ) -> None:
            _ = _button
            if interaction.guild_id is None:
                await interaction.response.send_message(
                    "此面板只能在伺服器中使用。",
                    ephemeral=True,
                )
                return
            enabled, threshold, window_seconds = _read_settings(
                database_path,
                interaction.guild_id,
            )
            await interaction.response.send_modal(
                SettingsModal(enabled, threshold, window_seconds)
            )

        @discord.ui.button(label="切換偵測", style=discord.ButtonStyle.secondary)
        async def toggle(
            self,
            interaction: discord.Interaction,
            _button: discord.ui.Button,
        ) -> None:
            _ = _button
            if interaction.guild_id is None:
                await interaction.response.send_message(
                    "此面板只能在伺服器中使用。",
                    ephemeral=True,
                )
                return
            enabled, threshold, window_seconds = _read_settings(
                database_path,
                interaction.guild_id,
            )
            _save_settings(
                database_path,
                interaction.guild_id,
                not enabled,
                threshold,
                window_seconds,
            )
            state = "已啟用" if not enabled else "已停用"
            await interaction.response.send_message(
                f"反核爆警報{state}。只有管理員可以切換。",
                ephemeral=True,
            )

    def _is_admin(interaction: discord.Interaction) -> bool:
        return bool(
            interaction.guild is not None
            and interaction.permissions.manage_guild
        )

    @client.tree.command(
        name=admin_command_name,
        description="開啟伺服器安全管理面板",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def antinuke_admin(interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message(
                "此設定只能在伺服器中使用。",
                ephemeral=True,
            )
            return
        enabled, threshold, window_seconds = _read_settings(
            database_path,
            interaction.guild_id,
        )
        state = "啟用" if enabled else "停用"
        await interaction.response.send_message(
            f"反核爆偵測目前**{state}**：{window_seconds} 秒內 "
            f"{threshold} 次高風險操作觸發警報。只會通知，不會自動處罰。\n"
            "警報使用此伺服器已設定的 `/log`。",
            view=AdminPanel(interaction.user.id),
            ephemeral=True,
        )
