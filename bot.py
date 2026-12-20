import asyncio
import json
import logging
import math
import os
import random
import re
import shutil
import sqlite3
import sys
import time
import uuid
from contextlib import closing
from dataclasses import dataclass, field
from datetime import timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import urlsplit

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv


PROJECT_DIR = Path(__file__).resolve().parent
DATA_DIR = PROJECT_DIR / "data"
LOG_DIR = PROJECT_DIR / "logs"
load_dotenv(PROJECT_DIR / ".env")

WEBHOOK_URL_PATTERN = re.compile(r"^/api/webhooks/\d+/[^/]+/?$")
TOKEN_PLACEHOLDER = "REPLACE_WITH_DISCORD_BOT_TOKEN"
BOT_COUNT = 3
MUSIC_DIR = PROJECT_DIR / "music"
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


def bot_key(number: int) -> str:
    return f"bot{number}"


def webhook_config_path(number: int) -> Path:
    return DATA_DIR / bot_key(number) / "webhook_config.json"


def welcome_config_path(number: int) -> Path:
    return DATA_DIR / bot_key(number) / "welcome_config.json"


def rpg_database_path(number: int) -> Path:
    return DATA_DIR / bot_key(number) / "rpg.sqlite3"


def bot3_database_path() -> Path:
    return DATA_DIR / "bot3" / "features.sqlite3"


@dataclass
class GuildMusicSession:
    queue: list[Path] = field(default_factory=list)
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    voice: discord.VoiceClient | None = None
    current: Path | None = None
    worker: asyncio.Task[None] | None = None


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


def save_channel_config(number: int, channels: dict[str, str]) -> None:
    path = welcome_config_path(number)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(".tmp")
    temporary_path.write_text(
        json.dumps(channels, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary_path.replace(path)


def initialize_rpg_database(number: int) -> None:
    path = rpg_database_path(number)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS characters (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                character_name TEXT NOT NULL COLLATE NOCASE,
                level INTEGER NOT NULL DEFAULT 1,
                xp INTEGER NOT NULL DEFAULT 0,
                gold INTEGER NOT NULL DEFAULT 0,
                next_adventure_at REAL NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id),
                UNIQUE (guild_id, character_name)
            )
            """
        )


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


def is_self_assignable_role(role: discord.Role) -> bool:
    if role.id == role.guild.id or role.managed:
        return False
    return not any(
        getattr(role.permissions, permission)
        for permission in ROLE_BUTTON_BLOCKED_PERMISSIONS
    )


def resolve_music_file(file_name: str) -> Path:
    if (
        not file_name
        or Path(file_name).name != file_name
        or "/" in file_name
        or "\\" in file_name
    ):
        raise ValueError("請只輸入 music 資料夾內的音檔名稱。")

    music_root = MUSIC_DIR.resolve()
    try:
        music_file = (MUSIC_DIR / file_name).resolve(strict=True)
    except FileNotFoundError as error:
        raise ValueError("找不到這個音檔；請先上傳到 music 資料夾。") from error
    except OSError as error:
        raise ValueError("無法讀取指定的音檔；請確認檔案權限。") from error

    if music_root not in music_file.parents:
        raise ValueError("音檔必須位於 music 資料夾內。")
    if music_file.suffix.lower() not in {
        ".aac",
        ".flac",
        ".m4a",
        ".mp3",
        ".ogg",
        ".wav",
    }:
        raise ValueError("支援的格式：AAC、FLAC、M4A、MP3、OGG、WAV。")
    if not music_file.is_file():
        raise ValueError("指定的路徑不是音檔。")
    if music_file.stat().st_size > 100 * 1024 * 1024:
        raise ValueError("單一音檔上限為 100 MB。")
    return music_file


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
    welcome_channels = (
        load_channel_config(number, logger) if number == 3 else {}
    )
    if number == 2:
        initialize_rpg_database(number)
    if number == 3:
        initialize_bot3_database()
        MUSIC_DIR.mkdir(parents=True, exist_ok=True)
        if shutil.which("ffmpeg") is None:
            logger.warning("FFmpeg is not installed; Bot 3 music playback is unavailable")

    intents = discord.Intents.default()
    intents.members = True

    class ConfiguredBot(commands.Bot):
        async def setup_hook(self) -> None:
            await self.tree.sync()
            logger.info("Global slash commands synced; propagation may take up to an hour")

    client = ConfiguredBot(command_prefix="!", intents=intents)

    @client.event
    async def on_ready() -> None:
        if client.user is None:
            return
        logger.info("Logged in as %s (ID: %s)", client.user, client.user.id)
        await client.change_presence(activity=discord.Game(name="/ping"))

    @client.event
    async def on_resumed() -> None:
        logger.info("Discord Gateway connection resumed")

    async def send_log(guild_id: int, embed: discord.Embed) -> bool:
        url = webhook_config.get(str(guild_id))
        if not url:
            return False

        try:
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
            or before.content == after.content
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

            webhook = discord.Webhook.from_url(url, client=client)
            try:
                webhook_info = await webhook.fetch()
            except discord.HTTPException:
                await interaction.response.send_message(
                    "無法驗證這個 Webhook。請確認網址正確，且 Webhook 仍有效。",
                    ephemeral=True,
                )
                return

            if webhook_info.guild_id != interaction.guild.id:
                await interaction.response.send_message(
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
                await interaction.response.send_message(
                    "儲存設定失敗，請檢查機器人資料夾的寫入權限。",
                    ephemeral=True,
                )
                return

            webhook_config.clear()
            webhook_config.update(updated_config)
            logger.info("Saved webhook configuration for guild %s", interaction.guild.id)
            await interaction.response.send_message(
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
        rpg_group = app_commands.Group(
            name="rpg",
            description="角色扮演冒險遊戲",
        )

        @rpg_group.command(name="create", description="建立你的冒險角色")
        @app_commands.describe(name="角色名稱（2 到 24 個字元）")
        async def rpg_create(
            interaction: discord.Interaction,
            name: str,
        ) -> None:
            if interaction.guild_id is None:
                await interaction.response.send_message(
                    "RPG 指令只能在伺服器中使用。",
                    ephemeral=True,
                )
                return

            character_name = name.strip()
            if not 2 <= len(character_name) <= 24:
                await interaction.response.send_message(
                    "角色名稱長度需為 2 到 24 個字元。",
                    ephemeral=True,
                )
                return

            path = rpg_database_path(number)
            try:
                already_has_character = False
                with closing(
                    sqlite3.connect(path, timeout=10)
                ) as connection, connection:
                    existing = connection.execute(
                        "SELECT 1 FROM characters WHERE guild_id = ? AND user_id = ?",
                        (interaction.guild_id, interaction.user.id),
                    ).fetchone()
                    if existing:
                        already_has_character = True
                    else:
                        connection.execute(
                            """
                            INSERT INTO characters (guild_id, user_id, character_name)
                            VALUES (?, ?, ?)
                            """,
                            (
                                interaction.guild_id,
                                interaction.user.id,
                                character_name,
                            ),
                        )
            except sqlite3.IntegrityError:
                await interaction.response.send_message(
                    "這個伺服器已有人使用相同的角色名稱。",
                    ephemeral=True,
                )
                return
            except sqlite3.Error:
                logger.exception("Could not create RPG character")
                await interaction.response.send_message(
                    "建立角色失敗，請稍後再試。",
                    ephemeral=True,
                )
                return
            if already_has_character:
                await interaction.response.send_message(
                    "你已經建立角色，請使用 `/rpg profile` 查看。",
                    ephemeral=True,
                )
                return

            logger.info(
                "RPG character created guild=%s user=%s",
                interaction.guild_id,
                interaction.user.id,
            )
            await interaction.response.send_message(
                f"角色 **{discord.utils.escape_markdown(character_name)}** 建立完成！"
                "使用 `/rpg adventure` 開始冒險。",
                ephemeral=True,
            )

        @rpg_group.command(name="profile", description="查看你的角色狀態")
        async def rpg_profile(interaction: discord.Interaction) -> None:
            if interaction.guild_id is None:
                await interaction.response.send_message(
                    "RPG 指令只能在伺服器中使用。",
                    ephemeral=True,
                )
                return
            try:
                with closing(
                    sqlite3.connect(rpg_database_path(number), timeout=10)
                ) as connection, connection:
                    character = connection.execute(
                        """
                        SELECT character_name, level, xp, gold
                        FROM characters
                        WHERE guild_id = ? AND user_id = ?
                        """,
                        (interaction.guild_id, interaction.user.id),
                    ).fetchone()
            except sqlite3.Error:
                logger.exception("Could not read RPG profile")
                await interaction.response.send_message(
                    "讀取角色資料失敗，請稍後再試。",
                    ephemeral=True,
                )
                return
            if character is None:
                await interaction.response.send_message(
                    "你還沒有角色，請先使用 `/rpg create`。",
                    ephemeral=True,
                )
                return

            name, level, xp, gold = character
            embed = discord.Embed(
                title=f"冒險者：{discord.utils.escape_markdown(name)}",
                color=discord.Color.green(),
            )
            embed.add_field(name="等級", value=str(level), inline=True)
            embed.add_field(name="經驗值", value=f"{xp}/{level * 100}", inline=True)
            embed.add_field(name="金幣", value=str(gold), inline=True)
            await interaction.response.send_message(embed=embed, ephemeral=True)

        @rpg_group.command(name="adventure", description="進行一次冒險並取得獎勵")
        async def rpg_adventure(interaction: discord.Interaction) -> None:
            if interaction.guild_id is None:
                await interaction.response.send_message(
                    "RPG 指令只能在伺服器中使用。",
                    ephemeral=True,
                )
                return

            now = time.time()
            result: tuple[str, int, int, int, int] | None = None
            remaining_seconds = 0
            path = rpg_database_path(number)
            try:
                with closing(
                    sqlite3.connect(path, timeout=10, isolation_level=None)
                ) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    character = connection.execute(
                        """
                        SELECT character_name, level, xp, gold, next_adventure_at
                        FROM characters
                        WHERE guild_id = ? AND user_id = ?
                        """,
                        (interaction.guild_id, interaction.user.id),
                    ).fetchone()
                    if character is None:
                        connection.rollback()
                    elif character[4] > now:
                        remaining_seconds = max(
                            1,
                            math.ceil(character[4] - now),
                        )
                        connection.rollback()
                    else:
                        name, level, xp, gold, _ = character
                        xp_reward = random.randint(20, 40)
                        gold_reward = random.randint(5, 20)
                        xp += xp_reward
                        old_level = level
                        while xp >= level * 100:
                            xp -= level * 100
                            level += 1
                        connection.execute(
                            """
                            UPDATE characters
                            SET level = ?, xp = ?, gold = ?, next_adventure_at = ?
                            WHERE guild_id = ? AND user_id = ?
                            """,
                            (
                                level,
                                xp,
                                gold + gold_reward,
                                now + 3600,
                                interaction.guild_id,
                                interaction.user.id,
                            ),
                        )
                        connection.commit()
                        result = (name, xp_reward, gold_reward, level, old_level)
            except sqlite3.Error:
                logger.exception("Could not process RPG adventure")
                await interaction.response.send_message(
                    "冒險失敗，請稍後再試。",
                    ephemeral=True,
                )
                return

            if result is None and remaining_seconds == 0:
                await interaction.response.send_message(
                    "你還沒有角色，請先使用 `/rpg create`。",
                    ephemeral=True,
                )
                return
            if result is None:
                minutes_left = max(1, (remaining_seconds + 59) // 60)
                await interaction.response.send_message(
                    f"你需要休息一下，約 {minutes_left} 分鐘後可以再次冒險。",
                    ephemeral=True,
                )
                return

            name, xp_reward, gold_reward, level, old_level = result
            scenes = [
                "你在森林裡發現一座古老遺跡",
                "你協助旅商安全穿越山道",
                "你擊退洞穴中的魔物",
                "你在湖邊找到一只藏寶箱",
            ]
            level_message = (
                f"\n🎉 升級了！現在是 **等級 {level}**。"
                if level > old_level
                else ""
            )
            logger.info(
                "RPG adventure guild=%s user=%s xp=%s gold=%s",
                interaction.guild_id,
                interaction.user.id,
                xp_reward,
                gold_reward,
            )
            await interaction.response.send_message(
                f"{random.choice(scenes)}。\n"
                f"**{discord.utils.escape_markdown(name)}** 獲得 "
                f"{xp_reward} 經驗值和 {gold_reward} 金幣！{level_message}",
                ephemeral=True,
            )

        @rpg_group.command(name="leaderboard", description="查看本伺服器冒險者排行")
        async def rpg_leaderboard(interaction: discord.Interaction) -> None:
            if interaction.guild_id is None:
                await interaction.response.send_message(
                    "RPG 指令只能在伺服器中使用。",
                    ephemeral=True,
                )
                return
            try:
                with closing(
                    sqlite3.connect(rpg_database_path(number), timeout=10)
                ) as connection, connection:
                    rows = connection.execute(
                        """
                        SELECT character_name, level, xp, gold
                        FROM characters
                        WHERE guild_id = ?
                        ORDER BY level DESC, xp DESC, gold DESC
                        LIMIT 10
                        """,
                        (interaction.guild_id,),
                    ).fetchall()
            except sqlite3.Error:
                logger.exception("Could not read RPG leaderboard")
                await interaction.response.send_message(
                    "讀取排行榜失敗，請稍後再試。",
                    ephemeral=True,
                )
                return
            if not rows:
                await interaction.response.send_message(
                    "目前還沒有冒險者，使用 `/rpg create` 建立角色吧！",
                    ephemeral=True,
                )
                return
            lines = [
                f"**{position}. {discord.utils.escape_markdown(row[0])}** — "
                f"Lv.{row[1]}（{row[2]} XP，{row[3]} 金幣）"
                for position, row in enumerate(rows, start=1)
            ]
            embed = discord.Embed(
                title="冒險者排行榜",
                description="\n".join(lines),
                color=discord.Color.gold(),
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)

        client.tree.add_command(rpg_group)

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
        else:
            logger.error("Slash command failed: %s", type(error).__name__)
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

    @client.tree.command(name="say", description="讓機器人說一句話")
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
        role_help = {
            1: (
                "**管理**\n"
                "`/mod kick` 踢出成員\n"
                "`/mod ban` 封鎖成員\n"
                "`/mod timeout` 暫時限制成員\n"
                "`/mod purge` 清除訊息"
            ),
            2: (
                "**RPG**\n"
                "`/rpg create` 建立角色\n"
                "`/rpg profile` 查看角色\n"
                "`/rpg adventure` 冒險並取得獎勵\n"
                "`/rpg leaderboard` 查看排行"
            ),
            3: (
                "**歡迎通知**\n"
                "`/welcome set` 設定通知頻道；`/welcome remove` 停用\n\n"
                "**抽獎**\n"
                "`/giveaway create` 設定獎品、時間與中獎人數\n\n"
                "**按鈕身分組**\n"
                "`/rolebutton create` 建立面板；`/rolebutton remove` 移除\n\n"
                "**本機音樂**\n"
                "`/music list` 列出音檔；`/music play` 播放\n"
                "`/music queue` 查看佇列；`/music skip` 跳過；`/music stop` 停止"
            ),
        }[number]
        embed = discord.Embed(
            title=f"{bot_key(number).upper()} 指令說明",
            description=(
                f"{role_help}\n\n"
                "**共用指令**\n"
                "`/ping` 測試延遲\n"
                "`/info` 機器人資訊\n"
                "`/say` 傳送訊息\n"
                "`/webhooklog` 設定、測試或移除日誌 Webhook"
            ),
            color=discord.Color.blurple(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    if number == 3:
        register_bot3_features(
            client=client,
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
    music_sessions: dict[int, GuildMusicSession] = {}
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
            await interaction.response.send_message(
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
        await interaction.response.send_message(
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
            await interaction.response.send_message(
                "身分組更新失敗，請確認機器人權限與身分組順位。",
                ephemeral=True,
            )
            return

        await interaction.response.send_message(result, ephemeral=True)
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
        registered_view = registered_giveaway_views.pop(giveaway_id, None)
        if registered_view is not None and message_id is not None:
            client.remove_view(registered_view, message_id=message_id)

        if message_id is not None:
            try:
                message = await channel.fetch_message(message_id)
                await message.edit(view=GiveawayView(giveaway_id, disabled=True))
            except discord.NotFound:
                logger.warning("Giveaway message %s no longer exists", message_id)
            except discord.HTTPException as error:
                logger.error("Could not update giveaway message (HTTP %s)", error.status)
                return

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

        with closing(
            sqlite3.connect(database_path, timeout=10)
        ) as connection, connection:
            connection.execute(
                "UPDATE giveaways SET message_id = ? WHERE giveaway_id = ?",
                (message.id, giveaway_id),
            )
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
        if interaction.guild is None or not message_id.isdigit():
            await interaction.response.send_message(
                "請在伺服器中輸入有效的訊息 ID。",
                ephemeral=True,
            )
            return

        panel_id = int(message_id)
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
        if panel is None:
            await interaction.response.send_message(
                "找不到這個伺服器的身分組按鈕設定。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        with closing(
            sqlite3.connect(database_path, timeout=10)
        ) as connection, connection:
            connection.execute(
                "DELETE FROM role_panels WHERE message_id = ?",
                (panel_id,),
            )

        registered_view = registered_role_views.pop(panel_id, None)
        if registered_view is not None:
            client.remove_view(registered_view, message_id=panel_id)

        channel = interaction.guild.get_channel(panel[0])
        if channel is None:
            try:
                channel = await client.fetch_channel(panel[0])
            except discord.HTTPException as error:
                logger.error("Could not fetch role button channel (HTTP %s)", error.status)
                await interaction.followup.send(
                    "設定已移除，但 Bot 無法編輯舊按鈕訊息；請手動刪除。",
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
                    "設定已移除，但按鈕訊息無法編輯；請手動刪除舊訊息。",
                    ephemeral=True,
                )
                return
        else:
            logger.error("Role button channel %s is unavailable", panel[0])
            await interaction.followup.send(
                "設定已移除，但原頻道無法存取；請手動刪除舊按鈕訊息。",
                ephemeral=True,
            )
            return

        logger.info(
            "Removed role button guild=%s message=%s",
            interaction.guild.id,
            panel_id,
        )
        await interaction.followup.send("已移除身分組按鈕。", ephemeral=True)

    client.tree.add_command(role_group)

    async def music_worker(
        guild_id: int,
        session: GuildMusicSession,
        ffmpeg_path: str,
    ) -> None:
        loop = asyncio.get_running_loop()
        while True:
            if not session.queue:
                session.changed.clear()
                await session.changed.wait()
                continue

            track = session.queue.pop(0)
            voice = session.voice
            if voice is None or not voice.is_connected():
                logger.error("Music voice connection is unavailable for guild %s", guild_id)
                session.current = None
                continue

            session.current = track
            finished = asyncio.Event()
            playback_errors: list[Exception] = []

            def after_playback(error: Exception | None) -> None:
                if error is not None:
                    playback_errors.append(error)
                loop.call_soon_threadsafe(finished.set)

            try:
                source = discord.FFmpegOpusAudio(
                    str(track),
                    executable=ffmpeg_path,
                )
                voice.play(source, after=after_playback)
            except (discord.DiscordException, OSError, RuntimeError) as error:
                logger.error(
                    "Could not play local audio file %s: %s",
                    track.name,
                    type(error).__name__,
                )
                session.current = None
                continue

            await finished.wait()
            if playback_errors:
                logger.error(
                    "Playback failed for %s: %s",
                    track.name,
                    type(playback_errors[0]).__name__,
                )
            session.current = None

    music_group = app_commands.Group(
        name="music",
        description="播放已上傳至 music 資料夾的音檔",
    )

    @music_group.command(name="list", description="列出 music 資料夾中的音檔")
    async def music_list(interaction: discord.Interaction) -> None:
        MUSIC_DIR.mkdir(parents=True, exist_ok=True)
        try:
            files = sorted(
                path.name
                for path in MUSIC_DIR.iterdir()
                if path.is_file()
                and path.suffix.lower()
                in {".aac", ".flac", ".m4a", ".mp3", ".ogg", ".wav"}
            )
        except OSError as error:
            logger.error("Could not list music directory: %s", type(error).__name__)
            await interaction.response.send_message(
                "無法讀取 music 資料夾，請確認主機檔案權限。",
                ephemeral=True,
            )
            return
        if not files:
            message = "music 資料夾目前沒有支援的音檔。"
        else:
            message = "可播放音檔：\n" + "\n".join(
                f"• `{discord.utils.escape_markdown(file_name)}`"
                for file_name in files[:30]
            )
        await interaction.response.send_message(
            message,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @music_group.command(name="play", description="播放 music 資料夾中的音檔")
    @app_commands.describe(file_name="音檔名稱，可先使用 /music list 查看")
    async def music_play(
        interaction: discord.Interaction,
        file_name: str,
    ) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                "音樂播放只能在伺服器中使用。",
                ephemeral=True,
            )
            return
        try:
            music_file = resolve_music_file(file_name.strip())
        except ValueError as error:
            await interaction.response.send_message(
                str(error),
                ephemeral=True,
            )
            return

        ffmpeg_path = shutil.which("ffmpeg")
        if ffmpeg_path is None:
            logger.warning("Music playback requested but FFmpeg is unavailable")
            await interaction.response.send_message(
                "此主機尚未安裝 FFmpeg，請先請主機管理員安裝後再播放。",
                ephemeral=True,
            )
            return
        if interaction.user.voice is None or interaction.user.voice.channel is None:
            await interaction.response.send_message(
                "請先加入語音頻道。",
                ephemeral=True,
            )
            return

        voice_channel = interaction.user.voice.channel
        if not isinstance(voice_channel, discord.VoiceChannel):
            await interaction.response.send_message(
                "目前只支援一般語音頻道，不支援 Stage 頻道。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        voice = interaction.guild.voice_client
        if voice is not None and voice.is_connected():
            if voice.channel != voice_channel:
                await interaction.followup.send(
                    "Bot 3 已在另一個語音頻道播放音樂。",
                    ephemeral=True,
                )
                return
        else:
            try:
                voice = await voice_channel.connect()
            except (discord.DiscordException, OSError, RuntimeError) as error:
                logger.error("Voice connection failed: %s", type(error).__name__)
                await interaction.followup.send(
                    "無法加入語音頻道；請確認 Bot 3 有「連線」和「發言」權限，"
                    "並確認主機已安裝語音相依套件。",
                    ephemeral=True,
                )
                return

        session = music_sessions.get(interaction.guild.id)
        if session is None:
            session = GuildMusicSession(voice=voice)
            music_sessions[interaction.guild.id] = session
        else:
            session.voice = voice
        if len(session.queue) >= 25:
            await interaction.followup.send(
                "播放佇列已滿（最多 25 首），請稍後再加入。",
                ephemeral=True,
            )
            return
        session.queue.append(music_file)
        session.changed.set()
        if session.worker is None or session.worker.done():
            session.worker = asyncio.create_task(
                music_worker(interaction.guild.id, session, ffmpeg_path)
            )

        position = len(session.queue)
        await interaction.followup.send(
            "已加入播放佇列"
            f"（第 {position} 首）：`{discord.utils.escape_markdown(music_file.name)}`",
            ephemeral=True,
        )
        logger.info(
            "Queued local audio guild=%s file=%s",
            interaction.guild.id,
            music_file.name,
        )

    def user_in_music_voice(
        interaction: discord.Interaction,
        session: GuildMusicSession | None,
    ) -> bool:
        return bool(
            isinstance(interaction.user, discord.Member)
            and interaction.user.voice is not None
            and session is not None
            and session.voice is not None
            and interaction.user.voice.channel == session.voice.channel
        )

    @music_group.command(name="queue", description="查看目前播放與等待佇列")
    async def music_queue(interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message(
                "此指令只能在伺服器中使用。",
                ephemeral=True,
            )
            return
        session = music_sessions.get(interaction.guild_id)
        if session is None or (session.current is None and not session.queue):
            message = "目前沒有播放或等待中的音檔。"
        else:
            lines = []
            if session.current is not None:
                lines.append(
                    "正在播放："
                    f"`{discord.utils.escape_markdown(session.current.name)}`"
                )
            lines.extend(
                f"{index}. `{discord.utils.escape_markdown(path.name)}`"
                for index, path in enumerate(session.queue, start=1)
            )
            message = "\n".join(lines)
        await interaction.response.send_message(
            message,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @music_group.command(name="skip", description="跳過目前播放的音檔")
    async def music_skip(interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message(
                "此指令只能在伺服器中使用。",
                ephemeral=True,
            )
            return
        session = music_sessions.get(interaction.guild_id)
        if not user_in_music_voice(interaction, session):
            await interaction.response.send_message(
                "請加入 Bot 3 所在的語音頻道後再使用。",
                ephemeral=True,
            )
            return
        if (
            session is None
            or session.voice is None
            or not session.voice.is_playing()
        ):
            await interaction.response.send_message(
                "目前沒有正在播放的音檔。",
                ephemeral=True,
            )
            return
        session.voice.stop()
        await interaction.response.send_message("已跳過目前音檔。", ephemeral=True)

    @music_group.command(name="stop", description="停止播放並離開語音頻道")
    async def music_stop(interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message(
                "此指令只能在伺服器中使用。",
                ephemeral=True,
            )
            return
        session = music_sessions.get(interaction.guild_id)
        if not user_in_music_voice(interaction, session):
            await interaction.response.send_message(
                "請加入 Bot 3 所在的語音頻道後再使用。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        assert session is not None
        session.queue.clear()
        session.changed.set()
        voice = session.voice
        disconnect_failed = False
        if voice is not None:
            voice.stop()
            if voice.is_connected():
                try:
                    await voice.disconnect()
                except discord.HTTPException as error:
                    logger.error("Voice disconnect failed (HTTP %s)", error.status)
                    disconnect_failed = True
        if session.worker is not None and not session.worker.done():
            session.worker.cancel()
            try:
                await session.worker
            except asyncio.CancelledError:
                pass
        music_sessions.pop(interaction.guild_id, None)
        if disconnect_failed:
            message = "已停止播放並清空佇列，但離開語音頻道失敗；請稍後重試。"
        else:
            message = "已停止播放、清空佇列並離開語音頻道。"
        await interaction.followup.send(message, ephemeral=True)

    client.tree.add_command(music_group)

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
