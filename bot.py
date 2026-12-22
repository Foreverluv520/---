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
from i18n import TranslationManager
from giveaway_system import GiveawayManager
from reaction_roles import RolePanelManager
from welcome_leave import WelcomeLeaveManager
from message_logs import MessageLogsManager
from command_logs import CommandLogsManager
from say_webhook import handle_say_webhook, initialize_say_database, MAX_MESSAGE_LENGTH


PROJECT_DIR = Path(__file__).resolve().parent
DATA_DIR = PROJECT_DIR / "data"
LOG_DIR = PROJECT_DIR / "logs"
load_dotenv(PROJECT_DIR / ".env")

WEBHOOK_URL_PATTERN = re.compile(r"^/api/webhooks/\d+/[^/]+/?$")
TOKEN_PLACEHOLDER = "REPLACE_WITH_DISCORD_BOT_TOKEN"
BOT_NAME = "bot"
LEGACY_BOT_LABELS = {
    1: "management",
    2: "rpg",
    3: "community",
    4: "previous",
}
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


def bot_data_path() -> Path:
    return DATA_DIR / BOT_NAME


def webhook_config_path() -> Path:
    return bot_data_path() / "webhook_config.json"


def welcome_config_path() -> Path:
    return bot_data_path() / "welcome_config.json"


def presence_config_path() -> Path:
    return bot_data_path() / "presence_config.json"


def rpg_database_path() -> Path:
    return bot_data_path() / "rpg.sqlite3"


def giveaway_database_path() -> Path:
    return bot_data_path() / "features.sqlite3"


def say_database_path() -> Path:
    return bot_data_path() / "say.sqlite3"


def community_database_path() -> Path:
    return bot_data_path() / "community.sqlite3"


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


def compute_reroll_winners(
    entries: Iterable[int],
    current_winners: Iterable[int],
    previous_winners: Iterable[int],
    winner_count: int,
) -> list[int]:
    previous = set(current_winners) | set(previous_winners)
    return select_reroll_winners(entries, previous, winner_count)


def parse_snowflake(value: str) -> int | None:
    if not value.isascii() or not value.isdecimal() or len(value) > 19:
        return None
    snowflake = int(value)
    if not 0 < snowflake <= 2**63 - 1:
        return None
    return snowflake


def find_giveaway_by_message(
    database_path: Path, message_id: int
) -> str | None:
    """根據訊息 ID 找出對應的抽獎 ID（若該抽獎仍活躍）。

    回傳 giveaway_id；找不到或已結束/不存在則回傳 None。
    """
    try:
        with closing(sqlite3.connect(database_path, timeout=10)) as connection:
            row = connection.execute(
                """
                SELECT giveaway_id
                FROM giveaways
                WHERE message_id = ? AND status = 'active'
                """,
                (message_id,),
            ).fetchone()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    return str(row[0])


def toggle_reaction_participation(
    database_path: Path,
    giveaway_id: str,
    user_id: int,
    add: bool,
) -> str:
    """切換使用者的反應參加狀態。

    回傳結果：joined / left / already_joined / not_participant /
    closed / not_found。
    """
    try:
        with closing(
            sqlite3.connect(database_path, timeout=10, isolation_level=None)
        ) as connection:
            connection.execute("BEGIN IMMEDIATE")
            giveaway = connection.execute(
                """
                SELECT ends_at, status
                FROM giveaways
                WHERE giveaway_id = ?
                """,
                (giveaway_id,),
            ).fetchone()
            if giveaway is None:
                connection.commit()
                return "not_found"
            if giveaway[1] != "active" or giveaway[0] <= time.time():
                connection.commit()
                return "closed"
            if add:
                try:
                    connection.execute(
                        """
                        INSERT INTO giveaway_entries (giveaway_id, user_id)
                        VALUES (?, ?)
                        """,
                        (giveaway_id, user_id),
                    )
                    connection.commit()
                    return "joined"
                except sqlite3.IntegrityError:
                    connection.commit()
                    return "already_joined"
            else:
                cursor = connection.execute(
                    """
                    DELETE FROM giveaway_entries
                    WHERE giveaway_id = ? AND user_id = ?
                    """,
                    (giveaway_id, user_id),
                )
                connection.commit()
                if cursor.rowcount == 0:
                    return "not_participant"
                return "left"
    except sqlite3.Error:
        return "not_found"


def message_edit_has_changed(
    before: discord.Message,
    after: discord.Message,
) -> bool:
    return (
        before.content != after.content
        or before.edited_at != after.edited_at
    )


def giveaway_result_description(prize: str, winner_ids: Iterable[int]) -> str:
    winners = list(winner_ids)
    escaped_prize = discord.utils.escape_markdown(prize)
    if not winners:
        return f"獎品：**{escaped_prize}**\n\n本次抽獎沒有參加者。"
    winner_mentions = "\n".join(f"• <@{user_id}>" for user_id in winners)
    return f"獎品：**{escaped_prize}**\n\n得主：\n{winner_mentions}"


def get_logger() -> logging.Logger:
    key = BOT_NAME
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


def load_webhooks() -> dict[str, str]:
    path = webhook_config_path()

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


def save_webhooks(webhooks: dict[str, str]) -> None:
    path = webhook_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(".tmp")
    temporary_path.write_text(
        json.dumps(webhooks, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary_path.replace(path)


def load_channel_config(logger: logging.Logger) -> dict[str, str]:
    path = welcome_config_path()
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


def load_presence_config() -> dict[str, str | None]:
    path = presence_config_path()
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


def save_channel_config(channels: dict[str, str]) -> None:
    path = welcome_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(".tmp")
    temporary_path.write_text(
        json.dumps(channels, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary_path.replace(path)


def save_presence_config(settings: dict[str, str | None]) -> None:
    path = presence_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(".tmp")
    temporary_path.write_text(
        json.dumps(settings, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary_path.replace(path)


def migrate_legacy_layout(logger: logging.Logger) -> None:
    bot_data_path().mkdir(parents=True, exist_ok=True)

    def read_webhook_file(path: Path) -> dict[str, str]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise RuntimeError(f"無法遷移設定檔 {path}") from error
        if not isinstance(data, dict) or not all(
            isinstance(guild_id, str) and isinstance(url, str)
            for guild_id, url in data.items()
        ):
            raise RuntimeError(f"{path} 格式錯誤")
        return data

    def archive_legacy_file(source: Path, label: str) -> None:
        archive = bot_data_path() / "archive"
        archive.mkdir(parents=True, exist_ok=True)
        target = archive / f"legacy-{label}-{source.name}"
        suffix = 1
        while target.exists():
            target = archive / f"legacy-{label}-{suffix}-{source.name}"
            suffix += 1
        try:
            source.replace(target)
        except OSError as error:
            raise RuntimeError(f"無法整理舊資料 {source}") from error

    webhook_path = webhook_config_path()
    legacy_webhook_files = [
        path
        for path in (
            PROJECT_DIR / "webhook_config.json",
            *(
                DATA_DIR / f"bot{legacy_number}" / "webhook_config.json"
                for legacy_number in range(1, 5)
            ),
        )
        if path.exists()
    ]
    if not webhook_path.exists():
        merged_webhooks: dict[str, str] = {}
        for legacy_path in legacy_webhook_files:
            merged_webhooks.update(read_webhook_file(legacy_path))
        if merged_webhooks:
            try:
                save_webhooks(merged_webhooks)
            except OSError as error:
                raise RuntimeError(
                    f"無法遷移 Webhook 設定至 {webhook_path}"
                ) from error
    for legacy_path in legacy_webhook_files:
        if legacy_path.exists():
            directory_name = legacy_path.parent.name
            legacy_label = "root"
            if directory_name.startswith("bot"):
                try:
                    legacy_label = LEGACY_BOT_LABELS.get(
                        int(directory_name[3:]),
                        "previous",
                    )
                except ValueError:
                    legacy_label = "previous"
            archive_legacy_file(legacy_path, legacy_label)

    database_files = (
        ("bot1", "antinuke.sqlite3", "antinuke.sqlite3", "management"),
        ("bot2", "rpg.sqlite3", "rpg.sqlite3", "rpg"),
        ("bot3", "features.sqlite3", "features.sqlite3", "community"),
        ("bot3", "community.sqlite3", "community.sqlite3", "community"),
    )
    for source_directory, file_name, target_name, label in database_files:
        source = DATA_DIR / source_directory / file_name
        target = bot_data_path() / target_name
        if not source.exists():
            continue
        if target.exists():
            archive_legacy_file(source, label)
        else:
            try:
                source.replace(target)
            except OSError as error:
                raise RuntimeError(f"無法遷移資料庫 {source}") from error

    config_files = (
        (
            "welcome_config.json",
            ("bot3", "bot4", "bot2", "bot1"),
            "community",
        ),
        (
            "presence_config.json",
            ("bot4", "bot3", "bot2", "bot1"),
            "previous",
        ),
    )
    for file_name, source_directories, label in config_files:
        target = bot_data_path() / file_name
        for source_directory in source_directories:
            source = DATA_DIR / source_directory / file_name
            if not source.exists():
                continue
            if target.exists():
                archive_legacy_file(source, label)
            else:
                try:
                    source.replace(target)
                except OSError as error:
                    raise RuntimeError(f"無法遷移設定檔 {source}") from error

    log_archives = LOG_DIR / "archive"
    for legacy_number, label in LEGACY_BOT_LABELS.items():
        source = LOG_DIR / f"bot{legacy_number}.log"
        if not source.exists():
            continue
        log_archives.mkdir(parents=True, exist_ok=True)
        target = log_archives / f"legacy-{label}.log"
        suffix = 1
        while target.exists():
            target = log_archives / f"legacy-{label}-{suffix}.log"
            suffix += 1
        try:
            source.replace(target)
        except OSError as error:
            raise RuntimeError(f"無法封存舊日誌 {source}") from error

    for legacy_number in range(1, 5):
        old_directory = DATA_DIR / f"bot{legacy_number}"
        if old_directory.exists():
            label = LEGACY_BOT_LABELS[legacy_number]
            for old_file in old_directory.iterdir():
                if old_file.is_file():
                    archive_legacy_file(old_file, label)
            try:
                old_directory.rmdir()
            except OSError:
                logger.warning(
                    "Legacy data folder %s still contains unmigrated files",
                    old_directory.name,
                )
    logger.info("Consolidated legacy files under the single bot layout")


def _add_column_if_missing(
    connection: sqlite3.Connection, table: str, column: str, definition: str
) -> None:
    """若資料表缺少指定欄位，則以 ALTER TABLE 新增（安全 migration）。

    僅在欄位不存在時變更結構，避免重複建立欄位並保留既有資料。
    """
    existing = {
        row[1]
        for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
    }
    if column not in existing:
        connection.execute(
            f'ALTER TABLE {table} ADD COLUMN {column} {definition}'
        )


def initialize_giveaway_database() -> None:
    path = giveaway_database_path()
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
                description TEXT,
                winner_count INTEGER NOT NULL,
                participant_count INTEGER NOT NULL DEFAULT 0,
                ends_at REAL NOT NULL,
                started_at REAL,
                status TEXT NOT NULL DEFAULT 'active',
                winners_json TEXT NOT NULL DEFAULT '[]',
                announced_at REAL,
                notification_channel_id INTEGER,
                notify_role_id INTEGER,
                custom_notification_message TEXT,
                notification_sent INTEGER DEFAULT 0,
                reaction_enabled INTEGER DEFAULT 0
            )
            """
        )
        # Add missing columns for existing databases (migration)
        _add_column_if_missing(connection, "giveaways", "description", "TEXT")
        _add_column_if_missing(connection, "giveaways", "participant_count", "INTEGER NOT NULL DEFAULT 0")
        _add_column_if_missing(connection, "giveaways", "ended_at", "REAL")
        _add_column_if_missing(connection, "giveaways", "started_at", "REAL")
        _add_column_if_missing(connection, "giveaways", "notification_channel_id", "INTEGER")
        _add_column_if_missing(connection, "giveaways", "notify_role_id", "INTEGER")
        _add_column_if_missing(connection, "giveaways", "custom_notification_message", "TEXT")
        _add_column_if_missing(connection, "giveaways", "notification_sent", "INTEGER DEFAULT 0")
        _add_column_if_missing(
            connection, "giveaways", "reaction_enabled", "INTEGER DEFAULT 0"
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
        _add_column_if_missing(connection, "role_panels", "emoji", "TEXT NOT NULL DEFAULT ''")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS giveaway_winner_history (
                giveaway_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                PRIMARY KEY (giveaway_id, user_id)
            )
            """
        )
        _add_column_if_missing(connection, "giveaway_winner_history", "reroll_count", "INTEGER DEFAULT 0")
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
                    logging.getLogger("discord_bot.bot").warning(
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


def get_token() -> str | None:
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if token == TOKEN_PLACEHOLDER:
        token = ""
    if not token or token == TOKEN_PLACEHOLDER:
        return None
    return token


def create_bot() -> commands.Bot:
    logger = get_logger()
    migrate_legacy_layout(logger)
    webhook_config = load_webhooks()
    presence_settings = load_presence_config()
    welcome_channels = load_channel_config(logger)
    features = {"management", "rpg", "community"}
    initialize_rpg_database(rpg_database_path())
    initialize_antinuke_database(bot_data_path() / "antinuke.sqlite3")
    initialize_giveaway_database()
    initialize_say_database(say_database_path())

    intents = discord.Intents.default()
    intents.members = True
    # 訊息編輯/刪除日誌需要讀取訊息內容（Privileged Intent）
    intents.message_content = True

    class LoggedCommandTree(app_commands.CommandTree):
        async def interaction_check(
            self,
            interaction: discord.Interaction,
        ) -> bool:
            if interaction.type is not discord.InteractionType.autocomplete:
                data = interaction.data
                command_name = (
                    data.get("name", "unknown")
                    if isinstance(data, dict)
                    else "unknown"
                )
                options = data.get("options", []) if isinstance(data, dict) else []
                command_path = [str(command_name)]
                while isinstance(options, list):
                    subcommand = next(
                        (
                            option
                            for option in options
                            if isinstance(option, dict)
                            and option.get("type") in {1, 2}
                        ),
                        None,
                    )
                    if subcommand is None:
                        break
                    command_path.append(str(subcommand.get("name", "unknown")))
                    options = subcommand.get("options", [])

                guild = interaction.guild
                channel = interaction.channel
                full_command = " ".join(command_path)
                logger.info(
                    "Application command used command=%s user=%s user_id=%s "
                    "guild=%s guild_id=%s channel_id=%s",
                    full_command,
                    interaction.user,
                    interaction.user.id,
                    guild.name if guild is not None else "DM",
                    interaction.guild_id,
                    getattr(channel, "id", None),
                )
                if interaction.guild_id is not None:
                    command_log_url = webhook_config.get(
                        str(interaction.guild_id)
                    )
                    task = asyncio.create_task(
                        send_log_to_webhook(
                            command_log_url,
                            make_log_embed(
                                "指令使用",
                                f"指令：`/{full_command}`\n"
                                f"使用者：{interaction.user.mention} "
                                f"（ID：`{interaction.user.id}`）\n"
                                f"頻道 ID：`{getattr(channel, 'id', 'unknown')}`",
                            ),
                        )
                    )

                    def report_log_failure(
                        completed_task: asyncio.Task[bool],
                    ) -> None:
                        try:
                            completed_task.result()
                        except Exception:
                            logger.exception("Could not log application command")

                    task.add_done_callback(report_log_failure)
            return await super().interaction_check(interaction)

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

    client = ConfiguredBot(
        command_prefix="!",
        intents=intents,
        tree_cls=LoggedCommandTree,
    )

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
        # 恢復尚未結束的抽獎與身分組面板視圖
        try:
            await giveaway_manager.start_worker()
        except Exception:
            logger.exception("Failed to start giveaway worker")
        try:
            await role_panel_manager.restore_views()
        except Exception:
            logger.exception("Failed to restore role panels")
        activity_name = presence_settings["activity"]
        await client.change_presence(
            status=PRESENCE_STATUSES[presence_settings["status"] or "online"],
            activity=discord.Game(name=activity_name) if activity_name else None,
        )

    @client.event
    async def on_resumed() -> None:
        logger.info("Discord Gateway connection resumed")

    async def send_log(guild_id: int, embed: discord.Embed) -> bool:
        return await send_log_to_webhook(
            webhook_config.get(str(guild_id)),
            embed,
        )

    # 初始化新模組（send_log 已定義後可使用）
    i18n_manager = TranslationManager(bot_data_path() / "features.sqlite3")
    giveaway_manager = GiveawayManager(
        database_path=giveaway_database_path(),
        client=client,
        t=i18n_manager,
        send_log_callback=send_log,
    )
    role_panel_manager = RolePanelManager(
        database_path=giveaway_database_path(),
        client=client,
        t=i18n_manager,
        send_log_callback=send_log,
    )
    welcome_leave_manager = WelcomeLeaveManager(
        database_path=community_database_path(),
        client=client,
        t=i18n_manager,
    )
    message_logs_manager = MessageLogsManager(
        database_path=bot_data_path() / "message_logs.sqlite3",
        send_log_callback=send_log,
        t=i18n_manager,
    )
    command_logs_manager = CommandLogsManager(
        database_path=bot_data_path() / "command_logs.sqlite3",
        send_log_callback=send_log,
        t=i18n_manager,
    )

    async def send_log_to_webhook(
        url: str | None,
        embed: discord.Embed,
    ) -> bool:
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

    def _user_label(user: discord.User | discord.Member | None) -> str:
        """以 escaped 顯示名稱記錄使用者，避免在日誌中暴露原始 ID 與提及。"""
        if user is None:
            return "未知使用者"
        name = getattr(user, "display_name", None) or getattr(
            user, "name", None
        ) or "未知使用者"
        return discord.utils.escape_markdown(str(name))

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

        inviter_text = ""
        try:
            with closing(
                sqlite3.connect(community_database_path(), timeout=5)
            ) as connection:
                row = connection.execute(
                    """
                    SELECT inviter_id, invite_code
                    FROM invited_members
                    WHERE guild_id = ? AND member_id = ?
                    """,
                    (member.guild.id, member.id),
                ).fetchone()
            if row is not None:
                inviter_id, invite_code = row
                inviter_member = member.guild.get_member(inviter_id)
                inviter_name = _user_label(inviter_member) if inviter_member else "未知使用者"
                inviter_text = f"\n邀請人：{inviter_name}（代碼 `{invite_code}`）"
        except sqlite3.Error:
            logger.exception("Could not read invite attribution for welcome")

        name = discord.utils.escape_markdown(member.display_name)
        if joined:
            message = f"歡迎 **{name}** 加入伺服器！{inviter_text}"
        else:
            message = f"**{name}** 已離開伺服器。{inviter_text}"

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
                f"{_user_label(member)} 加入伺服器。",
            ),
        )
        await send_welcome(member, joined=True)

    @client.event
    async def on_member_remove(member: discord.Member) -> None:
        await send_log(
            member.guild.id,
            make_log_embed(
                "成員離開",
                f"{_user_label(member)} 離開伺服器。",
            ),
        )
        await send_welcome(member, joined=False)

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
        # 使用新模組記錄訊息編輯（包含內容）
        try:
            await message_logs_manager.log_message_edit(
                before.guild, before, after, editor=None
            )
        except Exception:
            logger.exception("Failed to log message edit")
        # 也發送舊式日誌
        await send_log(
            before.guild.id,
            make_log_embed(
                "訊息已編輯",
                f"作者：{_user_label(before.author)}\n"
                f"頻道：{before.channel.name}\n"
                f"訊息 ID：`{before.id}`",
            ),
        )

    @client.event
    async def on_message_delete(message: discord.Message) -> None:
        if message.guild is None or message.author.bot:
            return
        # 使用新模組記錄訊息刪除（包含內容）
        try:
            await message_logs_manager.log_message_delete(
                message.guild, message, deleter=None
            )
        except Exception:
            logger.exception("Failed to log message delete")
        await send_log(
            message.guild.id,
            make_log_embed(
                "訊息已刪除",
                f"作者：{_user_label(message.author)}\n"
                f"頻道：{message.channel.name}\n"
                f"訊息 ID：`{message.id}`",
            ),
        )

    @client.event
    async def on_raw_reaction_add(payload: discord.RawReactionActionEvent) -> None:
        if payload.user_id == (client.user.id if client.user else 0):
            return
        if payload.guild_id is None:
            return
        giveaway_id = find_giveaway_by_message(
            giveaway_database_path(), payload.message_id
        )
        if giveaway_id is None:
            return
        try:
            with closing(
                sqlite3.connect(giveaway_database_path(), timeout=5)
            ) as connection:
                enabled = connection.execute(
                    "SELECT reaction_enabled FROM giveaways WHERE giveaway_id = ?",
                    (giveaway_id,),
                ).fetchone()
            if not enabled or not enabled[0]:
                return
        except sqlite3.Error:
            return
        result = toggle_reaction_participation(
            giveaway_database_path(), giveaway_id, payload.user_id, True
        )
        logger.debug(
            "Reaction participation add giveaway=%s user=%s result=%s",
            giveaway_id,
            payload.user_id,
            result,
        )

    @client.event
    async def on_raw_reaction_remove(payload: discord.RawReactionActionEvent) -> None:
        if payload.guild_id is None:
            return
        giveaway_id = find_giveaway_by_message(
            giveaway_database_path(), payload.message_id
        )
        if giveaway_id is None:
            return
        try:
            with closing(
                sqlite3.connect(giveaway_database_path(), timeout=5)
            ) as connection:
                enabled = connection.execute(
                    "SELECT reaction_enabled FROM giveaways WHERE giveaway_id = ?",
                    (giveaway_id,),
                ).fetchone()
            if not enabled or not enabled[0]:
                return
        except sqlite3.Error:
            return
        toggle_reaction_participation(
            giveaway_database_path(), giveaway_id, payload.user_id, False
        )

    @client.event
    async def on_guild_channel_create(channel: discord.abc.GuildChannel) -> None:
        if channel.guild is None:
            return
        await send_log(
            channel.guild.id,
            make_log_embed(
                "頻道建立",
                f"頻道：{channel.mention}（`{channel.name}`，ID：`{channel.id}`）\n"
                f"類型：{type(channel).__name__}",
            ),
        )

    @client.event
    async def on_guild_channel_delete(channel: discord.abc.GuildChannel) -> None:
        if channel.guild is None:
            return
        await send_log(
            channel.guild.id,
            make_log_embed(
                "頻道刪除",
                f"頻道：`{channel.name}`（ID：`{channel.id}`）\n"
                f"類型：{type(channel).__name__}",
            ),
        )

    @client.event
    async def on_guild_role_create(role: discord.Role) -> None:
        if role.guild is None:
            return
        await send_log(
            role.guild.id,
            make_log_embed(
                "身份組建立",
                f"身份組：{role.mention}（`{role.name}`，ID：`{role.id}`）",
            ),
        )

    @client.event
    async def on_guild_role_delete(role: discord.Role) -> None:
        if role.guild is None:
            return
        await send_log(
            role.guild.id,
            make_log_embed(
                "身份組刪除",
                f"身份組：`{role.name}`（ID：`{role.id}`）",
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
                save_webhooks(updated_config)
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

    log_group = app_commands.Group(
        name="log",
        description="設定伺服器 Webhook 日誌",
        default_permissions=discord.Permissions(manage_guild=True),
    )

    @log_group.command(name="set", description="設定此伺服器的日誌 Webhook")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def log_set(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "此指令只能在伺服器中使用。",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(WebhookSetupModal())

    @log_group.command(name="test", description="傳送測試日誌")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def log_test(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "此指令只能在伺服器中使用。",
                ephemeral=True,
            )
            return
        if str(interaction.guild.id) not in webhook_config:
            await interaction.response.send_message(
                "尚未設定日誌 Webhook，請先使用 `/log set`。",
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

    @log_group.command(name="remove", description="移除此伺服器的日誌 Webhook")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def log_remove(interaction: discord.Interaction) -> None:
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
            save_webhooks(updated_config)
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

    client.tree.add_command(log_group)

    if "management" in features:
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
                f"執行者：{_user_label(interaction.user)}\n"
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
                _user_label(member),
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
                _user_label(member),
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
                f"{_user_label(member)}，{minutes} 分鐘",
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
                f"{channel.name}，{len(deleted)} 則訊息",
                None,
            )
            await interaction.followup.send(
                f"已清除 {channel.mention} 中的 {len(deleted)} 則訊息。",
                ephemeral=True,
            )

        client.tree.add_command(mod_group)

    if "rpg" in features:
        register_rpg_features(
            client,
            rpg_database_path(),
            logger,
            admin_command_name="rpg-admin",
        )

    if "community" in features:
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
                save_channel_config(updated_channels)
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
                save_channel_config(updated_channels)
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

        # 記錄指令執行失敗至 command_logs（不因記錄失敗而中斷）
        try:
            data = interaction.data if isinstance(interaction.data, dict) else {}
            command_name = data.get("name", "unknown")
            options = data.get("options", []) if isinstance(data, dict) else []
            command_path = [str(command_name)]
            while isinstance(options, list):
                subcommand = next(
                    (
                        option
                        for option in options
                        if isinstance(option, dict)
                        and option.get("type") in {1, 2}
                    ),
                    None,
                )
                if subcommand is None:
                    break
                command_path.append(str(subcommand.get("name", "unknown")))
                options = subcommand.get("options", [])
            full_command = " ".join(command_path)
            params = {}
            raw_options = data.get("options", []) if isinstance(data, dict) else []
            if isinstance(raw_options, list):
                for option in raw_options:
                    if isinstance(option, dict) and "name" in option:
                        params[str(option["name"])] = option.get("value")
            await command_logs_manager.log_command(
                user=interaction.user,
                command_name=full_command,
                params=params,
                output="",
                result="failed",
                error=str(error),
                guild=interaction.guild,
                channel=interaction.channel,
                duration_ms=None,
            )
        except Exception:
            logger.exception("Could not record failed command log")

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
            save_presence_config(updated_settings)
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
                "`/log` 設定、測試或移除日誌 Webhook（需管理伺服器）",
            )
        }
        if "management" in features:
            categories["moderation"] = (
                "管理與防護",
                "`/mod kick` 踢出成員\n"
                "`/mod ban` 封鎖成員\n"
                "`/mod timeout` 暫時限制成員\n"
                "`/mod purge` 清除訊息\n"
                "`/admin` 設定反核爆偵測（需管理伺服器）",
            )
        if "rpg" in features:
            categories["rpg"] = (
                "RPG 遊戲",
                "`/rpg` 開啟公開冒險者面板（建立角色、探索、地城、PvP、裝備、轉職分支）。\n"
                "• 轉職不會更換基本職業，而是在原職業擴增分支。\n"
                "• PvP 挑戰前可查看對手資料，再選「對戰」或「取消」。\n"
                "• 戰鬥加入回合、暴擊與缺卡敘事。",
            )
            categories["rpg_admin"] = (
                "RPG 管理",
                "`/rpg-admin` 調整 RPG 規則與玩家數值（需管理伺服器）。\n"
                "• 伺服器設定可調整經驗/金幣倍率、怪物等級調整、\n"
                "  怪物出生冷卻時間。",
            )
        if "community" in features:
            categories["community"] = (
                "社群功能",
                "`/welcome set` 設定通知頻道；`/welcome remove` 停用\n"
                "`/giveaway create` 建立抽獎；完成後由抽獎訊息按鈕重抽。\n"
                "• 參加後按鈕會變成紅色「已參加」；重抽會排除歷史得主。\n"
                "`/rolebutton create` 建立身分組按鈕；`/rolebutton remove` 移除\n"
                "`/ticket setup` 設定工單；`/ticket panel` 發布開單面板\n"
                "• 開單、關閉、刪除工單都會傳送日誌到 Webhook。\n"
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
                    title=f"{BOT_NAME.upper()}｜{title}",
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
            title=f"{BOT_NAME.upper()}｜{first_title}",
            description=first_description,
            color=discord.Color.blurple(),
        )
        await interaction.response.send_message(
            embed=embed,
            view=HelpMenu(),
            ephemeral=True,
        )

    if "community" in features:
        register_giveaway_features(
            client=client,
            logger=logger,
            send_log=send_log,
            make_log_embed=make_log_embed,
        )
        register_community_features(
            client=client,
            database_path=community_database_path(),
            logger=logger,
            send_log=send_log,
            make_log_embed=make_log_embed,
        )
    if "management" in features:
        register_antinuke(
            client=client,
            database_path=bot_data_path() / "antinuke.sqlite3",
            logger=logger,
            send_log=send_log,
            make_log_embed=make_log_embed,
            admin_command_name="admin",
        )

    # 指令由 bot.py 集中註冊（下方各區段），避免與 giveaway_system / reaction_roles /
    # welcome_leave 重複註冊而導致 CommandAlreadyRegistered；模組實例仍會
    # 在建構式中初始化各自的資料表（資料層整合）。

    # 註冊 /language 指令
    @client.tree.command(name="language", description="設定機器人語言")
    @app_commands.describe(
        language="選擇語言：zh-TW 或 en-US"
    )
    async def language_command(
        interaction: discord.Interaction,
        language: str | None = None,
    ) -> None:
        guild_id = interaction.guild_id
        user_id = interaction.user.id

        if language is not None:
            if language not in ("zh-TW", "en-US"):
                await interaction.response.send_message(
                    "請選擇有效的語言：zh-TW 或 en-US。",
                    ephemeral=True,
                )
                return
            try:
                i18n_manager.set_guild_language(guild_id, language)
            except (ValueError, TypeError):
                await interaction.response.send_message(
                    "無效的語言設定。",
                    ephemeral=True,
                )
                return
            await interaction.response.send_message(
                f"伺服器預設語言已設定為：{i18n_manager.get_language_name(language)}。",
                ephemeral=True,
            )
            return

        # 顯示語言選擇介面
        current_lang = i18n_manager.get_guild_language(guild_id) if guild_id else "en-US"
        embed = discord.Embed(
            title="🌐 Language Settings / 語言設定",
            description=f"目前語言：{i18n_manager.get_language_name(current_lang)}",
            color=discord.Color.from_rgb(138, 43, 226),
        )

        class LanguageSelectView(discord.ui.View):
            def __init__(self):
                super().__init__(timeout=120)

            @discord.ui.button(
                label="🇹🇼 繁體中文",
                style=discord.ButtonStyle.primary,
                custom_id="language:zh-TW",
            )
            async def zh_button(self, interaction, button):
                if guild_id is None:
                    await interaction.response.send_message("此指令只能在伺服器中使用。", ephemeral=True)
                    return
                i18n_manager.set_guild_language(guild_id, "zh-TW")
                await interaction.response.send_message(
                    "語言已切換為：繁體中文",
                    ephemeral=True,
                )

            @discord.ui.button(
                label="🇺🇸 English",
                style=discord.ButtonStyle.secondary,
                custom_id="language:en-US",
            )
            async def en_button(self, interaction, button):
                if guild_id is None:
                    await interaction.response.send_message("此指令只能在伺服器中使用。", ephemeral=True)
                    return
                i18n_manager.set_guild_language(guild_id, "en-US")
                await interaction.response.send_message(
                    "Language changed to: English",
                    ephemeral=True,
                )

        await interaction.response.send_message(embed=embed, view=LanguageSelectView(), ephemeral=True)

    # 註冊 Say 指令（使用 Webhook）
    @client.tree.command(name="say", description="讓機器人以網路鉤子方式發送訊息")
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.checks.has_permissions(manage_messages=True)
    @app_commands.describe(
        message="要發送的內容",
        channel="發送頻道（預設為當前頻道）",
        display_name="顯示名稱",
        avatar_url="頭像網址",
    )
    async def say_command(
        interaction: discord.Interaction,
        message: str,
        channel: discord.TextChannel | None = None,
        display_name: str | None = None,
        avatar_url: str | None = None,
    ) -> None:
        if len(message) > MAX_MESSAGE_LENGTH:
            await interaction.response.send_message(
                "訊息長度不可超過 2000 個字元。",
                ephemeral=True,
            )
            return

        guild_id = interaction.guild_id
        user_id = interaction.user.id

        await handle_say_webhook(
            interaction=interaction,
            message=message,
            channel=channel,
            display_name=display_name,
            avatar_url=avatar_url,
            t=i18n_manager,
            guild_id=guild_id,
            user_id=user_id,
            database_path=say_database_path(),
        )

    # 更新指令錯誤處理
    # （原有的 on_app_command_error 已在 create_bot 內定義，保持不變）

    return client


def register_giveaway_features(
    *,
    client: commands.Bot,
    logger: logging.Logger,
    send_log,
    make_log_embed,
) -> None:
    database_path = giveaway_database_path()
    registered_giveaway_views: dict[str, discord.ui.View] = {}
    registered_giveaway_result_views: dict[str, discord.ui.View] = {}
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
                        # 檢查是否已經參加
                        already = connection.execute(
                            """
                            SELECT 1 FROM giveaway_entries
                            WHERE giveaway_id = ? AND user_id = ?
                            """,
                            (giveaway_id, interaction.user.id),
                        ).fetchone()
                        if already is not None:
                            # 已參加 → 取消參加
                            connection.execute(
                                """
                                DELETE FROM giveaway_entries
                                WHERE giveaway_id = ? AND user_id = ?
                                """,
                                (giveaway_id, interaction.user.id),
                            )
                            connection.execute(
                                """
                                UPDATE giveaways
                                SET participant_count = MAX(0, participant_count - 1)
                                WHERE giveaway_id = ?
                                """,
                                (giveaway_id,),
                            )
                            outcome = "left"
                        else:
                            # 未參加 → 加入
                            try:
                                connection.execute(
                                    """
                                    INSERT INTO giveaway_entries (giveaway_id, user_id)
                                    VALUES (?, ?)
                                    """,
                                    (giveaway_id, interaction.user.id),
                                )
                                connection.execute(
                                    """
                                    UPDATE giveaways
                                    SET participant_count = participant_count + 1
                                    WHERE giveaway_id = ?
                                    """,
                                    (giveaway_id,),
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
            "already_joined": "你已經參加過這個抽獎。",
            "joined": "你已成功報名，抽獎截止後將自動開獎。",
            "left": "你已取消參加這個抽獎。",
        }
        if outcome in ("joined", "left"):
            await interaction.followup.send(
                embed=discord.Embed(
                    title=("✓ 已參加抽獎" if outcome == "joined" else "✕ 已取消參加"),
                    description=messages[outcome],
                    color=discord.Color.green() if outcome == "joined" else discord.Color.orange(),
                ),
                ephemeral=True,
            )
            # 更新抽獎訊息的參與人數與倒數
            try:
                with closing(
                    sqlite3.connect(database_path, timeout=10)
                ) as connection:
                    row = connection.execute(
                        """
                        SELECT channel_id, message_id, ends_at, prize, winner_count
                        FROM giveaways
                        WHERE giveaway_id = ?
                        """,
                        (giveaway_id,),
                    ).fetchone()
                    participant_count = connection.execute(
                        """
                        SELECT COUNT(*) FROM giveaway_entries
                        WHERE giveaway_id = ?
                        """,
                        (giveaway_id,),
                    ).fetchone()[0]
                if row is not None:
                    channel_id, message_id, ends_at_db, prize_db, winner_count_db = row
                    channel = interaction.guild.get_channel(channel_id) if interaction.guild else None
                    if channel is None and channel_id is not None:
                        try:
                            channel = await interaction.client.fetch_channel(channel_id)
                        except discord.HTTPException:
                            channel = None
                    if channel is not None and message_id is not None:
                        try:
                            message = await channel.fetch_message(message_id)
                            from datetime import timezone, timedelta
                            TAIWAN_TZ = timezone(timedelta(hours=8))
                            ends_at_tw = datetime.fromtimestamp(ends_at_db, tz=TAIWAN_TZ)
                            weekday_names = ["一", "二", "三", "四", "五", "六", "日"]
                            weekday_str = weekday_names[ends_at_tw.weekday()]
                            ends_at_formatted = ends_at_tw.strftime("%Y年%m月%d日（週%s）%H:%M") % weekday_str
                            now_ts = time.time()
                            remaining = max(0, int(ends_at_db - now_ts))
                            remaining_hours = remaining // 3600
                            remaining_minutes = (remaining % 3600) // 60
                            countdown_text = f"⏳ 剩餘 {remaining_hours} 小時 {remaining_minutes} 分鐘"
                            new_embed = discord.Embed(
                                title="🎉 抽獎",
                                color=discord.Color.gold(),
                            )
                            new_embed.add_field(
                                name="📝 活動說明",
                                value=f"按下下方按鈕參加抽獎。抽獎會在截止後自動進行。",
                                inline=False,
                            )
                            new_embed.add_field(
                                name="📋 相關資訊",
                                value=(
                                    f"👤 發起者：{interaction.user.mention}\n"
                                    f"🎁 獎項：**{discord.utils.escape_markdown(prize_db)}**\n"
                                    f"🏆 獲獎者數量：**{winner_count_db}**\n"
                                    f"👥 參與人數：**{participant_count}**\n"
                                    f"🕒 開獎時間：{ends_at_formatted}\n"
                                    f"{countdown_text}"
                                ),
                                inline=False,
                            )
                            new_embed.set_footer(text=f"抽獎 ID：{giveaway_id}")
                            new_view = GiveawayView(giveaway_id, participant_count)
                            await message.edit(
                                embed=new_embed,
                                view=new_view,
                                allowed_mentions=discord.AllowedMentions.none(),
                            )
                            client.add_view(new_view, message_id=message_id)
                        except (discord.NotFound, discord.HTTPException):
                            pass
            except sqlite3.Error:
                logger.exception("Could not refresh giveaway embed after join")
        else:
            await interaction.followup.send(
                embed=discord.Embed(
                    title=messages[outcome],
                    color=discord.Color.orange(),
                ),
                ephemeral=True,
            )

    def get_giveaway_participant_page(
        giveaway_id: str,
        guild_id: int,
        page: int,
        page_size: int,
    ) -> tuple[list[int], int]:
        with closing(sqlite3.connect(database_path, timeout=10)) as connection:
            exists = connection.execute(
                "SELECT 1 FROM giveaways WHERE giveaway_id = ? AND guild_id = ?",
                (giveaway_id, guild_id),
            ).fetchone()
            if exists is None:
                return [], -1
            total = connection.execute(
                """
                SELECT COUNT(*) FROM giveaway_entries
                WHERE giveaway_id = ?
                """,
                (giveaway_id,),
            ).fetchone()[0]
            user_ids = [
                row[0]
                for row in connection.execute(
                    """
                    SELECT user_id FROM giveaway_entries
                    WHERE giveaway_id = ?
                    ORDER BY rowid
                    LIMIT ? OFFSET ?
                    """,
                    (giveaway_id, page_size, page * page_size),
                ).fetchall()
            ]
        return user_ids, total

    class GiveawayParticipantsView(discord.ui.View):
        page_size = 20

        def __init__(
            self,
            giveaway_id: str,
            guild_id: int,
            total: int,
            page: int = 0,
        ) -> None:
            super().__init__(timeout=180)
            self.giveaway_id = giveaway_id
            self.guild_id = guild_id
            self.total = total
            self.page = page
            self.previous_page.disabled = page == 0
            self.next_page.disabled = (page + 1) * self.page_size >= total

        def make_embed(self, user_ids: list[int]) -> discord.Embed:
            page_count = max(1, (self.total + self.page_size - 1) // self.page_size)
            guild = client.get_guild(self.guild_id)
            entries = (
                "\n".join(
                    f"{self.page * self.page_size + index + 1}. "
                    f"{discord.utils.escape_markdown(member.display_name)} "
                    f"(<@{user_id}>)"
                    if guild is not None
                    and (member := guild.get_member(user_id)) is not None
                    else (
                        f"{self.page * self.page_size + index + 1}. "
                        f"<@{user_id}> (`{user_id}`)"
                    )
                    for index, user_id in enumerate(user_ids)
                )
                if user_ids
                else "目前沒有參加者。"
            )
            embed = discord.Embed(
                title=f"抽獎參加者（{self.total}）",
                description=entries,
                color=discord.Color.blurple(),
            )
            embed.set_footer(text=f"第 {self.page + 1}/{page_count} 頁")
            return embed

        async def change_page(
            self,
            interaction: discord.Interaction,
            page: int,
        ) -> None:
            self.page = page
            self.previous_page.disabled = page == 0
            self.next_page.disabled = (
                (page + 1) * self.page_size >= self.total
            )
            await interaction.response.defer()
            try:
                user_ids, total = get_giveaway_participant_page(
                    self.giveaway_id,
                    self.guild_id,
                    self.page,
                    self.page_size,
                )
                if total < 0:
                    await interaction.edit_original_response(
                        content="找不到這個抽獎的參加名單。",
                        embed=None,
                        view=None,
                    )
                    return
                self.total = total
                await interaction.edit_original_response(
                    content=None,
                    embed=self.make_embed(user_ids),
                    view=self,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except sqlite3.Error:
                logger.exception("Could not read giveaway participants")
                await interaction.followup.send(
                    "讀取參加名單失敗，請稍後再試。",
                    ephemeral=True,
                )

        @discord.ui.button(label="上一頁", style=discord.ButtonStyle.secondary)
        async def previous_page(
            self,
            interaction: discord.Interaction,
            _button: discord.ui.Button,
        ) -> None:
            _ = _button
            await self.change_page(interaction, max(0, self.page - 1))

        @discord.ui.button(label="下一頁", style=discord.ButtonStyle.secondary)
        async def next_page(
            self,
            interaction: discord.Interaction,
            _button: discord.ui.Button,
        ) -> None:
            _ = _button
            await self.change_page(interaction, self.page + 1)

    async def handle_giveaway_participants(
        giveaway_id: str,
        interaction: discord.Interaction,
    ) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message(
                "只能在伺服器中查看抽獎名單。",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        try:
            user_ids, total = get_giveaway_participant_page(
                giveaway_id,
                interaction.guild_id,
                0,
                GiveawayParticipantsView.page_size,
            )
        except sqlite3.Error:
            logger.exception("Could not read giveaway participants")
            await interaction.followup.send(
                "讀取參加名單失敗，請稍後再試。",
                ephemeral=True,
            )
            return
        if total < 0:
            await interaction.followup.send(
                "找不到這個抽獎。",
                ephemeral=True,
            )
            return
        view = GiveawayParticipantsView(
            giveaway_id,
            interaction.guild_id,
            total,
        )
        await interaction.followup.send(
            embed=view.make_embed(user_ids),
            view=view,
            allowed_mentions=discord.AllowedMentions.none(),
            ephemeral=True,
        )

    class GiveawayJoinButton(discord.ui.Button):
        def __init__(self, giveaway_id: str, participant_count: int = 0, disabled: bool = False) -> None:
            super().__init__(
                label=f"🎉 參與人數 ({participant_count})",
                style=discord.ButtonStyle.success,
                custom_id=f"giveaway:join:{giveaway_id}",
                disabled=disabled,
            )
            self.giveaway_id = giveaway_id

        async def callback(self, interaction: discord.Interaction) -> None:
            await handle_giveaway_join(self.giveaway_id, interaction)

    class GiveawayJoinedView(discord.ui.View):
        def __init__(self) -> None:
            super().__init__(timeout=None)
            self.add_item(
                discord.ui.Button(
                    label="✓ 已參加",
                    style=discord.ButtonStyle.danger,
                    disabled=True,
                )
            )

    class GiveawayParticipantsButton(discord.ui.Button):
        def __init__(self, giveaway_id: str) -> None:
            super().__init__(
                label="ℹ️ 查看參與者",
                style=discord.ButtonStyle.secondary,
                custom_id=f"giveaway:participants:{giveaway_id}",
            )
            self.giveaway_id = giveaway_id

        async def callback(self, interaction: discord.Interaction) -> None:
            await handle_giveaway_participants(self.giveaway_id, interaction)

    class GiveawayEndButton(discord.ui.Button):
        def __init__(self, giveaway_id: str) -> None:
            super().__init__(
                label="🟥 結束抽獎",
                style=discord.ButtonStyle.danger,
                custom_id=f"giveaway:end:{giveaway_id}",
            )
            self.giveaway_id = giveaway_id

        async def callback(self, interaction: discord.Interaction) -> None:
            await handle_giveaway_end(self.giveaway_id, interaction)

    class GiveawayView(discord.ui.View):
        def __init__(self, giveaway_id: str, participant_count: int = 0, disabled: bool = False) -> None:
            super().__init__(timeout=None)
            self.add_item(GiveawayJoinButton(giveaway_id, participant_count, disabled))
            self.add_item(GiveawayParticipantsButton(giveaway_id))
            self.add_item(GiveawayEndButton(giveaway_id))

    class GiveawayRerollButton(discord.ui.Button):
        def __init__(self, giveaway_id: str) -> None:
            super().__init__(
                label="🔄 重抽",
                style=discord.ButtonStyle.primary,
                custom_id=f"giveaway:reroll:{giveaway_id}",
            )
            self.giveaway_id = giveaway_id

        async def callback(self, interaction: discord.Interaction) -> None:
            await handle_giveaway_reroll(self.giveaway_id, interaction)

    class GiveawayResultView(discord.ui.View):
        def __init__(self, giveaway_id: str) -> None:
            super().__init__(timeout=None)
            self.add_item(GiveawayRerollButton(giveaway_id))

        async def interaction_check(
            self,
            interaction: discord.Interaction,
        ) -> bool:
            if interaction.guild is None or not interaction.permissions.manage_guild:
                await interaction.response.send_message(
                    "只有具備「管理伺服器」權限的成員可以重新抽獎。",
                    ephemeral=True,
                )
                return False
            return True

        async def on_error(
            self,
            interaction: discord.Interaction,
            error: Exception,
            _item: discord.ui.Item,
        ) -> None:
            _ = _item
            logger.error(
                "Giveaway reroll button failed",
                exc_info=(type(error), error, error.__traceback__),
            )
            message = "重新抽獎失敗，請稍後再試。"
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(
                    message,
                    ephemeral=True,
                )

    async def handle_role_add(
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

        if role in member.roles:
            await interaction.response.send_message(
                f"你已經擁有身分組「{role.name}」。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            await member.add_roles(role, reason="Self-service role button")
        except discord.HTTPException as error:
            logger.error("Role add button failed (HTTP %s)", error.status)
            await interaction.followup.send(
                "領取身分組失敗，請確認機器人權限與身分組順位。",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            f"已領取身分組「{role.name}」。",
            ephemeral=True,
        )
        await send_log(
                guild.id,
                make_log_embed(
                    "身份組領取",
                    f"成員：{_user_label(member)}\n"
                    f"操作：領取「{role.name}」",
                ),
            )

    async def handle_role_remove(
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
                "此身分組目前無法由按鈕移除，請聯絡伺服器管理員。",
                ephemeral=True,
            )
            return

        if role not in member.roles:
            await interaction.response.send_message(
                f"你目前沒有身分組「{role.name}」。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            await member.remove_roles(role, reason="Self-service role button")
        except discord.HTTPException as error:
            logger.error("Role remove button failed (HTTP %s)", error.status)
            await interaction.followup.send(
                "移除身分組失敗，請確認機器人權限與身分組順位。",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            f"已刪除身分組「{role.name}」。",
            ephemeral=True,
        )
        await send_log(
            guild.id,
            make_log_embed(
                "身份組刪除",
                f"成員：{member.mention}（ID：`{member.id}`）\n"
                f"操作：刪除「{role.name}」",
            ),
        )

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

    class RoleAddButton(discord.ui.Button):
        def __init__(
            self,
            role_id: int,
            label: str = "領取",
            disabled: bool = False,
        ) -> None:
            super().__init__(
                label=label,
                style=discord.ButtonStyle.success,
                custom_id=f"role:add:{role_id}",
                disabled=disabled,
            )
            self.role_id = role_id

        async def callback(self, interaction: discord.Interaction) -> None:
            await handle_role_add(self.role_id, interaction)

    class RoleRemoveButton(discord.ui.Button):
        def __init__(
            self,
            role_id: int,
            label: str = "刪除",
            disabled: bool = False,
        ) -> None:
            super().__init__(
                label=label,
                style=discord.ButtonStyle.danger,
                custom_id=f"role:remove:{role_id}",
                disabled=disabled,
            )
            self.role_id = role_id

        async def callback(self, interaction: discord.Interaction) -> None:
            await handle_role_remove(self.role_id, interaction)

    class RoleToggleView(discord.ui.View):
        def __init__(
            self,
            role_id: int,
            label: str = "領取",
            disabled: bool = False,
        ) -> None:
            super().__init__(timeout=None)
            self.add_item(RoleAddButton(role_id, label, disabled))
            self.add_item(RoleRemoveButton(role_id, "刪除", disabled))

    with closing(sqlite3.connect(database_path, timeout=10)) as connection, connection:
        active_giveaways = connection.execute(
            """
            SELECT giveaway_id, message_id
            FROM giveaways
            WHERE status = 'active' AND message_id IS NOT NULL
            """
        ).fetchall()
        completed_giveaways = connection.execute(
            """
            SELECT giveaway_id, message_id
            FROM giveaways
            WHERE status = 'completed' AND announced_at IS NOT NULL
              AND message_id IS NOT NULL
            """
        ).fetchall()
        role_panels = connection.execute(
            "SELECT message_id, role_id, label FROM role_panels"
        ).fetchall()

        for giveaway_id, message_id in active_giveaways:
            pc_row = connection.execute(
                "SELECT participant_count FROM giveaways WHERE giveaway_id = ?",
                (giveaway_id,),
            ).fetchone()
            participant_count = pc_row[0] if pc_row else 0
            view = GiveawayView(giveaway_id, participant_count)
            client.add_view(view, message_id=message_id)
            registered_giveaway_views[giveaway_id] = view
        for giveaway_id, message_id in completed_giveaways:
            view = GiveawayResultView(giveaway_id)
            client.add_view(view, message_id=message_id)
            registered_giveaway_result_views[giveaway_id] = view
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
                    SELECT guild_id, prize, winner_count, ends_at, status
                    FROM giveaways
                    WHERE giveaway_id = ?
                    """,
                    (giveaway_id,),
                ).fetchone()
                if (
                    giveaway is None
                    or giveaway[4] != "active"
                    or giveaway[3] > time.time()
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
                    min(giveaway[2], len(entries)),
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
        # 發送抽獎通知
        try:
            with closing(
                sqlite3.connect(database_path, timeout=10)
            ) as connection:
                notif = connection.execute(
                    """
                    SELECT notification_channel_id, notify_role_id,
                           custom_notification_message, notification_sent
                    FROM giveaways WHERE giveaway_id = ?
                    """,
                    (giveaway_id,),
                ).fetchone()
            if notif and notif[3] == 0:
                notify_channel_id, notify_role_id, custom_msg, _ = notif
                notify_channel = client.get_channel(notify_channel_id) if notify_channel_id else None
                if notify_channel is None and notify_channel_id:
                    try:
                        notify_channel = await client.fetch_channel(notify_channel_id)
                    except discord.HTTPException:
                        notify_channel = None
                target_channel = notify_channel if isinstance(notify_channel, (discord.TextChannel, discord.Thread)) else None
                role_mention = f"<@&{notify_role_id}>" if notify_role_id else ""
                content_parts = []
                if custom_msg:
                    content_parts.append(custom_msg)
                if role_mention:
                    content_parts.append(role_mention)
                if not content_parts:
                    content_parts.append(f"🎉 抽獎結束！得主已誕生：<@{winners[0]}>" if winners else "🎉 抽獎結束，但沒有參加者。")
                winner_mentions = "\n".join(f"🏆 <@{uid}>" for uid in winners) if winners else "無參加者"
                notif_embed = discord.Embed(
                    title="🎉 抽獎通知",
                    description=f"🎁 獎項：{giveaway[1]}\n{winner_mentions}",
                    color=discord.Color.gold(),
                )
                notif_embed.set_footer(text=f"抽獎 ID：{giveaway_id}")
                if target_channel:
                    await target_channel.send(
                        content="\n".join(content_parts),
                        embed=notif_embed,
                        allowed_mentions=discord.AllowedMentions.all(),
                    )
                with closing(
                    sqlite3.connect(database_path, timeout=10)
                ) as connection:
                    connection.execute(
                        "UPDATE giveaways SET notification_sent = 1 WHERE giveaway_id = ?",
                        (giveaway_id,),
                    )
        except Exception:
            logger.exception("Could not send giveaway notification")
        return True

    async def announce_giveaway(giveaway_id: str) -> None:
        with closing(sqlite3.connect(database_path, timeout=10)) as connection, connection:
            giveaway = connection.execute(
                """
                SELECT guild_id, channel_id, message_id, prize, winners_json,
                       notification_channel_id, notify_role_id,
                       custom_notification_message, notification_sent
                FROM giveaways
                WHERE giveaway_id = ? AND status = 'completed' AND announced_at IS NULL
                """,
                (giveaway_id,),
            ).fetchone()
        if giveaway is None:
            return

        guild_id, channel_id, message_id, prize, winners_json = giveaway[0:5]
        notify_channel_id = giveaway[5]
        notify_role_id = giveaway[6]
        custom_msg = giveaway[7]
        notification_sent = giveaway[8]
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
        embed = discord.Embed(
            title="🎉 抽獎結果",
            description=giveaway_result_description(prize, winner_ids),
            color=discord.Color.gold(),
        )
        embed.set_footer(text=f"抽獎 ID：{giveaway_id}")
        result_view = GiveawayResultView(giveaway_id)
        original_updated = False
        if message_id is not None:
            try:
                message = await channel.fetch_message(message_id)
                await message.edit(
                    content="抽獎已結束，得主如下：",
                    embed=embed,
                    view=result_view,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                original_updated = True
            except discord.NotFound:
                logger.warning("Giveaway message %s no longer exists", message_id)
            except discord.HTTPException as error:
                logger.error(
                    "Could not update giveaway message (HTTP %s)",
                    error.status,
                )

        registered_view = registered_giveaway_views.pop(giveaway_id, None)
        if registered_view is not None and message_id is not None:
            client.remove_view(registered_view, message_id=message_id)

        if original_updated and message_id is not None:
            registered_result_view = registered_giveaway_result_views.pop(
                giveaway_id,
                None,
            )
            if registered_result_view is not None:
                client.remove_view(
                    registered_result_view,
                    message_id=message_id,
                )
            client.add_view(result_view, message_id=message_id)
            registered_giveaway_result_views[giveaway_id] = result_view
        else:
            try:
                result_message = await channel.send(
                    content="抽獎已結束，得主如下：",
                    embed=embed,
                    view=result_view,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except discord.HTTPException as error:
                logger.error(
                    "Could not publish giveaway result (HTTP %s)",
                    error.status,
                )
                return
            message_id = result_message.id
            client.add_view(result_view, message_id=message_id)
            registered_giveaway_result_views[giveaway_id] = result_view
            with closing(
                sqlite3.connect(database_path, timeout=10)
            ) as connection, connection:
                connection.execute(
                    "UPDATE giveaways SET message_id = ? WHERE giveaway_id = ?",
                    (message_id, giveaway_id),
                )

        if original_updated and winner_ids:
            winner_names = []
            for user_id in winner_ids:
                user = client.get_user(user_id)
                winner_names.append(_user_label(user) if user else f"使用者 {user_id}")
            result_text = (
                f"🎉「{discord.utils.escape_markdown(prize)}」抽獎結果："
                f"恭喜 {'、'.join(winner_names)}！"
            )
            try:
                await channel.send(
                    result_text,
                    allowed_mentions=discord.AllowedMentions(
                        users=True,
                        roles=False,
                        everyone=False,
                    ),
                )
            except discord.HTTPException as error:
                logger.error(
                    "Could not announce giveaway winners (HTTP %s)",
                    error.status,
                )
                return

        with closing(
            sqlite3.connect(database_path, timeout=10)
        ) as connection, connection:
            connection.execute(
                "UPDATE giveaways SET announced_at = ? WHERE giveaway_id = ?",
                (time.time(), giveaway_id),
            )
        logger.info("Announced giveaway result id=%s guild=%s", giveaway_id, guild_id)

        # 發送抽獎通知（避免重複發送）
        if notification_sent == 0:
            try:
                notify_channel = None
                if notify_channel_id:
                    notify_channel = client.get_channel(notify_channel_id)
                    if notify_channel is None:
                        try:
                            notify_channel = await client.fetch_channel(notify_channel_id)
                        except discord.HTTPException:
                            notify_channel = None
                target_channel = notify_channel if isinstance(notify_channel, (discord.TextChannel, discord.Thread)) else channel
                role_mention = f"<@&{notify_role_id}>" if notify_role_id else ""
                content_parts = []
                if custom_msg:
                    content_parts.append(custom_msg)
                if role_mention:
                    content_parts.append(role_mention)
                if not content_parts:
                    winner_mention = "、".join(f"<@{uid}>" for uid in winner_ids) if winner_ids else "無參加者"
                    content_parts.append(f"🎉 抽獎結束！恭喜 {winner_mention} 得獎！")
                winner_mentions = "\n".join(f"🏆 <@{uid}>" for uid in winner_ids) if winner_ids else "無參加者"
                notif_embed = discord.Embed(
                    title="🎉 抽獎通知",
                    description=f"🎁 獎項：{prize}\n{winner_mentions}",
                    color=discord.Color.gold(),
                )
                notif_embed.set_footer(text=f"抽獎 ID：{giveaway_id}")
                await target_channel.send(
                    content="\n".join(content_parts),
                    embed=notif_embed,
                    allowed_mentions=discord.AllowedMentions.all(),
                )
            except Exception:
                logger.exception("Could not send giveaway announcement notification")
            finally:
                with closing(
                    sqlite3.connect(database_path, timeout=10)
                ) as connection, connection:
                    connection.execute(
                        "UPDATE giveaways SET notification_sent = 1 WHERE giveaway_id = ?",
                        (giveaway_id,),
                    )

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
        notification_channel="抽獎結束後發送通知的頻道（預設為建立抽獎的頻道）",
        notify_role="抽獎結束時提及的身分組（選擇性）",
        reaction_enabled="啟用表情符號參加抽獎（開啟後成員可透過表情符號參加/取消）",
    )
    async def giveaway_create(
        interaction: discord.Interaction,
        prize: str,
        duration_minutes: app_commands.Range[int, 1, 10080],
        winners: app_commands.Range[int, 1, 20],
        notification_channel: discord.TextChannel | None = None,
        notify_role: discord.Role | None = None,
        reaction_enabled: bool = False,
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
                notification_channel_id = (
                    notification_channel.id if notification_channel else None
                )
                notify_role_id = notify_role.id if notify_role else None
                connection.execute(
                    """
                    INSERT INTO giveaways (
                        giveaway_id, guild_id, channel_id, prize,
                        winner_count, ends_at, description,
                        notification_channel_id, notify_role_id,
                        reaction_enabled, started_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        giveaway_id,
                        interaction.guild_id,
                        interaction.channel.id,
                        prize,
                        winners,
                        ends_at,
                        "",
                        notification_channel_id,
                        notify_role_id,
                        1 if reaction_enabled else 0,
                        time.time(),
                    ),
                )
        except sqlite3.Error:
            logger.exception("Could not create giveaway")
            await interaction.followup.send(
                "建立抽獎失敗，請稍後再試。",
                ephemeral=True,
            )
            return

        # 計算台灣時區的開獎時間
        from datetime import datetime, timezone, timedelta
        TAIWAN_TZ = timezone(timedelta(hours=8))
        ends_at_tw = datetime.fromtimestamp(ends_at, tz=TAIWAN_TZ)
        weekday_names = ["一", "二", "三", "四", "五", "六", "日"]
        weekday_str = weekday_names[ends_at_tw.weekday()]
        ends_at_formatted = ends_at_tw.strftime("%Y年%m月%d日（週%s）%H:%M") % weekday_str

        # 剩餘時間格式化
        now_ts = time.time()
        remaining = max(0, int(ends_at - now_ts))
        remaining_hours = remaining // 3600
        remaining_minutes = (remaining % 3600) // 60
        countdown_text = f"⏳ 剩餘 {remaining_hours} 小時 {remaining_minutes} 分鐘"

        embed = discord.Embed(
            title="🎉 抽獎",
            color=discord.Color.gold(),
        )
        # 📝 活動說明區塊
        embed.add_field(
            name="📝 活動說明",
            value=f"按下下方按鈕參加抽獎。抽獎會在截止後自動進行。",
            inline=False,
        )
        # 📋 相關資訊區塊
        embed.add_field(
            name="📋 相關資訊",
            value=(
                f"👤 發起者：{interaction.user.mention}\n"
                f"🎁 獎項：**{discord.utils.escape_markdown(prize)}**\n"
                f"🏆 獲獎者數量：**{winners}**\n"
                f"👥 參與人數：**0**\n"
                f"🕒 開獎時間：{ends_at_formatted}\n"
                f"{countdown_text}"
            ),
            inline=False,
        )
        embed.set_footer(text=f"抽獎 ID：{giveaway_id}")
        view = GiveawayView(giveaway_id, 0)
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

    async def handle_giveaway_end(
        giveaway_id: str,
        interaction: discord.Interaction,
    ) -> None:
        if (
            interaction.guild_id is None
            or not interaction.permissions.manage_guild
        ):
            await interaction.response.send_message(
                "只有具備「管理伺服器」權限的成員可以結束抽獎。",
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
                    SELECT guild_id, channel_id, winner_count, status
                    FROM giveaways
                    WHERE giveaway_id = ? AND guild_id = ?
                    """,
                    (giveaway_id, interaction.guild_id),
                ).fetchone()
                if giveaway is None:
                    connection.rollback()
                    await interaction.followup.send(
                        "找不到這個抽獎。",
                        ephemeral=True,
                    )
                    return
                if giveaway[3] != "active":
                    connection.rollback()
                    await interaction.followup.send(
                        "這個抽獎已經結束。",
                        ephemeral=True,
                    )
                    return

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
                    min(giveaway[2], len(entries)),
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
            logger.exception("Could not end giveaway %s", giveaway_id)
            await interaction.followup.send(
                "結束抽獎失敗，請稍後再試。",
                ephemeral=True,
            )
            return

        logger.info(
            "Giveaway ended early id=%s guild=%s entrants=%s winners=%s",
            giveaway_id,
            interaction.guild_id,
            len(entries),
            len(winners),
        )
        await send_log(
            interaction.guild_id,
            make_log_embed(
                "抽賽提前結束",
                f"抽獎 ID：`{giveaway_id}`\n操作者：{interaction.user.mention}\n"
                f"參加人數：{len(entries)}\n中獎人數：{len(winners)}",
            ),
        )
        await interaction.followup.send(
            embed=discord.Embed(
                title="🏁 抽獎已提前結束",
                description=(
                    f"參加人數：{len(entries)}\n"
                    f"得主：\n"
                    + (
                        "\n".join(f"• <@{user_id}>" for user_id in winners)
                        if winners
                        else "沒有參加者"
                    )
                ),
                color=discord.Color.red(),
            ),
            ephemeral=True,
        )

    async def handle_giveaway_reroll(
        giveaway_id: str,
        interaction: discord.Interaction,
    ) -> None:
        if (
            interaction.guild_id is None
            or not interaction.permissions.manage_guild
        ):
            await interaction.response.send_message(
                "只有具備「管理伺服器」權限的成員可以重新抽獎。",
                ephemeral=True,
            )
            return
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
                    SELECT channel_id, prize, winner_count, message_id,
                           winners_json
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
                if (
                    interaction.message is not None
                    and giveaway[3] != interaction.message.id
                ):
                    connection.rollback()
                    await interaction.followup.send(
                        "這個重抽按鈕已過期，請使用最新的抽獎結果訊息。",
                        ephemeral=True,
                    )
                    return

                entries = [
                    row[0]
                    for row in connection.execute(
                        """
                        SELECT user_id FROM giveaway_entries
                        WHERE giveaway_id = ?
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
                try:
                    current_winners = [
                        int(user_id)
                        for user_id in json.loads(giveaway[3] or "[]")
                    ]
                except (json.JSONDecodeError, TypeError, ValueError):
                    logger.exception(
                        "Invalid stored giveaway winners id=%s",
                        giveaway_id,
                    )
                    current_winners = []
                winners = compute_reroll_winners(
                    entries,
                    current_winners,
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

        logger.info(
            "Giveaway rerolled id=%s guild=%s winners=%s",
            giveaway_id,
            interaction.guild_id,
            winners,
        )
        await send_log(
            interaction.guild_id,
            make_log_embed(
                "抽獎重抽",
                f"抽獎 ID：`{giveaway_id}`\n新得主：\n"
                + "\n".join(f"• <@{user_id}>" for user_id in winners),
            ),
        )

        channel = client.get_channel(giveaway[0])
        if channel is None:
            try:
                channel = await client.fetch_channel(giveaway[0])
            except discord.HTTPException as error:
                logger.error("Could not fetch reroll channel (HTTP %s)", error.status)
                await interaction.followup.send(
                    "得主已更新，但無法取得原頻道；請確認 Bot 權限。",
                    ephemeral=True,
                )
                return
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            await interaction.followup.send(
                "得主已更新，但原頻道目前無法使用。",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title="🎉 抽獎結果（已重新抽出）",
            description=giveaway_result_description(giveaway[1], winners),
            color=discord.Color.gold(),
        )
        embed.set_footer(text=f"抽獎 ID：{giveaway_id}")
        result_view = GiveawayResultView(giveaway_id)
        original_updated = False
        if giveaway[3] is not None:
            try:
                message = await channel.fetch_message(giveaway[3])
                await message.edit(
                    content="抽獎得主已重新抽出：",
                    embed=embed,
                    view=result_view,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                original_updated = True
            except discord.NotFound:
                logger.warning(
                    "Giveaway result message %s no longer exists",
                    giveaway[3],
                )
            except discord.HTTPException as error:
                logger.error(
                    "Could not update giveaway result (HTTP %s)",
                    error.status,
                )

        if original_updated and giveaway[3] is not None:
            old_view = registered_giveaway_result_views.pop(giveaway_id, None)
            if old_view is not None:
                client.remove_view(old_view, message_id=giveaway[3])
            client.add_view(result_view, message_id=giveaway[3])
            registered_giveaway_result_views[giveaway_id] = result_view
        else:
            try:
                result_message = await channel.send(
                    content="抽獎得主已重新抽出：",
                    embed=embed,
                    view=result_view,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except discord.HTTPException as error:
                logger.error(
                    "Could not publish reroll result (HTTP %s)",
                    error.status,
                )
                await interaction.followup.send(
                    "得主已更新，但結果訊息發布失敗；請確認 Bot 權限。",
                    ephemeral=True,
                )
                return
            old_view = registered_giveaway_result_views.pop(giveaway_id, None)
            if old_view is not None and giveaway[3] is not None:
                client.remove_view(old_view, message_id=giveaway[3])
            client.add_view(result_view, message_id=result_message.id)
            registered_giveaway_result_views[giveaway_id] = result_view
            with closing(
                sqlite3.connect(database_path, timeout=10)
            ) as connection, connection:
                connection.execute(
                    "UPDATE giveaways SET message_id = ? WHERE giveaway_id = ?",
                    (result_message.id, giveaway_id),
                )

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
                "得主已更新並顯示於抽獎結果訊息，但通知公告失敗。",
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

    @giveaway_group.command(name="list", description="列出本伺服器已完成並公布的抽獎")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def giveaway_list(interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message(
                "此指令只能在伺服器中使用。",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        with closing(sqlite3.connect(database_path, timeout=10)) as connection:
            rows = connection.execute(
                """
                SELECT giveaway_id, prize, winner_count, winners_json, ended_at
                FROM giveaways
                WHERE guild_id = ? AND status = 'completed' AND announced_at IS NOT NULL
                ORDER BY ended_at DESC
                LIMIT 25
                """,
                (interaction.guild_id,),
            ).fetchall()
        if not rows:
            await interaction.followup.send(
                "本伺服器目前沒有已完成且已公布的抽獎。",
                ephemeral=True,
            )
            return
        lines = []
        for giveaway_id, prize, winner_count, winners_json, ended_at in rows:
            try:
                winners = json.loads(winners_json or "[]")
                actual_winners = len(winners)
            except (json.JSONDecodeError, TypeError):
                actual_winners = 0
            lines.append(
                f"• `{giveaway_id}` — {discord.utils.escape_markdown(prize)} "
                f"（得主 {actual_winners} 人，結束 <t:{int(ended_at)}:R>）"
            )
        embed = discord.Embed(
            title=f"{interaction.guild.name}｜已完成抽獎",
            description="\n".join(lines),
            color=discord.Color.blue(),
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @giveaway_group.command(name="reroll", description="重新抽出已完成且已公布抽獎的得主")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.describe(giveaway_id="要重新抽獎的抽獎 ID（見 /giveaway list）")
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
        await handle_giveaway_reroll(giveaway_id, interaction)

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
                "機器人需要「管理身分組」權限，且其最高身分組必須高於要指派的身分組。",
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
                "機器人需要該頻道的「查看頻道」和「傳送訊息」權限。",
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


async def run_bot(token: str) -> None:
    logger = get_logger()
    client: commands.Bot | None = None
    try:
        client = create_bot()
        logger.info("Starting bot")
        await client.start(token)
    except RuntimeError as error:
        logger.exception("Could not configure the bot: %s", error)
    except discord.PrivilegedIntentsRequired:
        logger.exception("Server Members Intent is not enabled")
    except discord.LoginFailure:
        logger.exception("Invalid bot token")
    except Exception:
        logger.exception("Unexpected bot failure")
    finally:
        if client is not None and not client.is_closed():
            await client.close()


def main() -> None:
    token = get_token()
    if token is None:
        get_logger().error("Set DISCORD_TOKEN in the project .env file")
        print("錯誤：請在專案資料夾的 .env 設定 DISCORD_TOKEN。")
        raise SystemExit(1)

    asyncio.run(run_bot(token))


if __name__ == "__main__":
    main()
