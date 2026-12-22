"""訊息編輯與刪除稽核紀錄模組

記錄伺服器中的訊息編輯與刪除事件，發送至指定的日誌 Webhook。
符合 Discord 限制：編輯者資訊通常無法取得，顯示為「未知」時不得錯誤標記。
"""

import logging
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import discord

from ui_helpers import (
    COLOR_ERROR,
    COLOR_WARNING,
    make_message_delete_embed,
    make_message_edit_embed,
)

logger = logging.getLogger("discord_bot.message_logs")

MAX_CONTENT_LENGTH = 1000  # 避免過長內容導致 Embed 過大


def initialize_message_logs_database(database_path: Path) -> None:
    """確保訊息日誌資料表存在（可選持久化）。"""
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3_connect(database_path)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS message_edits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                author_id INTEGER NOT NULL,
                editor_id INTEGER,
                original_content TEXT,
                modified_content TEXT,
                edited_at REAL NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS message_deletions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                author_id INTEGER NOT NULL,
                deleter_id INTEGER,
                original_content TEXT,
                deleted_at REAL NOT NULL
            )
            """
        )


def sqlite3_connect(database_path: Path):
    import sqlite3
    return sqlite3.connect(database_path, timeout=10)


class MessageLogsManager:
    """訊息編輯與刪除稽核管理器。"""

    def __init__(self, database_path: Path, send_log_callback=None, t=None):
        self.database_path = database_path
        self.send_log_callback = send_log_callback
        self.t = t
        initialize_message_logs_database(database_path)

    async def log_message_edit(
        self,
        guild: discord.Guild,
        before: discord.Message,
        after: discord.Message,
        editor: discord.User | discord.Member | None = None,
    ) -> None:
        """記錄訊息編輯事件。

        Discord 的 on_message_edit 不會提供編輯者資訊，editor 通常為 None。
        無法確認時不得錯誤標記編輯者。
        """
        if before.guild is None or before.author.bot:
            return
        if before.content == after.content and before.edited_at == after.edited_at:
            return

        guild_id = guild.id
        channel_id = before.channel.id if hasattr(before.channel, "id") else 0
        message_id = before.id
        author_id = before.author.id
        editor_id = editor.id if editor else None

        original_content = before.content[:MAX_CONTENT_LENGTH] if before.content else ""
        modified_content = after.content[:MAX_CONTENT_LENGTH] if after.content else ""

        # 持久化儲存
        try:
            with closing(sqlite3_connect(self.database_path)) as connection, connection:
                connection.execute(
                    """
                    INSERT INTO message_edits (
                        guild_id, channel_id, message_id, author_id,
                        editor_id, original_content, modified_content, edited_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        guild_id,
                        channel_id,
                        message_id,
                        author_id,
                        editor_id,
                        original_content,
                        modified_content,
                        datetime.now(timezone.utc).timestamp(),
                    ),
                )
        except Exception:
            logger.exception("無法儲存訊息編輯紀錄")

        # 發送日誌 Embed
        await self._send_edit_log(
            guild_id=guild_id,
            channel=before.channel,
            message_id=message_id,
            author=before.author,
            editor=editor,
            original=original_content,
            modified=modified_content,
        )

    async def log_message_delete(
        self,
        guild: discord.Guild,
        message: discord.Message,
        deleter: discord.User | discord.Member | None = None,
    ) -> None:
        """記錄訊息刪除事件。

        Discord 的 on_message_delete 不會提供刪除者資訊，deleter 通常為 None。
        無法確認時顯示「未知」，不得亂猜。
        """
        if message.guild is None or message.author.bot:
            return

        guild_id = message.guild.id
        channel_id = message.channel.id if hasattr(message.channel, "id") else 0
        message_id = message.id
        author_id = message.author.id
        deleter_id = deleter.id if deleter else None

        original_content = message.content[:MAX_CONTENT_LENGTH] if message.content else ""

        # 持久化儲存
        try:
            with closing(sqlite3_connect(self.database_path)) as connection, connection:
                connection.execute(
                    """
                    INSERT INTO message_deletions (
                        guild_id, channel_id, message_id, author_id,
                        deleter_id, original_content, deleted_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        guild_id,
                        channel_id,
                        message_id,
                        author_id,
                        deleter_id,
                        original_content,
                        datetime.now(timezone.utc).timestamp(),
                    ),
                )
        except Exception:
            logger.exception("無法儲存訊息刪除紀錄")

        # 發送日誌 Embed
        await self._send_delete_log(
            guild_id=guild_id,
            channel=message.channel,
            message_id=message_id,
            author=message.author,
            deleter=deleter,
            original=original_content,
        )

    async def _send_edit_log(
        self,
        guild_id: int,
        channel: discord.abc.Messageable,
        message_id: int,
        author: discord.User | discord.Member,
        editor: discord.User | discord.Member | None,
        original: str,
        modified: str,
    ) -> None:
        """建立並發送編輯日誌 Embed。"""
        if not self.send_log_callback or not self.t:
            return

        # 編輯者顯示：能確認時顯示提及，否則顯示「未知」
        if editor is not None:
            editor_display = editor.mention
            editor_label = self.t.t("message_logs.editor", guild_id=guild_id).format(user=editor_display)
        else:
            editor_label = self.t.t("message_logs.editor_unknown", guild_id=guild_id)

        author_display = author.mention if hasattr(author, "mention") else str(author)
        author_label = self.t.t("message_logs.author", guild_id=guild_id).format(user=author_display)

        channel_name = getattr(channel, "name", "未知頻道")
        channel_label = self.t.t("message_logs.channel", guild_id=guild_id).format(channel=f"#{channel_name}")

        time_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        time_label = self.t.t("message_logs.time", guild_id=guild_id).format(time=time_str)

        # 原始內容與修改內容（若過長則截斷並加註）
        original_display = original if original else "(空白)"
        modified_display = modified if modified else "(空白)"
        if len(original) >= MAX_CONTENT_LENGTH:
            original_display = original[:MAX_CONTENT_LENGTH] + "..."
        if len(modified) >= MAX_CONTENT_LENGTH:
            modified_display = modified[:MAX_CONTENT_LENGTH] + "..."

        original_label = self.t.t("message_logs.original", guild_id=guild_id).format(content=original_display)
        modified_label = self.t.t("message_logs.modified", guild_id=guild_id).format(content=modified_display)

        embed = make_message_edit_embed(
            self.t,
            guild_id=guild_id,
            editor=editor_label,
            author=author_label,
            original=original_label,
            modified=modified_label,
            channel=channel_label,
            message_id=str(message_id),
            time_str=time_label,
        )

        try:
            await self.send_log_callback(guild_id, embed)
        except Exception:
            logger.exception("無法發送訊息編輯日誌")

    async def _send_delete_log(
        self,
        guild_id: int,
        channel: discord.abc.Messageable,
        message_id: int,
        author: discord.User | discord.Member,
        deleter: discord.User | discord.Member | None,
        original: str,
    ) -> None:
        """建立並發送刪除日誌 Embed。"""
        if not self.send_log_callback or not self.t:
            return

        # 刪除者顯示：能確認時顯示提及，否則顯示「未知」
        if deleter is not None:
            deleter_display = deleter.mention
            deleter_label = self.t.t("message_logs.deleter", guild_id=guild_id).format(user=deleter_display)
        else:
            deleter_label = self.t.t("message_logs.deleter_unknown", guild_id=guild_id)

        author_display = author.mention if hasattr(author, "mention") else str(author)
        author_label = self.t.t("message_logs.author", guild_id=guild_id).format(user=author_display)

        channel_name = getattr(channel, "name", "未知頻道")
        channel_label = self.t.t("message_logs.channel", guild_id=guild_id).format(channel=f"#{channel_name}")

        time_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        time_label = self.t.t("message_logs.time", guild_id=guild_id).format(time=time_str)

        original_display = original if original else "(空白)"
        if len(original) >= MAX_CONTENT_LENGTH:
            original_display = original[:MAX_CONTENT_LENGTH] + "..."

        original_label = self.t.t("message_logs.original", guild_id=guild_id).format(content=original_display)

        embed = make_message_delete_embed(
            self.t,
            guild_id=guild_id,
            deleter=deleter_label,
            author=author_label,
            original=original_label,
            channel=channel_label,
            message_id=str(message_id),
            time_str=time_label,
        )

        try:
            await self.send_log_callback(guild_id, embed)
        except Exception:
            logger.exception("無法發送訊息刪除日誌")
