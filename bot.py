import asyncio
import json
import logging
import os
import random
import re
import sqlite3
import time
import uuid
from collections.abc import Iterable
from contextlib import closing
from datetime import timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import urlsplit

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

from antinuke import initialize_antinuke_database, register_antinuke
from community_features import register_community_features
from rpg_features import initialize_rpg_database, register_rpg_features


PROJECT_DIR = Path(__file__).resolve().parent
DATA_DIR = PROJECT_DIR / "data"
LOG_DIR = PROJECT_DIR / "logs"
load_dotenv(PROJECT_DIR / ".env")

WEBHOOK_URL_PATTERN = re.compile(r"^/api/webhooks/\d+/[^/]+/?$")
TOKEN_PLACEHOLDER = "REPLACE_WITH_DISCORD_BOT_TOKEN"
BOT_COUNT = 3
ROLE_BUTTON_BLOCKED_PERMISSIONS = (
    "administrator",
    "manage_guild",
    "manage_roles",
    "manage_channels",
    "kick_members",
    "ban_members",
    "moderate_members",
    "manage_messages",
    "manage_webhooks",
    "manage_nicknames",
    "manage_threads",
    "manage_events",
    "create_events",
    "manage_emojis_and_stickers",
    "move_members",
    "mute_members",
    "deafen_members",
    "view_guild_insights",
    "view_audit_log",
    "mention_everyone",
)
PRESENCE_STATUSES = {
    "online": discord.Status.online,
    "idle": discord.Status.idle,
    "dnd": discord.Status.dnd,
    "invisible": discord.Status.invisible,
}


def bot_key(number: int) -> str:
    return f"bot{number}"


def webhook_config_path(number: int) -> Path:
    return DATA_DIR / bot_key(number) / "webhook_config.json"


def welcome_config_path(number: int) -> Path:
    return DATA_DIR / bot_key(number) / "welcome_config.json"


def presence_config_path(number: int) -> Path:
    return DATA_DIR / bot_key(number) / "presence_config.json"


def rpg_database_path(number: int) -> Path:
    return DATA_DIR / bot_key(number) / "rpg.sqlite3"


def bot3_database_path() -> Path:
    return DATA_DIR / "bot3" / "features.sqlite3"


def community_database_path() -> Path:
    return DATA_DIR / "bot3" / "community.sqlite3"


def select_reroll_winners(
    entries: Iterable[int],
    previous_winners: Iterable[int],
    winner_count: int,
) -> list[int]:
    if winner_count < 1:
        raise ValueError("中獎人數必須大於 0。")
    eligible = sorted(set(entries) - set(previous_winners))
    return random.SystemRandom().sample(
        eligible,
        min(winner_count, len(eligible)),
    )


def parse_snowflake(value: str) -> int | None:
    if not value.isascii() or not value.isdecimal() or len(value) > 19:
        return None
    snowflake = int(value)
    if not 0 < snowflake <= 2**63 - 1:
        return None
    return snowflake


def message_edit_has_changed(
    before: discord.Message,
    after: discord.Message,
) -> bool:
    return (
        before.content != after.content
        or before.edited_at != after.edited_at
    )


def get_logger(number: int) -> logging.Logger:
    key = bot_key(number)
    logger = logging.getLogger(f"discord_bot.{key}")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    if not logger.handlers:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s"
        )
        file_handler = RotatingFileHandler(
            LOG_DIR / f"{key}.log",
            maxBytes=2_000_000,
            backupCount=5,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
        logger.addHandler(console_handler)

    return logger


def load_webhooks(number: int, logger: logging.Logger) -> dict[str, str]:
    path = webhook_config_path(number)
    if not path.exists() and number == 1:
        legacy_path = PROJECT_DIR / "webhook_config.json"
        if legacy_path.exists():
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                legacy_content = legacy_path.read_text(encoding="utf-8")
                json.loads(legacy_content)
                path.write_text(legacy_content, encoding="utf-8")
            except (OSError, json.JSONDecodeError) as error:
                raise RuntimeError(f"無法遷移 {legacy_path}") from error
            logger.info("Migrated the existing webhook configuration to %s", path)

    if not path.exists():
        return {}

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"無法讀取 {path}") from error

    if not isinstance(data, dict) or not all(
        isinstance(guild_id, str) and isinstance(url, str)
        for guild_id, url in data.items()
    ):
        raise RuntimeError(f"{path} 格式錯誤")
    return data


def save_webhooks(number: int, webhooks: dict[str, str]) -> None:
    path = webhook_config_path(number)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(".tmp")
    temporary_path.write_text(
        json.dumps(webhooks, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary_path.replace(path)


def load_channel_config(number: int, logger: logging.Logger) -> dict[str, str]:
    path = welcome_config_path(number)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"無法讀取 {path}") from error
    if not isinstance(data, dict) or not all(
        isinstance(guild_id, str) and isinstance(channel_id, str)
        for guild_id, channel_id in data.items()
    ):
        raise RuntimeError(f"{path} 格式錯誤")
    logger.info("Loaded welcome channel configuration for %s", len(data))
    return data


def load_presence_config(number: int) -> dict[str, str | None]:
    path = presence_config_path(number)
    if not path.exists():
        return {"status": "online", "activity": "/ping"}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"無法讀取 {path}") from error
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("status"), str)
        or data["status"] not in PRESENCE_STATUSES
        or (
            data.get("activity") is not None
            and not isinstance(data.get("activity"), str)
        )
        or (
            isinstance(data.get("activity"), str)
            and len(data["activity"]) > 128
        )
    ):
        raise RuntimeError(f"{path} 格式錯誤")
    return {
        "status": data["status"],
        "activity": data.get("activity"),
    }


def save_channel_config(number: int, channels: dict[str, str]) -> None:
    path = welcome_config_path(number)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(".tmp")
    temporary_path.write_text(
        json.dumps(channels, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary_path.replace(path)


def save_presence_config(number: int, settings: dict[str, str | None]) -> None:
    path = presence_config_path(number)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(".tmp")
    temporary_path.write_text(
        json.dumps(settings, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary_path.replace(path)


def initialize_bot3_database() -> None:
    path = bot3_database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS giveaways (
                giveaway_id TEXT PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                message_id INTEGER,
                prize TEXT NOT NULL,
                winner_count INTEGER NOT NULL,
                ends_at REAL NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                winners_json TEXT NOT NULL DEFAULT '[]',
                announced_at REAL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS giveaway_entries (
                giveaway_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                PRIMARY KEY (giveaway_id, user_id)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS role_panels (
                message_id INTEGER PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                role_id INTEGER NOT NULL,
                label TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS giveaway_winner_history (
                giveaway_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                PRIMARY KEY (giveaway_id, user_id)
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_giveaways_due
            ON giveaways (ends_at)
            WHERE status = 'active'
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_giveaways_unannounced
            ON giveaways (giveaway_id)
            WHERE status = 'completed' AND announced_at IS NULL
            """
        )
        schema_version = connection.execute("PRAGMA user_version").fetchone()[0]
        if schema_version < 1:
            completed_giveaways = connection.execute(
                """
                SELECT giveaway_id, winners_json
                FROM giveaways
                WHERE status = 'completed'
                """,
            ).fetchall()
            for giveaway_id, winners_json in completed_giveaways:
                try:
                    winners = [int(user_id) for user_id in json.loads(winners_json)]
                except (json.JSONDecodeError, TypeError, ValueError):
                    logging.getLogger("discord_bot.bot3").warning(
                        "Invalid stored giveaway winners id=%s",
                        giveaway_id,
                    )
                    continue
                connection.executemany(
                    """
                    INSERT OR IGNORE INTO giveaway_winner_history (
                        giveaway_id, user_id
                    ) VALUES (?, ?)
                    """,
                    [(giveaway_id, user_id) for user_id in winners],
                )
            connection.execute("PRAGMA user_version = 1")


def is_self_assignable_role(role: discord.Role) -> bool:
    if role.id == role.guild.id or role.managed:
        return False
    return not any(
        getattr(role.permissions, permission)
        for permission in ROLE_BUTTON_BLOCKED_PERMISSIONS
    )


def validate_webhook_url(url: str) -> None:
    parsed = urlsplit(url)
    try:
        port = parsed.port
    except ValueError as error:
        raise ValueError("請提供有效的 Discord Webhook URL。") from error
    if (
        parsed.scheme != "https"
        or parsed.hostname not in {"discord.com", "discordapp.com"}
        or port is not None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or not WEBHOOK_URL_PATTERN.fullmatch(parsed.path)
    ):
        raise ValueError("請提供有效的 Discord Webhook URL。")


def get_token(number: int) -> str | None:
    token = os.getenv(f"DISCORD_TOKEN_{number}", "").strip()
    if token == TOKEN_PLACEHOLDER:
        token = ""
    if number == 1 and not token:
        token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token or token == TOKEN_PLACEHOLDER:
        return None
    return token


def create_bot(number: int) -> commands.Bot:
    logger = get_logger(number)
    webhook_config = load_webhooks(number, logger)
    presence_settings = load_presence_config(number)
    welcome_channels = (
        load_channel_config(number, logger) if number == 3 else {}
    )
    if number == 2:
        initialize_rpg_database(rpg_database_path(number))
    if number == 1:
        initialize_antinuke_database(DATA_DIR / "bot1" / "antinuke.sqlite3")
    if number == 3:
        initialize_bot3_database()

    intents = discord.Intents.default()
    intents.members = True

    class ConfiguredBot(commands.Bot):
        async def setup_hook(self) -> None:
            application = self.application
            if application is not None and self.owner_id is None and not self.owner_ids:
                if application.team is not None:
                    self.owner_ids = {
                        member.id
                        for member in application.team.members
                        if member.role
                        in {
                            discord.TeamMemberRole.admin,
                            discord.TeamMemberRole.developer,
                        }
                    }
                elif application.owner is not None:
                    self.owner_id = application.owner.id
            await self.tree.sync()
            logger.info("Global slash commands synced; propagation may take up to an hour")

    client = ConfiguredBot(command_prefix="!", intents=intents)

    class BotOwnerCheckFailure(app_commands.CheckFailure):
        pass

    async def bot_owner_only(interaction: discord.Interaction) -> bool:
        if await client.is_owner(interaction.user):
            return True
        raise BotOwnerCheckFailure

    @client.event
    async def on_ready() -> None:
        if client.user is None:
            return
        logger.info("Logged in as %s (ID: %s)", client.user, client.user.id)
        activity_name = presence_settings["activity"]
        await client.change_presence(
            status=PRESENCE_STATUSES[presence_settings["status"] or "online"],
            activity=discord.Game(name=activity_name) if activity_name else None,
        )

    @client.event
    async def on_resumed() -> None:
        logger.info("Discord Gateway connection resumed")

    async def send_log(guild_id: int, embed: discord.Embed) -> bool:
        url = webhook_config.get(str(guild_id))
        if not url:
            return False

        try:
            validate_webhook_url(url)
            webhook = discord.Webhook.from_url(url, client=client)
            await webhook.send(
                embed=embed,
                username="伺服器日誌",
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException as error:
            logger.error("Webhook delivery failed (HTTP %s)", error.status)
            return False
        except ValueError:
            logger.error("Stored webhook URL is invalid")
            return False
        return True

    def make_log_embed(title: str, description: str) -> discord.Embed:
        return discord.Embed(
            title=title,
            description=description,
            color=discord.Color.orange(),
            timestamp=discord.utils.utcnow(),
        )

    async def send_welcome(member: discord.Member, joined: bool) -> None:
        channel_id = welcome_channels.get(str(member.guild.id))
        if channel_id is None:
            return

        try:
            channel = member.guild.get_channel(int(channel_id))
        except ValueError:
            logger.error("Stored welcome channel ID is invalid: %s", channel_id)
            return
        if not isinstance(channel, discord.TextChannel):
            logger.error(
                "Welcome channel %s is unavailable in guild %s",
                channel_id,
                member.guild.id,
            )
            return

        bot_member = member.guild.me
        if bot_member is None or not channel.permissions_for(bot_member).send_messages:
            logger.error(
                "Missing permission to send welcome message in channel %s",
                channel_id,
            )
            return

        name = discord.utils.escape_markdown(member.display_name)
        if joined:
            message = f"歡迎 **{name}** 加入伺服器！"
        else:
            message = f"**{name}** 已離開伺服器。"

        try:
            await channel.send(
                message,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException as error:
            logger.error("Welcome message failed (HTTP %s)", error.status)

    @client.event
    async def on_member_join(member: discord.Member) -> None:
        await send_log(
            member.guild.id,
            make_log_embed(
                "成員加入",
                f"{member.mention}（`{member}`，ID：`{member.id}`）加入伺服器。",
            ),
        )
        if number == 3:
            await send_welcome(member, joined=True)

    @client.event
    async def on_member_remove(member: discord.Member) -> None:
        await send_log(
            member.guild.id,
            make_log_embed(
                "成員離開",
                f"{member}（ID：`{member.id}`）離開伺服器。",
            ),
        )
        if number == 3:
            await send_welcome(member, joined=False)

    @client.event
    async def on_message_delete(message: discord.Message) -> None:
        if message.guild is None or message.author.bot:
            return
        await send_log(
            message.guild.id,
            make_log_embed(
                "訊息已刪除",
                f"作者：{message.author.mention}（ID：`{message.author.id}`）\n"
                f"頻道：{message.channel.mention}\n"
                f"訊息 ID：`{message.id}`\n"
                "為保護隱私，不記錄訊息內容。",
            ),
        )

    @client.event
    async def on_message_edit(
        before: discord.Message, after: discord.Message
    ) -> None:
        if (
            before.guild is None
            or before.author.bot
            or not message_edit_has_changed(before, after)
        ):
            return
        await send_log(
            before.guild.id,
            make_log_embed(
                "訊息已編輯",
                f"作者：{before.author.mention}（ID：`{before.author.id}`）\n"
                f"頻道：{before.channel.mention}\n"
                f"訊息 ID：`{before.id}`\n"
                "為保護隱私，不記錄訊息內容。",
            ),
        )

    class WebhookSetupModal(discord.ui.Modal, title="設定日誌 Webhook"):
        url_input = discord.ui.TextInput(
            label="Webhook URL",
            placeholder="https://discord.com/api/webhooks/...",
            max_length=300,
        )

        async def on_submit(self, interaction: discord.Interaction) -> None:
            if (
                interaction.guild is None
                or not interaction.permissions.manage_guild
            ):
                await interaction.response.send_message(
                    "此設定只允許具備「管理伺服器」權限的成員使用。",
                    ephemeral=True,
                )
                return

            url = self.url_input.value.strip()
            try:
                validate_webhook_url(url)
            except ValueError as error:
                await interaction.response.send_message(
                    str(error),
                    ephemeral=True,
                )
                return

            await interaction.response.defer(ephemeral=True)
            webhook = discord.Webhook.from_url(url, client=client)
            try:
                webhook_info = await webhook.fetch()
            except discord.HTTPException:
                await interaction.followup.send(
                    "無法驗證這個 Webhook。請確認網址正確，且 Webhook 仍有效。",
                    ephemeral=True,
                )
                return

            if webhook_info.guild_id != interaction.guild.id:
                await interaction.followup.send(
                    "這個 Webhook 不屬於目前的伺服器。",
                    ephemeral=True,
                )
                return

            updated_config = dict(webhook_config)
            updated_config[str(interaction.guild.id)] = url
            try:
                save_webhooks(number, updated_config)
            except OSError:
                logger.exception("Failed to save webhook configuration")
                await interaction.followup.send(
                    "儲存設定失敗，請檢查機器人資料夾的寫入權限。",
                    ephemeral=True,
                )
                return

            webhook_config.clear()
            webhook_config.update(updated_config)
            logger.info("Saved webhook configuration for guild %s", interaction.guild.id)
            await interaction.followup.send(
                "已設定此伺服器的日誌 Webhook。網址已儲存在本機設定檔中。",
                ephemeral=True,
            )

    webhooklog_group = app_commands.Group(
        name="webhooklog",
        description="設定伺服器 Webhook 日誌",
        default_permissions=discord.Permissions(manage_guild=True),
    )

    @webhooklog_group.command(name="set", description="設定此伺服器的日誌 Webhook")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def webhooklog_set(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "此指令只能在伺服器中使用。",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(WebhookSetupModal())

    @webhooklog_group.command(name="test", description="傳送測試日誌")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def webhooklog_test(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "此指令只能在伺服器中使用。",
                ephemeral=True,
            )
            return
        if str(interaction.guild.id) not in webhook_config:
            await interaction.response.send_message(
                "尚未設定日誌 Webhook，請先使用 `/webhooklog set`。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        sent = await send_log(
            interaction.guild.id,
            make_log_embed("測試日誌", "Webhook 日誌設定成功。"),
        )
        message = (
            "測試日誌已成功傳送。"
            if sent
            else "測試日誌傳送失敗，請確認 Webhook 是否仍有效。"
        )
        await interaction.followup.send(message, ephemeral=True)

    @webhooklog_group.command(name="remove", description="移除此伺服器的日誌 Webhook")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def webhooklog_remove(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "此指令只能在伺服器中使用。",
                ephemeral=True,
            )
            return

        guild_id = str(interaction.guild.id)
        if guild_id not in webhook_config:
            await interaction.response.send_message(
                "此伺服器目前沒有設定日誌 Webhook。",
                ephemeral=True,
            )
            return

        updated_config = dict(webhook_config)
        del updated_config[guild_id]
        try:
            save_webhooks(number, updated_config)
        except OSError:
            logger.exception("Failed to remove webhook configuration")
            await interaction.response.send_message(
                "移除設定失敗，請檢查機器人資料夾的寫入權限。",
                ephemeral=True,
            )
            return

        webhook_config.clear()
        webhook_config.update(updated_config)
        logger.info("Removed webhook configuration for guild %s", guild_id)
        await interaction.response.send_message(
            "已移除此伺服器的日誌 Webhook。",
            ephemeral=True,
        )

    client.tree.add_command(webhooklog_group)

    if number == 1:
        mod_group = app_commands.Group(
            name="mod",
            description="管理伺服器成員與訊息",
        )

        async def log_moderation(
            interaction: discord.Interaction,
            action: str,
            target: str,
            reason: str | None,
        ) -> None:
            if interaction.guild is None:
                return
            details = (
                f"執行者：{interaction.user.mention}（ID：`{interaction.user.id}`）\n"
                f"對象：{target}\n"
                f"原因：{reason or '未提供'}"
            )
            logger.info(
                "Moderation action=%s guild=%s actor=%s target=%s reason=%s",
                action,
                interaction.guild.id,
                interaction.user.id,
                target,
                reason or "未提供",
            )
            await send_log(
                interaction.guild.id,
                make_log_embed(f"管理操作：{action}", details),
            )

        @mod_group.command(name="kick", description="將成員踢出伺服器")
        @app_commands.default_permissions(kick_members=True)
        @app_commands.checks.has_permissions(kick_members=True)
        @app_commands.describe(member="要踢出的成員", reason="操作原因")
        async def mod_kick(
            interaction: discord.Interaction,
            member: discord.Member,
            reason: str | None = None,
        ) -> None:
            if interaction.guild is None:
                await interaction.response.send_message(
                    "此指令只能在伺服器中使用。",
                    ephemeral=True,
                )
                return
            if member.id in {interaction.user.id, client.user.id if client.user else 0}:
                await interaction.response.send_message(
                    "不能踢出自己或機器人本身。",
                    ephemeral=True,
                )
                return

            await interaction.response.defer(ephemeral=True)
            try:
                await member.kick(reason=reason)
            except discord.HTTPException as error:
                logger.error("Kick failed (HTTP %s)", error.status)
                await interaction.followup.send(
                    "踢出失敗，請確認機器人權限與身分組順位。",
                    ephemeral=True,
                )
                return

            await log_moderation(
                interaction,
                "踢出成員",
                f"{member}（ID：`{member.id}`）",
                reason,
            )
            await interaction.followup.send(
                f"已踢出 {member}。",
                ephemeral=True,
            )

        @mod_group.command(name="ban", description="封鎖伺服器成員")
        @app_commands.default_permissions(ban_members=True)
        @app_commands.checks.has_permissions(ban_members=True)
        @app_commands.describe(member="要封鎖的成員", reason="操作原因")
        async def mod_ban(
            interaction: discord.Interaction,
            member: discord.Member,
            reason: str | None = None,
        ) -> None:
            if interaction.guild is None:
                await interaction.response.send_message(
                    "此指令只能在伺服器中使用。",
                    ephemeral=True,
                )
                return
            if member.id in {interaction.user.id, client.user.id if client.user else 0}:
                await interaction.response.send_message(
                    "不能封鎖自己或機器人本身。",
                    ephemeral=True,
                )
                return

            await interaction.response.defer(ephemeral=True)
            try:
                await interaction.guild.ban(member, reason=reason)
            except discord.HTTPException as error:
                logger.error("Ban failed (HTTP %s)", error.status)
                await interaction.followup.send(
                    "封鎖失敗，請確認機器人權限與身分組順位。",
                    ephemeral=True,
                )
                return

            await log_moderation(
                interaction,
                "封鎖成員",
                f"{member}（ID：`{member.id}`）",
                reason,
            )
            await interaction.followup.send(
                f"已封鎖 {member}。",
                ephemeral=True,
            )

        @mod_group.command(name="timeout", description="暫時限制成員發言")
        @app_commands.default_permissions(moderate_members=True)
        @app_commands.checks.has_permissions(moderate_members=True)
        @app_commands.describe(
            member="要限制的成員",
            minutes="限制時間（1 到 40320 分鐘）",
            reason="操作原因",
        )
        async def mod_timeout(
            interaction: discord.Interaction,
            member: discord.Member,
            minutes: app_commands.Range[int, 1, 40320],
            reason: str | None = None,
        ) -> None:
            if interaction.guild is None:
                await interaction.response.send_message(
                    "此指令只能在伺服器中使用。",
                    ephemeral=True,
                )
                return
            if member.id in {interaction.user.id, client.user.id if client.user else 0}:
                await interaction.response.send_message(
                    "不能限制自己或機器人本身。",
                    ephemeral=True,
                )
                return

            await interaction.response.defer(ephemeral=True)
            try:
                await member.timeout(timedelta(minutes=minutes), reason=reason)
            except discord.HTTPException as error:
                logger.error("Timeout failed (HTTP %s)", error.status)
                await interaction.followup.send(
                    "Timeout 失敗，請確認機器人權限與身分組順位。",
                    ephemeral=True,
                )
                return

            await log_moderation(
                interaction,
                "暫時禁言",
                f"{member}（ID：`{member.id}`），{minutes} 分鐘",
                reason,
            )
            await interaction.followup.send(
                f"已限制 {member} {minutes} 分鐘。",
                ephemeral=True,
            )

        @mod_group.command(name="purge", description="清除指定頻道最近的訊息")
        @app_commands.default_permissions(manage_messages=True)
        @app_commands.checks.has_permissions(manage_messages=True)
        @app_commands.describe(
            channel="要清除訊息的頻道",
            amount="要清除的數量（1 到 100）",
        )
        async def mod_purge(
            interaction: discord.Interaction,
            channel: discord.TextChannel,
            amount: app_commands.Range[int, 1, 100],
        ) -> None:
            if interaction.guild is None:
                await interaction.response.send_message(
                    "此指令只能在伺服器中使用。",
                    ephemeral=True,
                )
                return

            await interaction.response.defer(ephemeral=True)
            try:
                deleted = await channel.purge(limit=amount)
            except discord.HTTPException as error:
                logger.error("Purge failed (HTTP %s)", error.status)
                await interaction.followup.send(
                    "清除失敗，請確認機器人具備查看頻道與管理訊息權限。",
                    ephemeral=True,
                )
                return

            await log_moderation(
                interaction,
                "清除訊息",
                f"{channel.mention}，{len(deleted)} 則訊息",
                None,
            )
            await interaction.followup.send(
                f"已清除 {channel.mention} 中的 {len(deleted)} 則訊息。",
                ephemeral=True,
            )

        client.tree.add_command(mod_group)

    if number == 2:
        register_rpg_features(
            client,
            rpg_database_path(number),
            logger,
        )

    if number == 3:
        welcome_group = app_commands.Group(
            name="welcome",
            description="設定成員加入與離開通知",
            default_permissions=discord.Permissions(manage_guild=True),
        )

        @welcome_group.command(name="set", description="設定歡迎與離開通知頻道")
        @app_commands.checks.has_permissions(manage_guild=True)
        @app_commands.describe(channel="要傳送通知的文字頻道")
        async def welcome_set(
            interaction: discord.Interaction,
            channel: discord.TextChannel,
        ) -> None:
            if interaction.guild is None:
                await interaction.response.send_message(
                    "此指令只能在伺服器中使用。",
                    ephemeral=True,
                )
                return
            bot_member = interaction.guild.me
            if (
                bot_member is None
                or not channel.permissions_for(bot_member).view_channel
                or not channel.permissions_for(bot_member).send_messages
            ):
                await interaction.response.send_message(
                    "機器人需要該頻道的「查看頻道」和「傳送訊息」權限。",
                    ephemeral=True,
                )
                return

            updated_channels = dict(welcome_channels)
            updated_channels[str(interaction.guild.id)] = str(channel.id)
            try:
                save_channel_config(number, updated_channels)
            except OSError:
                logger.exception("Failed to save welcome channel configuration")
                await interaction.response.send_message(
                    "儲存設定失敗，請檢查機器人資料夾的寫入權限。",
                    ephemeral=True,
                )
                return

            welcome_channels.clear()
            welcome_channels.update(updated_channels)
            logger.info(
                "Set welcome channel guild=%s channel=%s",
                interaction.guild.id,
                channel.id,
            )
            await interaction.response.send_message(
                f"已設定 {channel.mention} 傳送成員加入／離開通知。",
                ephemeral=True,
            )

        @welcome_group.command(name="remove", description="停用成員加入與離開通知")
        @app_commands.checks.has_permissions(manage_guild=True)
        async def welcome_remove(interaction: discord.Interaction) -> None:
            if interaction.guild is None:
                await interaction.response.send_message(
                    "此指令只能在伺服器中使用。",
                    ephemeral=True,
                )
                return

            guild_id = str(interaction.guild.id)
            if guild_id not in welcome_channels:
                await interaction.response.send_message(
                    "此伺服器目前沒有設定歡迎通知頻道。",
                    ephemeral=True,
                )
                return

            updated_channels = dict(welcome_channels)
            del updated_channels[guild_id]
            try:
                save_channel_config(number, updated_channels)
            except OSError:
                logger.exception("Failed to remove welcome channel configuration")
                await interaction.response.send_message(
                    "移除設定失敗，請檢查機器人資料夾的寫入權限。",
                    ephemeral=True,
                )
                return

            welcome_channels.clear()
            welcome_channels.update(updated_channels)
            logger.info("Removed welcome channel for guild %s", guild_id)
            await interaction.response.send_message(
                "已停用此伺服器的加入／離開通知。",
                ephemeral=True,
            )

        client.tree.add_command(welcome_group)

    @client.tree.error
    async def on_app_command_error(
        interaction: discord.Interaction,
        error: app_commands.AppCommandError,
    ) -> None:
        if isinstance(error, app_commands.MissingPermissions):
            missing = ", ".join(error.missing_permissions)
            if missing:
                message = f"你缺少必要權限：{missing}"
            else:
                message = "你缺少必要權限才能使用這個指令。"
        elif isinstance(error, BotOwnerCheckFailure):
            message = "只有機器人擁有者可以更改 Bot 狀態。"
        else:
            logger.error(
                "Slash command failed: %s",
                type(error).__name__,
                exc_info=(type(error), error, error.__traceback__),
            )
            message = "指令執行失敗，請稍後再試。"

        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)

    @client.tree.command(name="ping", description="確認機器人是否在線")
    async def ping(interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            f"🏓 Pong！延遲：{round(client.latency * 1000)} ms",
            ephemeral=True,
        )

    @client.tree.command(name="status", description="設定機器人的狀態與活動")
    @app_commands.check(bot_owner_only)
    @app_commands.choices(
        visibility=[
            app_commands.Choice(name="線上", value="online"),
            app_commands.Choice(name="閒置", value="idle"),
            app_commands.Choice(name="請勿打擾", value="dnd"),
            app_commands.Choice(name="隱身", value="invisible"),
        ]
    )
    @app_commands.describe(
        visibility="機器人顯示的狀態",
        activity="顯示的遊戲／活動文字；留空可清除",
    )
    async def set_status(
        interaction: discord.Interaction,
        visibility: app_commands.Choice[str],
        activity: str | None = None,
    ) -> None:
        activity_name = activity.strip() if activity else ""
        if len(activity_name) > 128:
            await interaction.response.send_message(
                "活動文字不可超過 128 個字元。",
                ephemeral=True,
            )
            return

        updated_settings: dict[str, str | None] = {
            "status": visibility.value,
            "activity": activity_name or None,
        }
        await interaction.response.defer(ephemeral=True)
        try:
            save_presence_config(number, updated_settings)
        except OSError:
            logger.exception("Could not save bot presence configuration")
            await interaction.followup.send(
                "狀態設定儲存失敗，請檢查機器人資料夾的寫入權限。",
                ephemeral=True,
            )
            return

        presence_settings.update(updated_settings)
        await client.change_presence(
            status=PRESENCE_STATUSES[visibility.value],
            activity=(
                discord.Game(name=activity_name)
                if activity_name
                else None
            ),
        )
        logger.info(
            "Presence updated status=%s activity=%s",
            visibility.value,
            activity_name or None,
        )
        await interaction.followup.send(
            "機器人狀態已更新，並會在重新連線後保留。",
            ephemeral=True,
        )

    @client.tree.command(name="say", description="讓機器人說一句話")
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.checks.has_permissions(manage_messages=True)
    @app_commands.describe(message="要說的內容")
    async def say(interaction: discord.Interaction, message: str) -> None:
        if len(message) > 2000:
            await interaction.response.send_message(
                "訊息長度不可超過 2000 個字元。",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            message,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @client.tree.command(name="info", description="顯示機器人資訊")
    async def info(interaction: discord.Interaction) -> None:
        if client.user is None:
            await interaction.response.send_message(
                "機器人資訊暫時無法取得。",
                ephemeral=True,
            )
            return
        embed = discord.Embed(
            title="機器人資訊",
            description=f"{client.user} 已成功登入。",
            color=discord.Color.blurple(),
        )
        embed.add_field(name="名稱", value=str(client.user), inline=True)
        embed.add_field(
            name="延遲",
            value=f"{round(client.latency * 1000)} ms",
            inline=True,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @client.tree.command(name="help", description="查看此機器人的指令")
    async def help_command(interaction: discord.Interaction) -> None:
        categories = {
            "common": (
                "常用指令",
                "`/help` 查看本選單\n"
                "`/ping` 查看連線延遲\n"
                "`/info` 查看機器人資訊\n"
                "`/status` 設定 Bot 狀態（僅機器人擁有者）\n"
                "`/say` 以機器人身分傳訊息（需管理訊息權限）\n"
                "`/webhooklog` 設定、測試或移除日誌 Webhook（需管理伺服器）",
            )
        }
        if number == 1:
            categories["moderation"] = (
                "管理與防護",
                "`/mod kick` 踢出成員\n"
                "`/mod ban` 封鎖成員\n"
                "`/mod timeout` 暫時限制成員\n"
                "`/mod purge` 清除訊息\n"
                "`/admin` 設定反核爆偵測（需管理伺服器）",
            )
        elif number == 2:
            categories["rpg"] = (
                "RPG 遊戲",
                "`/rpg` 開啟角色、探索、地城、PvP、裝備與轉職選單。",
            )
            categories["rpg_admin"] = (
                "RPG 管理",
                "`/admin` 調整 RPG 規則與玩家數值（需管理伺服器）。",
            )
        else:
            categories["community"] = (
                "社群功能",
                "`/welcome set` 設定通知頻道；`/welcome remove` 停用\n"
                "`/giveaway create` 建立抽獎；`/giveaway reroll` 重抽\n"
                "`/rolebutton create` 建立身分組按鈕；`/rolebutton remove` 移除\n"
                "`/ticket setup` 設定工單；`/ticket panel` 發布開單面板\n"
                "`/invites check` 查詢；`/invites leaderboard` 排行\n"
                "管理員可用 `/invites bonus|fake|left|regular` 調整統計",
            )

        class HelpCategorySelect(discord.ui.Select):
            def __init__(self) -> None:
                options = [
                    discord.SelectOption(label=title, value=key)
                    for key, (title, _) in categories.items()
                ]
                super().__init__(
                    placeholder="選擇指令分類",
                    min_values=1,
                    max_values=1,
                    options=options,
                )

            async def callback(self, select_interaction: discord.Interaction) -> None:
                title, description = categories[self.values[0]]
                embed = discord.Embed(
                    title=f"{bot_key(number).upper()}｜{title}",
                    description=description,
                    color=discord.Color.blurple(),
                )
                await select_interaction.response.edit_message(
                    embed=embed,
                    view=self.view,
                )

        class HelpMenu(discord.ui.View):
            def __init__(self) -> None:
                super().__init__(timeout=180)
                self.add_item(HelpCategorySelect())

            async def on_timeout(self) -> None:
                try:
                    await interaction.edit_original_response(view=None)
                except discord.HTTPException:
                    logger.debug("Could not remove expired help menu")

        first_title, first_description = next(iter(categories.values()))
        embed = discord.Embed(
            title=f"{bot_key(number).upper()}｜{first_title}",
            description=first_description,
            color=discord.Color.blurple(),
        )
        await interaction.response.send_message(
            embed=embed,
            view=HelpMenu(),
            ephemeral=True,
        )

    if number == 3:
        register_bot3_features(
            client=client,
            logger=logger,
            send_log=send_log,
            make_log_embed=make_log_embed,
        )
        register_community_features(
            client=client,
            database_path=community_database_path(),
            logger=logger,
        )
    if number == 1:
        register_antinuke(
            client=client,
            database_path=DATA_DIR / "bot1" / "antinuke.sqlite3",
            logger=logger,
            send_log=send_log,
            make_log_embed=make_log_embed,
        )

    return client


def register_bot3_features(
    *,
    client: commands.Bot,
    logger: logging.Logger,
    send_log,
    make_log_embed,
) -> None:
    database_path = bot3_database_path()
    registered_giveaway_views: dict[str, discord.ui.View] = {}
    registered_role_views: dict[int, discord.ui.View] = {}
    giveaway_worker_task: asyncio.Task[None] | None = None

    async def handle_giveaway_join(
        giveaway_id: str,
        interaction: discord.Interaction,
    ) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message(
                "抽獎只能在伺服器中參加。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        outcome = "not_found"
        try:
            with closing(
                sqlite3.connect(database_path, timeout=10, isolation_level=None)
            ) as connection:
                connection.execute("BEGIN IMMEDIATE")
                giveaway = connection.execute(
                    """
                    SELECT guild_id, ends_at, status
                    FROM giveaways
                    WHERE giveaway_id = ?
                    """,
                    (giveaway_id,),
                ).fetchone()
                if giveaway is not None and giveaway[0] == interaction.guild_id:
                    if giveaway[2] != "active" or giveaway[1] <= time.time():
                        outcome = "closed"
                    else:
                        try:
                            connection.execute(
                                """
                                INSERT INTO giveaway_entries (giveaway_id, user_id)
                                VALUES (?, ?)
                                """,
                                (giveaway_id, interaction.user.id),
                            )
                            outcome = "joined"
                        except sqlite3.IntegrityError:
                            outcome = "already_joined"
                connection.commit()
        except sqlite3.Error:
            logger.exception("Could not save giveaway entry")
            await interaction.followup.send(
                "報名失敗，請稍後再試。",
                ephemeral=True,
            )
            return

        messages = {
            "not_found": "找不到這個抽獎。",
            "closed": "這個抽獎已結束或已到截止時間。",
            "joined": "已成功參加抽獎！",
            "already_joined": "你已經參加過這個抽獎。",
        }
        await interaction.followup.send(
            messages[outcome],
            ephemeral=True,
        )

    class GiveawayJoinButton(discord.ui.Button):
        def __init__(self, giveaway_id: str, disabled: bool = False) -> None:
            super().__init__(
                label="參加抽獎",
                style=discord.ButtonStyle.success,
                custom_id=f"giveaway:join:{giveaway_id}",
                disabled=disabled,
            )
            self.giveaway_id = giveaway_id

        async def callback(self, interaction: discord.Interaction) -> None:
            await handle_giveaway_join(self.giveaway_id, interaction)

    class GiveawayView(discord.ui.View):
        def __init__(self, giveaway_id: str, disabled: bool = False) -> None:
            super().__init__(timeout=None)
            self.add_item(GiveawayJoinButton(giveaway_id, disabled))

    async def handle_role_toggle(
        role_id: int,
        interaction: discord.Interaction,
    ) -> None:
        guild = interaction.guild
        member = interaction.user
        if guild is None or not isinstance(member, discord.Member):
            await interaction.response.send_message(
                "這個身分組按鈕只能在伺服器中使用。",
                ephemeral=True,
            )
            return

        role = guild.get_role(role_id)
        bot_member = guild.me
        if (
            role is None
            or not is_self_assignable_role(role)
            or bot_member is None
            or not bot_member.guild_permissions.manage_roles
            or bot_member.top_role <= role
        ):
            await interaction.response.send_message(
                "此身分組目前無法由按鈕領取，請聯絡伺服器管理員。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            if role in member.roles:
                await member.remove_roles(role, reason="Self-service role button")
                result = f"已移除身分組「{role.name}」。"
                action = "移除"
            else:
                await member.add_roles(role, reason="Self-service role button")
                result = f"已領取身分組「{role.name}」。"
                action = "領取"
        except discord.HTTPException as error:
            logger.error("Role button action failed (HTTP %s)", error.status)
            await interaction.followup.send(
                "身分組更新失敗，請確認機器人權限與身分組順位。",
                ephemeral=True,
            )
            return

        await interaction.followup.send(result, ephemeral=True)
        await send_log(
            guild.id,
            make_log_embed(
                "按鈕身分組更新",
                f"成員：{member.mention}（ID：`{member.id}`）\n"
                f"操作：{action}「{role.name}」",
            ),
        )

    class RoleToggleButton(discord.ui.Button):
        def __init__(
            self,
            role_id: int,
            label: str,
            disabled: bool = False,
        ) -> None:
            super().__init__(
                label=label,
                style=discord.ButtonStyle.primary,
                custom_id=f"role:toggle:{role_id}",
                disabled=disabled,
            )
            self.role_id = role_id

        async def callback(self, interaction: discord.Interaction) -> None:
            await handle_role_toggle(self.role_id, interaction)

    class RoleToggleView(discord.ui.View):
        def __init__(
            self,
            role_id: int,
            label: str,
            disabled: bool = False,
        ) -> None:
            super().__init__(timeout=None)
            self.add_item(RoleToggleButton(role_id, label, disabled))

    with closing(sqlite3.connect(database_path, timeout=10)) as connection, connection:
        active_giveaways = connection.execute(
            """
            SELECT giveaway_id, message_id
            FROM giveaways
            WHERE status = 'active' AND message_id IS NOT NULL
            """
        ).fetchall()
        role_panels = connection.execute(
            "SELECT message_id, role_id, label FROM role_panels"
        ).fetchall()

    for giveaway_id, message_id in active_giveaways:
        view = GiveawayView(giveaway_id)
        client.add_view(view, message_id=message_id)
        registered_giveaway_views[giveaway_id] = view
    for message_id, role_id, label in role_panels:
        view = RoleToggleView(role_id, label)
        client.add_view(view, message_id=message_id)
        registered_role_views[message_id] = view

    async def draw_giveaway(giveaway_id: str) -> bool:
        try:
            with closing(
                sqlite3.connect(database_path, timeout=10, isolation_level=None)
            ) as connection:
                connection.execute("BEGIN IMMEDIATE")
                giveaway = connection.execute(
                    """
                    SELECT guild_id, winner_count, ends_at, status
                    FROM giveaways
                    WHERE giveaway_id = ?
                    """,
                    (giveaway_id,),
                ).fetchone()
                if (
                    giveaway is None
                    or giveaway[3] != "active"
                    or giveaway[2] > time.time()
                ):
                    connection.rollback()
                    return False

                entries = [
                    row[0]
                    for row in connection.execute(
                        """
                        SELECT user_id
                        FROM giveaway_entries
                        WHERE giveaway_id = ?
                        """,
                        (giveaway_id,),
                    ).fetchall()
                ]
                winners = random.SystemRandom().sample(
                    entries,
                    min(giveaway[1], len(entries)),
                )
                connection.execute(
                    """
                    UPDATE giveaways
                    SET status = 'completed', winners_json = ?
                    WHERE giveaway_id = ?
                    """,
                    (json.dumps(winners), giveaway_id),
                )
                connection.executemany(
                    """
                    INSERT OR IGNORE INTO giveaway_winner_history (
                        giveaway_id, user_id
                    ) VALUES (?, ?)
                    """,
                    [(giveaway_id, user_id) for user_id in winners],
                )
                connection.commit()
        except sqlite3.Error:
            logger.exception("Could not draw giveaway %s", giveaway_id)
            return False

        logger.info(
            "Giveaway drawn id=%s guild=%s entrants=%s winners=%s",
            giveaway_id,
            giveaway[0],
            len(entries),
            len(winners),
        )
        await send_log(
            giveaway[0],
            make_log_embed(
                "抽獎已結束",
                f"抽獎 ID：`{giveaway_id}`\n參加人數：{len(entries)}\n"
                f"中獎人數：{len(winners)}",
            ),
        )
        return True

    async def announce_giveaway(giveaway_id: str) -> None:
        with closing(sqlite3.connect(database_path, timeout=10)) as connection, connection:
            giveaway = connection.execute(
                """
                SELECT guild_id, channel_id, message_id, prize, winners_json
                FROM giveaways
                WHERE giveaway_id = ? AND status = 'completed' AND announced_at IS NULL
                """,
                (giveaway_id,),
            ).fetchone()
        if giveaway is None:
            return

        guild_id, channel_id, message_id, prize, winners_json = giveaway
        channel = client.get_channel(channel_id)
        if channel is None:
            try:
                channel = await client.fetch_channel(channel_id)
            except discord.HTTPException as error:
                logger.error("Could not fetch giveaway channel (HTTP %s)", error.status)
                return
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            logger.error("Giveaway channel %s is unavailable", channel_id)
            return

        try:
            winners = json.loads(winners_json)
            if not isinstance(winners, list):
                raise ValueError
            winner_ids = [int(user_id) for user_id in winners]
        except (json.JSONDecodeError, TypeError, ValueError):
            logger.exception("Invalid stored giveaway winners id=%s", giveaway_id)
            return
        if message_id is not None:
            try:
                message = await channel.fetch_message(message_id)
                await message.edit(view=GiveawayView(giveaway_id, disabled=True))
            except discord.NotFound:
                logger.warning("Giveaway message %s no longer exists", message_id)
            except discord.HTTPException as error:
                logger.error("Could not update giveaway message (HTTP %s)", error.status)
                return

        registered_view = registered_giveaway_views.pop(giveaway_id, None)
        if registered_view is not None and message_id is not None:
            client.remove_view(registered_view, message_id=message_id)

        if winner_ids:
            winner_text = " ".join(f"<@{user_id}>" for user_id in winner_ids)
            result = f"🎉「{prize}」抽獎結果：恭喜 {winner_text}！"
        else:
            result = f"「{prize}」抽獎結束，沒有參加者。"

        try:
            await channel.send(
                result,
                allowed_mentions=discord.AllowedMentions(
                    users=True,
                    roles=False,
                    everyone=False,
                ),
            )
        except discord.HTTPException as error:
            logger.error("Could not announce giveaway result (HTTP %s)", error.status)
            return

        with closing(
            sqlite3.connect(database_path, timeout=10)
        ) as connection, connection:
            connection.execute(
                "UPDATE giveaways SET announced_at = ? WHERE giveaway_id = ?",
                (time.time(), giveaway_id),
            )
        logger.info("Announced giveaway result id=%s guild=%s", giveaway_id, guild_id)

    async def giveaway_worker() -> None:
        while not client.is_closed():
            try:
                with closing(
                    sqlite3.connect(database_path, timeout=10)
                ) as connection, connection:
                    due_giveaways = connection.execute(
                        """
                        SELECT giveaway_id FROM giveaways
                        WHERE status = 'active' AND ends_at <= ?
                        """,
                        (time.time(),),
                    ).fetchall()
                    completed_giveaways = connection.execute(
                        """
                        SELECT giveaway_id FROM giveaways
                        WHERE status = 'completed' AND announced_at IS NULL
                        """
                    ).fetchall()
                for (giveaway_id,) in due_giveaways:
                    await draw_giveaway(giveaway_id)
                for (giveaway_id,) in completed_giveaways:
                    await announce_giveaway(giveaway_id)
            except sqlite3.Error:
                logger.exception("Giveaway worker database operation failed")
            await asyncio.sleep(15)

    giveaway_group = app_commands.Group(
        name="giveaway",
        description="建立並管理自動抽獎",
        default_permissions=discord.Permissions(manage_guild=True),
    )

    @giveaway_group.command(name="create", description="建立按鈕參加的自動抽獎")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.describe(
        prize="抽獎獎品",
        duration_minutes="抽獎時間（1 到 10080 分鐘）",
        winners="中獎人數（1 到 20 人）",
    )
    async def giveaway_create(
        interaction: discord.Interaction,
        prize: str,
        duration_minutes: app_commands.Range[int, 1, 10080],
        winners: app_commands.Range[int, 1, 20],
    ) -> None:
        if (
            interaction.guild is None
            or interaction.guild_id is None
            or not isinstance(interaction.channel, discord.TextChannel)
        ):
            await interaction.response.send_message(
                "請在伺服器的文字頻道中建立抽獎。",
                ephemeral=True,
            )
            return
        prize = prize.strip()
        if not 1 <= len(prize) <= 100:
            await interaction.response.send_message(
                "獎品名稱需為 1 到 100 個字元。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        giveaway_id = uuid.uuid4().hex
        ends_at = time.time() + duration_minutes * 60
        try:
            with closing(
                sqlite3.connect(database_path, timeout=10)
            ) as connection, connection:
                connection.execute(
                    """
                    INSERT INTO giveaways (
                        giveaway_id, guild_id, channel_id, prize,
                        winner_count, ends_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        giveaway_id,
                        interaction.guild_id,
                        interaction.channel.id,
                        prize,
                        winners,
                        ends_at,
                    ),
                )
        except sqlite3.Error:
            logger.exception("Could not create giveaway")
            await interaction.followup.send(
                "建立抽獎失敗，請稍後再試。",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title="🎉 抽獎活動",
            description=(
                f"獎品：**{discord.utils.escape_markdown(prize)}**\n"
                f"中獎人數：**{winners}**\n"
                f"截止時間：<t:{int(ends_at)}:R>\n\n"
                "按下下方按鈕參加。抽獎會在截止後自動進行。"
            ),
            color=discord.Color.gold(),
        )
        embed.set_footer(text=f"抽獎 ID：{giveaway_id}")
        view = GiveawayView(giveaway_id)
        try:
            message = await interaction.channel.send(embed=embed, view=view)
        except discord.HTTPException as error:
            with closing(
                sqlite3.connect(database_path, timeout=10)
            ) as connection, connection:
                connection.execute(
                    "UPDATE giveaways SET status = 'failed' WHERE giveaway_id = ?",
                    (giveaway_id,),
                )
            logger.error("Could not publish giveaway (HTTP %s)", error.status)
            await interaction.followup.send(
                "抽獎建立失敗，請確認 Bot 有頻道發言權限。",
                ephemeral=True,
            )
            return

        try:
            with closing(
                sqlite3.connect(database_path, timeout=10)
            ) as connection, connection:
                connection.execute(
                    "UPDATE giveaways SET message_id = ? WHERE giveaway_id = ?",
                    (message.id, giveaway_id),
                )
        except sqlite3.Error:
            logger.exception(
                "Could not save published giveaway message id=%s",
                giveaway_id,
            )
            try:
                await message.edit(view=None)
            except discord.HTTPException:
                logger.exception("Could not disable unrecorded giveaway message")
            try:
                with closing(
                    sqlite3.connect(database_path, timeout=10)
                ) as connection, connection:
                    connection.execute(
                        "UPDATE giveaways SET status = 'failed' WHERE giveaway_id = ?",
                        (giveaway_id,),
                    )
            except sqlite3.Error:
                logger.exception("Could not mark unrecorded giveaway as failed")
            await interaction.followup.send(
                "抽獎訊息已發出，但資料儲存失敗；已嘗試停用按鈕，請檢查機器人日誌。",
                ephemeral=True,
            )
            return

        client.add_view(view, message_id=message.id)
        registered_giveaway_views[giveaway_id] = view
        logger.info(
            "Created giveaway id=%s guild=%s prize=%s",
            giveaway_id,
            interaction.guild_id,
            prize,
        )
        await interaction.followup.send(
            f"抽獎已建立：{message.jump_url}",
            ephemeral=True,
        )

    @giveaway_group.command(name="reroll", description="抽出新的抽獎得主")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.describe(giveaway_id="抽獎訊息中的抽獎 ID")
    async def giveaway_reroll(
        interaction: discord.Interaction,
        giveaway_id: str,
    ) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message(
                "此指令只能在伺服器中使用。",
                ephemeral=True,
            )
            return
        giveaway_id = giveaway_id.strip()
        if not re.fullmatch(r"[a-f0-9]{32}", giveaway_id):
            await interaction.response.send_message(
                "抽獎 ID 格式無效。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            with closing(
                sqlite3.connect(database_path, timeout=10, isolation_level=None)
            ) as connection:
                connection.execute("BEGIN IMMEDIATE")
                giveaway = connection.execute(
                    """
                    SELECT channel_id, prize, winner_count, winners_json
                    FROM giveaways
                    WHERE giveaway_id = ? AND guild_id = ?
                      AND status = 'completed' AND announced_at IS NOT NULL
                    """,
                    (giveaway_id, interaction.guild_id),
                ).fetchone()
                if giveaway is None:
                    connection.rollback()
                    await interaction.followup.send(
                        "找不到已完成且已公布的本伺服器抽獎。",
                        ephemeral=True,
                    )
                    return

                entries = [
                    row[0]
                    for row in connection.execute(
                        """
                        SELECT e.user_id
                        FROM giveaway_entries e
                        WHERE e.giveaway_id = ?
                        """,
                        (giveaway_id,),
                    ).fetchall()
                ]
                previous_winners = [
                    row[0]
                    for row in connection.execute(
                        """
                        SELECT user_id FROM giveaway_winner_history
                        WHERE giveaway_id = ?
                        """,
                        (giveaway_id,),
                    ).fetchall()
                ]
                winners = select_reroll_winners(
                    entries,
                    previous_winners,
                    giveaway[2],
                )
                if not winners:
                    connection.rollback()
                    await interaction.followup.send(
                        "沒有尚未中獎的參加者可供重抽。",
                        ephemeral=True,
                    )
                    return
                connection.execute(
                    "UPDATE giveaways SET winners_json = ? WHERE giveaway_id = ?",
                    (json.dumps(winners), giveaway_id),
                )
                connection.executemany(
                    """
                    INSERT INTO giveaway_winner_history (giveaway_id, user_id)
                    VALUES (?, ?)
                    """,
                    [(giveaway_id, user_id) for user_id in winners],
                )
                connection.commit()
        except sqlite3.Error:
            logger.exception("Could not reroll giveaway %s", giveaway_id)
            await interaction.followup.send(
                "重抽失敗，請稍後再試。",
                ephemeral=True,
            )
            return

        channel = client.get_channel(giveaway[0])
        if channel is None:
            try:
                channel = await client.fetch_channel(giveaway[0])
            except discord.HTTPException as error:
                logger.error("Could not fetch reroll channel (HTTP %s)", error.status)
                await interaction.followup.send(
                    "已完成重抽，但無法取得原頻道；請確認 Bot 權限。",
                    ephemeral=True,
                )
                return
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            await interaction.followup.send(
                "已完成重抽，但原頻道目前無法使用。",
                ephemeral=True,
            )
            return
        winner_mentions = " ".join(f"<@{user_id}>" for user_id in winners)
        try:
            await channel.send(
                f"🎉「{discord.utils.escape_markdown(giveaway[1])}」重新抽出得主："
                f"{winner_mentions}",
                allowed_mentions=discord.AllowedMentions(
                    users=True,
                    roles=False,
                    everyone=False,
                ),
            )
        except discord.HTTPException as error:
            logger.error("Could not announce giveaway reroll (HTTP %s)", error.status)
            await interaction.followup.send(
                "得主已更新，但公告失敗；請確認 Bot 有頻道發言權限。",
                ephemeral=True,
            )
            return
        logger.info(
            "Giveaway rerolled id=%s guild=%s winners=%s",
            giveaway_id,
            interaction.guild_id,
            winners,
        )
        await interaction.followup.send("已重新抽出並公布新得主。", ephemeral=True)

    client.tree.add_command(giveaway_group)

    role_group = app_commands.Group(
        name="rolebutton",
        description="建立可自行領取／移除的身分組按鈕",
        default_permissions=discord.Permissions(manage_roles=True),
    )

    @role_group.command(name="create", description="建立一則身分組按鈕訊息")
    @app_commands.checks.has_permissions(manage_roles=True)
    @app_commands.describe(
        role="要讓成員自行領取的身分組",
        label="按鈕文字",
        channel="發布按鈕的文字頻道",
    )
    async def rolebutton_create(
        interaction: discord.Interaction,
        role: discord.Role,
        label: str,
        channel: discord.TextChannel,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "此指令只能在伺服器中使用。",
                ephemeral=True,
            )
            return
        if role.guild.id != interaction.guild.id or channel.guild.id != interaction.guild.id:
            await interaction.response.send_message(
                "身分組和頻道必須屬於目前的伺服器。",
                ephemeral=True,
            )
            return

        label = label.strip()
        if not 1 <= len(label) <= 80:
            await interaction.response.send_message(
                "按鈕文字需為 1 到 80 個字元。",
                ephemeral=True,
            )
            return
        if not is_self_assignable_role(role):
            await interaction.response.send_message(
                "此身分組含有管理權限、屬於整合身分組，或不能由使用者自行領取。",
                ephemeral=True,
            )
            return

        bot_member = interaction.guild.me
        if (
            bot_member is None
            or not bot_member.guild_permissions.manage_roles
            or bot_member.top_role <= role
        ):
            await interaction.response.send_message(
                "Bot 3 需要「管理身分組」權限，且其最高身分組必須高於要指派的身分組。",
                ephemeral=True,
            )
            return
        channel_permissions = (
            channel.permissions_for(bot_member)
            if bot_member is not None
            else None
        )
        if (
            channel_permissions is None
            or not channel_permissions.view_channel
            or not channel_permissions.send_messages
        ):
            await interaction.response.send_message(
                "Bot 3 需要該頻道的「查看頻道」和「傳送訊息」權限。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        embed = discord.Embed(
            title="自選身分組",
            description=(
                f"按下按鈕即可領取或移除「{discord.utils.escape_markdown(role.name)}」。"
            ),
            color=discord.Color.blurple(),
        )
        view = RoleToggleView(role.id, label)
        try:
            message = await channel.send(embed=embed, view=view)
            with closing(
                sqlite3.connect(database_path, timeout=10)
            ) as connection, connection:
                connection.execute(
                    """
                    INSERT INTO role_panels (
                        message_id, guild_id, channel_id, role_id, label
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        message.id,
                        interaction.guild.id,
                        channel.id,
                        role.id,
                        label,
                    ),
                )
        except discord.HTTPException as error:
            logger.error("Could not publish role button (HTTP %s)", error.status)
            await interaction.followup.send(
                "建立按鈕失敗，請確認 Bot 的頻道權限。",
                ephemeral=True,
            )
            return
        except sqlite3.Error:
            logger.exception("Could not save role button panel")
            try:
                await message.edit(view=None)
            except discord.HTTPException:
                logger.exception("Could not disable unrecorded role button panel")
            await interaction.followup.send(
                "按鈕訊息已建立，但儲存設定失敗；已嘗試停用該按鈕。",
                ephemeral=True,
            )
            return

        client.add_view(view, message_id=message.id)
        registered_role_views[message.id] = view
        logger.info(
            "Created role button guild=%s role=%s message=%s",
            interaction.guild.id,
            role.id,
            message.id,
        )
        await interaction.followup.send(
            f"身分組按鈕已發布：{message.jump_url}",
            ephemeral=True,
        )

    @role_group.command(name="remove", description="移除一則身分組按鈕訊息")
    @app_commands.checks.has_permissions(manage_roles=True)
    @app_commands.describe(message_id="按鈕訊息 ID")
    async def rolebutton_remove(
        interaction: discord.Interaction,
        message_id: str,
    ) -> None:
        panel_id = parse_snowflake(message_id)
        if interaction.guild is None or panel_id is None:
            await interaction.response.send_message(
                "請在伺服器中輸入有效的訊息 ID。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            with closing(
                sqlite3.connect(database_path, timeout=10)
            ) as connection, connection:
                panel = connection.execute(
                    """
                    SELECT channel_id
                    FROM role_panels
                    WHERE message_id = ? AND guild_id = ?
                    """,
                    (panel_id, interaction.guild.id),
                ).fetchone()
        except sqlite3.Error:
            logger.exception("Could not read role button panel")
            await interaction.followup.send(
                "讀取按鈕設定失敗，請稍後再試。",
                ephemeral=True,
            )
            return
        if panel is None:
            await interaction.followup.send(
                "找不到這個伺服器的身分組按鈕設定。",
                ephemeral=True,
            )
            return

        channel = interaction.guild.get_channel(panel[0])
        if channel is None:
            try:
                channel = await client.fetch_channel(panel[0])
            except discord.HTTPException as error:
                logger.error("Could not fetch role button channel (HTTP %s)", error.status)
                await interaction.followup.send(
                    "無法取得原頻道，設定未變更；請確認 Bot 權限後重試。",
                    ephemeral=True,
                )
                return

        if isinstance(channel, discord.TextChannel):
            try:
                message = await channel.fetch_message(panel_id)
                await message.edit(view=None)
            except discord.NotFound:
                pass
            except discord.HTTPException as error:
                logger.error("Could not remove role button message (HTTP %s)", error.status)
                await interaction.followup.send(
                    "無法停用按鈕訊息，設定未變更；請確認 Bot 權限後重試。",
                    ephemeral=True,
                )
                return
        else:
            logger.error("Role button channel %s is unavailable", panel[0])
            await interaction.followup.send(
                "原頻道無法存取，設定未變更；請確認 Bot 權限後重試。",
                ephemeral=True,
            )
            return

        try:
            with closing(
                sqlite3.connect(database_path, timeout=10)
            ) as connection, connection:
                connection.execute(
                    "DELETE FROM role_panels WHERE message_id = ?",
                    (panel_id,),
                )
        except sqlite3.Error:
            logger.exception("Could not delete role button panel")
            registered_view = registered_role_views.pop(panel_id, None)
            if registered_view is not None:
                client.remove_view(registered_view, message_id=panel_id)
            await interaction.followup.send(
                "按鈕已停用，但設定資料未能刪除；請稍後重試。",
                ephemeral=True,
            )
            return

        registered_view = registered_role_views.pop(panel_id, None)
        if registered_view is not None:
            client.remove_view(registered_view, message_id=panel_id)

        logger.info(
            "Removed role button guild=%s message=%s",
            interaction.guild.id,
            panel_id,
        )
        await interaction.followup.send("已移除身分組按鈕。", ephemeral=True)

    client.tree.add_command(role_group)


    async def start_giveaway_worker() -> None:
        nonlocal giveaway_worker_task
        if giveaway_worker_task is None or giveaway_worker_task.done():
            giveaway_worker_task = asyncio.create_task(giveaway_worker())

    client.add_listener(start_giveaway_worker, "on_ready")


async def run_one(number: int, token: str) -> None:
    logger = get_logger(number)
    client: commands.Bot | None = None
    try:
        client = create_bot(number)
        logger.info("Starting %s", bot_key(number))
        await client.start(token)
    except RuntimeError as error:
        logger.exception("Could not configure %s: %s", bot_key(number), error)
    except discord.PrivilegedIntentsRequired:
        logger.exception(
            "Server Members Intent is not enabled for %s",
            bot_key(number),
        )
    except discord.LoginFailure:
        logger.exception("Invalid token for %s", bot_key(number))
    except Exception:
        logger.exception("Unexpected failure in %s", bot_key(number))
    finally:
        if client is not None and not client.is_closed():
            await client.close()


async def run_many(configured_bots: list[tuple[int, str]]) -> None:
    await asyncio.gather(
        *(run_one(number, token) for number, token in configured_bots)
    )


def run_all_bots() -> None:
    configured_bots: list[tuple[int, str]] = []
    for number in range(1, BOT_COUNT + 1):
        logger = get_logger(number)
        token = get_token(number)
        if token is None:
            logger.warning(
                "Skipping %s: set DISCORD_TOKEN_%s in the project .env file",
                bot_key(number),
                number,
            )
            continue
        configured_bots.append((number, token))

    if not configured_bots:
        print("錯誤：請在專案資料夾的 .env 設定至少一個機器人 Token。")
        raise SystemExit(1)

    asyncio.run(run_many(configured_bots))


def run_single_bot(number: int) -> None:
    token = get_token(number)
    if token is None:
        print(f"錯誤：請在專案資料夾的 .env 設定 DISCORD_TOKEN_{number}")
        raise SystemExit(1)
    asyncio.run(run_one(number, token))


if __name__ == "__main__":
    run_single_bot(1)
