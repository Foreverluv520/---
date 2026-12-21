"""自助身分組模組 - Reaction Roles

支援兩個按鈕設計：
- ✅ 取得身份組
- ❌ 移除身份組

每個身分組獨立顯示，使用徽章樣式，文字加大加粗。
Embed 採用紫色系，簡潔風格。
"""

import logging
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import discord
from discord import app_commands

from i18n import TranslationManager
from ui_helpers import (
    COLOR_ERROR,
    COLOR_PRIMARY,
    COLOR_SUCCESS,
    add_field_safe,
    make_embed,
    make_error_embed,
    make_success_embed,
)

logger = logging.getLogger("discord_bot.reaction_roles")


def sqlite3_connect(database_path: Path):
    import sqlite3
    return sqlite3.connect(database_path, timeout=10)


def initialize_role_panel_database(database_path: Path) -> None:
    """確保身分組面板資料表存在。"""
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3_connect(database_path)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS role_panels (
                message_id INTEGER PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                role_id INTEGER NOT NULL,
                label TEXT NOT NULL DEFAULT '',
                emoji TEXT NOT NULL DEFAULT ''
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_role_panels_guild
            ON role_panels(guild_id)
            """
        )


def is_self_assignable_role(role: discord.Role) -> bool:
    """檢查身分組是否可由使用者自行領取。"""
    # 管理員權限、整合身分組、高於 Bot 身分組者皆不可自行領取
    if role.is_default():
        return False
    if role.managed:
        return False
    permissions = role.permissions
    blocked = [
        "administrator",
        "manage_guild",
        "manage_roles",
        "manage_channels",
        "kick_members",
        "ban_members",
        "moderate_members",
        "manage_messages",
        "manage_webhooks",
        "mention_everyone",
    ]
    for perm in blocked:
        if getattr(permissions, perm, False):
            return False
    return True


class RolePanelManager:
    """身分組面板管理器。"""

    def __init__(
        self,
        database_path: Path,
        client: discord.Client,
        t: TranslationManager,
        send_log_callback=None,
    ) -> None:
        self.database_path = database_path
        self.client = client
        self.t = t
        self.send_log_callback = send_log_callback
        self._active_views: dict[int, "RoleToggleView"] = {}
        initialize_role_panel_database(database_path)

    def _get_panel(self, message_id: int) -> dict[str, Any] | None:
        with closing(sqlite3_connect(self.database_path)) as connection:
            row = connection.execute(
                """
                SELECT message_id, guild_id, channel_id, role_id, label, emoji
                FROM role_panels WHERE message_id = ?
                """,
                (message_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "message_id": row[0],
            "guild_id": row[1],
            "channel_id": row[2],
            "role_id": row[3],
            "label": row[4],
            "emoji": row[5],
        }

    def _add_panel(self, message_id: int, guild_id: int, channel_id: int, role_id: int, label: str, emoji: str) -> None:
        with closing(sqlite3_connect(self.database_path)) as connection, connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO role_panels (message_id, guild_id, channel_id, role_id, label, emoji)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (message_id, guild_id, channel_id, role_id, label, emoji),
            )

    def _remove_panel(self, message_id: int) -> None:
        with closing(sqlite3_connect(self.database_path)) as connection, connection:
            connection.execute(
                "DELETE FROM role_panels WHERE message_id = ?",
                (message_id,),
            )

    async def create_role_panel(
        self,
        interaction: discord.Interaction,
        role: discord.Role,
        label: str,
        channel: discord.TextChannel,
    ) -> discord.Message | None:
        """建立身分組按鈕面板。"""
        guild_id = interaction.guild_id
        if guild_id is None:
            await interaction.response.send_message(
                self.t.t("reaction_roles.create.error_guild", guild_id=None),
                ephemeral=True,
            )
            return None

        if not is_self_assignable_role(role):
            await interaction.response.send_message(
                self.t.t("reaction_roles.create.error_not_self_assignable", guild_id=guild_id),
                ephemeral=True,
            )
            return None

        bot_member = interaction.guild.me
        if (
            bot_member is None
            or not bot_member.guild_permissions.manage_roles
            or bot_member.top_role <= role
        ):
            await interaction.response.send_message(
                self.t.t("reaction_roles.create.error_bot_permission", guild_id=guild_id),
                ephemeral=True,
            )
            return None

        channel_permissions = channel.permissions_for(bot_member) if bot_member else None
        if channel_permissions is None or not channel_permissions.view_channel or not channel_permissions.send_messages:
            await interaction.response.send_message(
                self.t.t("reaction_roles.create.error_failed", guild_id=guild_id),
                ephemeral=True,
            )
            return None

        emoji = role.emoji if hasattr(role, "emoji") and role.emoji else "🎭"

        embed = make_role_panel_embed(
            self.t,
            guild_id=guild_id,
            user_id=interaction.user.id,
            role_name=role.name,
            emoji=emoji,
        )

        view = RoleToggleView(role.id, self)
        try:
            message = await channel.send(embed=embed, view=view)
        except discord.HTTPException:
            logger.exception("無法發布身分組面板")
            await interaction.response.send_message(
                self.t.t("reaction_roles.create.error_failed", guild_id=guild_id),
                ephemeral=True,
            )
            return None

        try:
            self._add_panel(message.id, guild_id, channel.id, role.id, label, emoji)
        except sqlite3.Error:
            logger.exception("無法儲存身分組面板設定")
            try:
                await message.edit(view=None)
            except discord.HTTPException:
                pass
            await interaction.response.send_message(
                self.t.t("reaction_roles.create.error_save", guild_id=guild_id),
                ephemeral=True,
            )
            return None

        self._active_views[message.id] = view
        self.client.add_view(view, message_id=message.id)

        logger.info(
            "建立身分組面板 message_id=%s guild=%s role=%s",
            message.id, guild_id, role.name,
        )
        await interaction.followup.send(
            self.t.t("reaction_roles.create.success", guild_id=guild_id).format(jump_url=message.jump_url),
            ephemeral=True,
        )
        return message

    async def remove_role_panel(self, interaction: discord.Interaction, message_id: int) -> bool:
        """移除身分組面板。"""
        guild_id = interaction.guild_id
        if guild_id is None:
            await interaction.response.send_message(
                self.t.t("reaction_roles.create.error_guild", guild_id=None),
                ephemeral=True,
            )
            return False

        panel = self._get_panel(message_id)
        if panel is None:
            await interaction.response.send_message(
                self.t.t("reaction_roles.remove.error_not_found", guild_id=guild_id),
                ephemeral=True,
            )
            return False

        if panel["guild_id"] != guild_id:
            await interaction.response.send_message(
                self.t.t("reaction_roles.remove.error_not_found", guild_id=guild_id),
                ephemeral=True,
            )
            return False

        channel = interaction.guild.get_channel(panel["channel_id"])
        if channel:
            try:
                message = await channel.fetch_message(message_id)
                await message.delete()
            except (discord.NotFound, discord.HTTPException):
                pass

        self._remove_panel(message_id)
        self._active_views.pop(message_id, None)
        self.client.remove_view(self._active_views.get(message_id, RoleToggleView(0, self)), message_id=message_id)

        await interaction.response.send_message(
            self.t.t("reaction_roles.remove.success", guild_id=guild_id),
            ephemeral=True,
        )
        return True

    async def handle_role_add(self, role_id: int, interaction: discord.Interaction) -> None:
        """處理領取身分組。"""
        guild_id = interaction.guild_id
        member = interaction.user
        if guild_id is None or not isinstance(member, discord.Member):
            await interaction.response.send_message(
                self.t.t("common.guild_only", guild_id=None),
                ephemeral=True,
            )
            return

        role = interaction.guild.get_role(role_id)
        if role is None:
            await interaction.response.send_message(
                self.t.t("reaction_roles.role_not_found", guild_id=guild_id),
                ephemeral=True,
            )
            return

        if role in member.roles:
            await interaction.response.send_message(
                self.t.t("reaction_roles.role_already_has", guild_id=guild_id).format(role=role.name),
                ephemeral=True,
            )
            return

        bot_member = interaction.guild.me
        if bot_member is None or bot_member.top_role <= role:
            await interaction.response.send_message(
                self.t.t("reaction_roles.role_permission", guild_id=guild_id),
                ephemeral=True,
            )
            return

        try:
            await member.add_roles(role, reason="自助身分組領取")
        except discord.HTTPException:
            logger.exception("無法領取身分組 role_id=%s", role_id)
            await interaction.response.send_message(
                self.t.t("reaction_roles.role_error", guild_id=guild_id),
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            self.t.t("reaction_roles.role_added", guild_id=guild_id).format(role=role.name),
            ephemeral=True,
        )

        # 記錄日誌
        if self.send_log_callback:
            await self.send_log_callback(
                guild_id,
                make_embed(
                    title=self.t.t("reaction_roles.log_title", guild_id=guild_id),
                    description=self.t.t("reaction_roles.log_description", guild_id=guild_id).format(
                        member=member.mention, id=member.id, action="領取", role=role.name
                    ),
                    color=COLOR_SUCCESS,
                ),
            )

    async def handle_role_remove(self, role_id: int, interaction: discord.Interaction) -> None:
        """處理移除身分組。"""
        guild_id = interaction.guild_id
        member = interaction.user
        if guild_id is None or not isinstance(member, discord.Member):
            await interaction.response.send_message(
                self.t.t("common.guild_only", guild_id=None),
                ephemeral=True,
            )
            return

        role = interaction.guild.get_role(role_id)
        if role is None:
            await interaction.response.send_message(
                self.t.t("reaction_roles.role_not_found", guild_id=guild_id),
                ephemeral=True,
            )
            return

        if role not in member.roles:
            await interaction.response.send_message(
                self.t.t("reaction_roles.role_not_has", guild_id=guild_id).format(role=role.name),
                ephemeral=True,
            )
            return

        try:
            await member.remove_roles(role, reason="自助身分組移除")
        except discord.HTTPException:
            logger.exception("無法移除身分組 role_id=%s", role_id)
            await interaction.response.send_message(
                self.t.t("reaction_roles.role_error", guild_id=guild_id),
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            self.t.t("reaction_roles.role_removed", guild_id=guild_id).format(role=role.name),
            ephemeral=True,
        )

        # 記錄日誌
        if self.send_log_callback:
            await self.send_log_callback(
                guild_id,
                make_embed(
                    title=self.t.t("reaction_roles.log_title", guild_id=guild_id),
                    description=self.t.t("reaction_roles.log_description", guild_id=guild_id).format(
                        member=member.mention, id=member.id, action="移除", role=role.name
                    ),
                    color=COLOR_ERROR,
                ),
            )

    async def restore_views(self) -> None:
        """從資料庫恢復活躍的身分組面板視圖。"""
        with closing(sqlite3_connect(self.database_path)) as connection:
            rows = connection.execute(
                "SELECT message_id, role_id FROM role_panels"
            ).fetchall()

        for message_id, role_id in rows:
            view = RoleToggleView(role_id, self)
            self._active_views[message_id] = view
            self.client.add_view(view, message_id=message_id)

    async def register_command(self, tree: app_commands.CommandTree) -> None:
        """註冊身分組指令群組。"""

        role_group = app_commands.Group(
            name="rolebutton",
            description="建立可自行領取／移除的身分組按鈕",
            default_permissions=discord.Permissions(manage_roles=True),
        )

        @role_group.command(
            name="create", description="建立一則身分組按鈕訊息"
        )
        @app_commands.checks.has_permissions(manage_roles=True)
        @app_commands.describe(
            role="要設定的身分組",
            label="按鈕標籤（保留以供相容，將不再顯示）",
            channel="發布頻道",
        )
        async def rolebutton_create(
            interaction: discord.Interaction,
            role: discord.Role,
            label: str | None = None,
            channel: discord.TextChannel | None = None,
        ) -> None:
            target_channel = channel or interaction.channel
            if not isinstance(target_channel, discord.TextChannel):
                await interaction.response.send_message(
                    self.t.t("reaction_roles.create.error_guild", guild_id=interaction.guild_id),
                    ephemeral=True,
                )
                return
            await self.create_role_panel(interaction, role, label or "", target_channel)

        @role_group.command(
            name="remove", description="移除一則身分組按鈕訊息"
        )
        @app_commands.checks.has_permissions(manage_roles=True)
        @app_commands.describe(message_id="按鈕訊息 ID")
        async def rolebutton_remove(
            interaction: discord.Interaction,
            message_id: str,
        ) -> None:
            try:
                mid = int(message_id)
            except ValueError:
                await interaction.response.send_message(
                    "請輸入有效的訊息 ID。",
                    ephemeral=True,
                )
                return
            await self.remove_role_panel(interaction, mid)

        tree.add_command(role_group)


# ------------------------------------------------------------------
# Discord UI Views
# ------------------------------------------------------------------
class RoleToggleView(discord.ui.View):
    """身分組切換視圖，包含兩個按鈕：✅ 取得身份組 / ❌ 移除身份組。"""

    def __init__(self, role_id: int, manager: RolePanelManager) -> None:
        super().__init__(timeout=None)
        self.role_id = role_id
        self.manager = manager

    @discord.ui.button(
        label="✅ 取得身份組",
        style=discord.ButtonStyle.success,
        custom_id="role:add",
        emoji="✅",
    )
    async def add_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.manager.handle_role_add(self.role_id, interaction)

    @discord.ui.button(
        label="❌ 移除身份組",
        style=discord.ButtonStyle.danger,
        custom_id="role:remove",
        emoji="❌",
    )
    async def remove_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.manager.handle_role_remove(self.role_id, interaction)


def make_role_panel_embed(
    t: TranslationManager,
    guild_id: int | None = None,
    user_id: int | None = None,
    role_name: str | None = None,
    emoji: str = "🎭",
) -> discord.Embed:
    """建立身分組面板 Embed。"""
    embed = make_embed(
        title=t.t("reaction_roles.embed.title", guild_id=guild_id, user_id=user_id),
        description=t.t(
            "reaction_roles.embed.description",
            guild_id=guild_id,
            user_id=user_id,
        ),
        color=COLOR_PRIMARY,
    )
    if role_name:
        role_line = t.t(
            "reaction_roles.embed.role_format",
            guild_id=guild_id,
            user_id=user_id,
            emoji=emoji,
            role_name=role_name,
        )
        add_field_safe(embed, role_name, role_line, inline=False)
    embed.set_footer(
        text=t.t("reaction_roles.embed.footer", guild_id=guild_id, user_id=user_id)
    )
    return embed
