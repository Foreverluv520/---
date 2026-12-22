"""抽獎系統模組 - Giveaway System

完整的抽獎系統，支援：
- 四個固定按鈕：參與人數、查看參與者、重抽、結束抽獎
- 即時參與人數更新與持久化
- 指定日期及時間開獎（台灣時區 UTC+8）
- 倒數時間顯示
- 抽獎通知與 Emoji
- 抽獎紀錄與資料保存
- Bot 重啟後恢復尚未結束的抽獎
- 重抽排除已中獎者
"""

import asyncio
import json
import logging
import random
import sqlite3
import time
from collections.abc import Iterable
from contextlib import closing
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

import discord
from discord import app_commands

from i18n import TranslationManager
from ui_helpers import (
    COLOR_ERROR,
    COLOR_PRIMARY,
    COLOR_SUCCESS,
    COLOR_WARNING,
    add_field_safe,
    format_countdown,
    format_datetime_taiwan,
    make_embed,
    make_error_embed,
    make_success_embed,
)

logger = logging.getLogger("discord_bot.giveaway")

TAIWAN_TZ = timezone(timedelta(hours=8))


def sqlite3_connect(database_path: Path):
    return sqlite3.connect(database_path, timeout=10)


def _add_column_if_missing(
    connection: sqlite3.Connection, table: str, column: str, definition: str
) -> None:
    """若資料表缺少指定欄位，則以 ALTER TABLE 新增（安全 migration）。

    使用 PRAGMA table_info() 檢查欄位是否已存在，避免重複新增。
    """
    existing = {
        row[1]
        for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
    }
    if column not in existing:
        connection.execute(
            f'ALTER TABLE {table} ADD COLUMN {column} {definition}'
        )
        logger.info(
            "已新增缺失欄位 %s.%s (%s)", table, column, definition
        )


def initialize_giveaway_database(database_path: Path) -> None:
    """確保抽獎相關資料表存在，並安全地為舊資料庫補齊缺欄位。"""
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3_connect(database_path)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS giveaways (
                giveaway_id TEXT PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                message_id INTEGER,
                prize TEXT NOT NULL,
                description TEXT,
                winner_count INTEGER NOT NULL DEFAULT 1,
                participant_count INTEGER NOT NULL DEFAULT 0,
                ends_at REAL NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                notified_at REAL,
                announced_at REAL,
                ended_at REAL,
                winners_json TEXT DEFAULT '[]',
                notification_channel_id INTEGER,
                notify_role_id INTEGER,
                custom_notification_message TEXT,
                notification_sent INTEGER DEFAULT 0
            )
            """
        )
        # 為舊資料庫補齊可能缺失的欄位（安全 migration，不重複新增）
        _add_column_if_missing(connection, "giveaways", "description", "TEXT")
        _add_column_if_missing(connection, "giveaways", "participant_count", "INTEGER NOT NULL DEFAULT 0")
        _add_column_if_missing(connection, "giveaways", "ended_at", "REAL")
        _add_column_if_missing(connection, "giveaways", "notified_at", "REAL")
        _add_column_if_missing(connection, "giveaways", "announced_at", "REAL")
        _add_column_if_missing(connection, "giveaways", "winners_json", "TEXT DEFAULT '[]'")
        _add_column_if_missing(connection, "giveaways", "notification_channel_id", "INTEGER")
        _add_column_if_missing(connection, "giveaways", "notify_role_id", "INTEGER")
        _add_column_if_missing(connection, "giveaways", "custom_notification_message", "TEXT")
        _add_column_if_missing(connection, "giveaways", "notification_sent", "INTEGER DEFAULT 0")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS giveaway_entries (
                giveaway_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                joined_at REAL NOT NULL,
                PRIMARY KEY (giveaway_id, user_id)
            )
            """
        )
        _add_column_if_missing(connection, "giveaway_entries", "joined_at", "REAL DEFAULT 0")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS giveaway_winner_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                giveaway_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                won_at REAL NOT NULL,
                reroll_count INTEGER DEFAULT 0
            )
            """
        )
        _add_column_if_missing(connection, "giveaway_winner_history", "won_at", "REAL DEFAULT 0")
        _add_column_if_missing(connection, "giveaway_winner_history", "reroll_count", "INTEGER DEFAULT 0")
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_giveaways_guild_status
            ON giveaways(guild_id, status)
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_giveaways_ends_at
            ON giveaways(ends_at)
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_giveaway_entries_giveaway
            ON giveaway_entries(giveaway_id)
            """
        )


def get_taiwan_now() -> datetime:
    """取得台灣時區目前時間。"""
    return datetime.now(TAIWAN_TZ)


def get_taiwan_timestamp() -> float:
    """取得台灣時區目前時間的 Unix 時間戳。"""
    return get_taiwan_now().timestamp()


class GiveawayManager:
    """抽獎系統管理器。"""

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
        self._active_views: dict[str, "GiveawayView"] = {}
        self._result_views: dict[str, "GiveawayResultView"] = {}
        self._worker_task: asyncio.Task | None = None
        self._countdown_tasks: dict[str, asyncio.Task] = {}
        initialize_giveaway_database(database_path)

    # ------------------------------------------------------------------
    # 資料庫存取
    # ------------------------------------------------------------------
    def _get_giveaway(self, giveaway_id: str) -> dict[str, Any] | None:
        with closing(sqlite3_connect(self.database_path)) as connection:
            row = connection.execute(
                """
                SELECT giveaway_id, guild_id, channel_id, message_id, prize,
                       description, winner_count, participant_count, ends_at,
                       status, notified_at, announced_at, ended_at,
                       winners_json, notification_channel_id, notify_role_id,
                       custom_notification_message, notification_sent
                FROM giveaways WHERE giveaway_id = ?
                """,
                (giveaway_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "giveaway_id": row[0],
            "guild_id": row[1],
            "channel_id": row[2],
            "message_id": row[3],
            "prize": row[4],
            "description": row[5],
            "winner_count": row[6],
            "participant_count": row[7],
            "ends_at": row[8],
            "status": row[9],
            "notified_at": row[10],
            "announced_at": row[11],
            "ended_at": row[12],
            "winners_json": row[13] or "[]",
            "notification_channel_id": row[14],
            "notify_role_id": row[15],
            "custom_notification_message": row[16],
            "notification_sent": row[17],
        }

    def _get_entries(self, giveaway_id: str) -> list[int]:
        with closing(sqlite3_connect(self.database_path)) as connection:
            rows = connection.execute(
                "SELECT user_id FROM giveaway_entries WHERE giveaway_id = ?",
                (giveaway_id,),
            ).fetchall()
        return [row[0] for row in rows]

    def _add_entry(self, giveaway_id: str, user_id: int) -> bool:
        try:
            with closing(sqlite3_connect(self.database_path)) as connection, connection:
                connection.execute(
                    "BEGIN IMMEDIATE"
                )
                # 檢查是否已參加
                existing = connection.execute(
                    "SELECT 1 FROM giveaway_entries WHERE giveaway_id = ? AND user_id = ?",
                    (giveaway_id, user_id),
                ).fetchone()
                if existing is not None:
                    connection.rollback()
                    return False
                connection.execute(
                    """
                    INSERT INTO giveaway_entries (giveaway_id, user_id, joined_at)
                    VALUES (?, ?, ?)
                    """,
                    (giveaway_id, user_id, time.time()),
                )
                connection.execute(
                    """
                    UPDATE giveaways
                    SET participant_count = participant_count + 1
                    WHERE giveaway_id = ?
                    """,
                    (giveaway_id,),
                )
                connection.commit()
            return True
        except sqlite3.Error:
            logger.exception("無法新增抽獎參加者")
            return False

    def _remove_entry(self, giveaway_id: str, user_id: int) -> bool:
        try:
            with closing(sqlite3_connect(self.database_path)) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                cursor = connection.execute(
                    "DELETE FROM giveaway_entries WHERE giveaway_id = ? AND user_id = ?",
                    (giveaway_id, user_id),
                )
                if cursor.rowcount == 0:
                    connection.rollback()
                    return False
                connection.execute(
                    """
                    UPDATE giveaways
                    SET participant_count = participant_count - 1
                    WHERE giveaway_id = ? AND participant_count > 0
                    """,
                    (giveaway_id,),
                )
                connection.commit()
            return True
        except sqlite3.Error:
            logger.exception("無法移除抽獎參加者")
            return False

    def _set_status(self, giveaway_id: str, status: str) -> None:
        with closing(sqlite3_connect(self.database_path)) as connection, connection:
            connection.execute(
                "UPDATE giveaways SET status = ? WHERE giveaway_id = ?",
                (status, giveaway_id),
            )

    def _set_winners(self, giveaway_id: str, winners: list[int]) -> None:
        with closing(sqlite3_connect(self.database_path)) as connection, connection:
            connection.execute(
                "UPDATE giveaways SET winners_json = ? WHERE giveaway_id = ?",
                (json.dumps(winners), giveaway_id),
            )

    def _set_announced(self, giveaway_id: str) -> None:
        with closing(sqlite3_connect(self.database_path)) as connection, connection:
            connection.execute(
                "UPDATE giveaways SET announced_at = ?, ended_at = ? WHERE giveaway_id = ?",
                (time.time(), time.time(), giveaway_id),
            )

    def _record_winner_history(self, giveaway_id: str, user_id: int, reroll_count: int = 0) -> None:
        with closing(sqlite3_connect(self.database_path)) as connection, connection:
            connection.execute(
                """
                INSERT INTO giveaway_winner_history (giveaway_id, user_id, won_at, reroll_count)
                VALUES (?, ?, ?, ?)
                """,
                (giveaway_id, user_id, time.time(), reroll_count),
            )

    def _get_previous_winners(self, giveaway_id: str) -> list[int]:
        with closing(sqlite3_connect(self.database_path)) as connection:
            rows = connection.execute(
                "SELECT user_id FROM giveaway_winner_history WHERE giveaway_id = ?",
                (giveaway_id,),
            ).fetchall()
        return [row[0] for row in rows]

    def _set_notification_sent(self, giveaway_id: str) -> None:
        with closing(sqlite3_connect(self.database_path)) as connection, connection:
            connection.execute(
                "UPDATE giveaways SET notification_sent = 1, notified_at = ? WHERE giveaway_id = ?",
                (time.time(), giveaway_id),
            )

    # ------------------------------------------------------------------
    # 抽獎建立
    # ------------------------------------------------------------------
    async def create_giveaway(
        self,
        interaction: discord.Interaction,
        prize: str,
        duration_minutes: int,
        winner_count: int,
        channel: discord.TextChannel,
        description: str = "",
        notification_channel: discord.TextChannel | None = None,
        notify_role: discord.Role | None = None,
        custom_message: str | None = None,
    ) -> discord.Message | None:
        """建立新抽獎並發布訊息。"""
        guild_id = interaction.guild_id
        if guild_id is None:
            await interaction.response.send_message(
                self.t.t("giveaway.create.error_guild", guild_id=guild_id),
                ephemeral=True,
            )
            return None

        giveaway_id = __import__("uuid").uuid4().hex
        ends_at = time.time() + duration_minutes * 60

        try:
            with closing(sqlite3_connect(self.database_path)) as connection, connection:
                connection.execute(
                    """
                    INSERT INTO giveaways (
                        giveaway_id, guild_id, channel_id, prize, description,
                        winner_count, ends_at, notification_channel_id,
                        notify_role_id, custom_notification_message
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        giveaway_id,
                        guild_id,
                        channel.id,
                        prize,
                        description,
                        winner_count,
                        ends_at,
                        notification_channel.id if notification_channel else None,
                        notify_role.id if notify_role else None,
                        custom_message,
                    ),
                )
        except sqlite3.Error:
            logger.exception("無法建立抽獎資料")
            await interaction.response.send_message(
                self.t.t("giveaway.create.error_failed", guild_id=guild_id),
                ephemeral=True,
            )
            return None

        # 建立 Embed
        embed = make_giveaway_embed(
            self.t,
            guild_id=guild_id,
            user_id=interaction.user.id,
            prize=prize,
            host=interaction.user.mention,
            winner_count=winner_count,
            participant_count=0,
            ends_at=ends_at,
            countdown_seconds=int(ends_at - time.time()),
            description=description,
            giveaway_id=giveaway_id,
        )

        view = GiveawayView(giveaway_id, self)
        try:
            message = await channel.send(embed=embed, view=view)
        except discord.HTTPException:
            logger.exception("無法發送抽獎訊息")
            self._set_status(giveaway_id, "failed")
            await interaction.response.send_message(
                self.t.t("giveaway.create.error_permission", guild_id=guild_id),
                ephemeral=True,
            )
            return None

        # 儲存訊息 ID
        try:
            with closing(sqlite3_connect(self.database_path)) as connection, connection:
                connection.execute(
                    "UPDATE giveaways SET message_id = ? WHERE giveaway_id = ?",
                    (message.id, giveaway_id),
                )
        except sqlite3.Error:
            logger.exception("無法儲存抽獎訊息 ID")

        self._active_views[giveaway_id] = view
        self.client.add_view(view, message_id=message.id)

        # 啟動倒數更新
        self._start_countdown(giveaway_id, ends_at, channel, message)

        # 發送通知
        await self._send_notification(
            giveaway_id, guild_id, channel, message, prize, interaction.user, description, ends_at
        )

        logger.info("建立抽獎 id=%s guild=%s", giveaway_id, guild_id)
        await interaction.followup.send(
            self.t.t("giveaway.create.success", guild_id=guild_id).format(jump_url=message.jump_url),
            ephemeral=True,
        )
        return message

    # ------------------------------------------------------------------
    # 倒數更新
    # ------------------------------------------------------------------
    def _start_countdown(
        self, giveaway_id: str, ends_at: float, channel: discord.TextChannel, message: discord.Message
    ) -> None:
        """啟動倒數更新任務。"""
        task = asyncio.create_task(self._countdown_loop(giveaway_id, ends_at, channel, message))
        self._countdown_tasks[giveaway_id] = task

    async def _countdown_loop(
        self, giveaway_id: str, ends_at: float, channel: discord.TextChannel, message: discord.Message
    ) -> None:
        """每 30 秒更新一次倒數時間。"""
        while not self.client.is_closed():
            remaining = int(ends_at - time.time())
            if remaining <= 0:
                break
            try:
                embed = make_giveaway_embed(
                    self.t,
                    guild_id=message.guild.id if message.guild else None,
                    user_id=None,
                    prize=self._get_giveaway(giveaway_id)["prize"] if self._get_giveaway(giveaway_id) else "",
                    host="",
                    winner_count=self._get_giveaway(giveaway_id)["winner_count"] if self._get_giveaway(giveaway_id) else 1,
                    participant_count=self._get_giveaway(giveaway_id)["participant_count"] if self._get_giveaway(giveaway_id) else 0,
                    ends_at=ends_at,
                    countdown_seconds=remaining,
                    giveaway_id=giveaway_id,
                )
                await message.edit(embed=embed, view=GiveawayView(giveaway_id, self))
            except discord.NotFound:
                break
            except discord.HTTPException:
                break
            await asyncio.sleep(30)
        self._countdown_tasks.pop(giveaway_id, None)

    def stop_countdown(self, giveaway_id: str) -> None:
        """停止倒數任務。"""
        task = self._countdown_tasks.pop(giveaway_id, None)
        if task:
            task.cancel()

    # ------------------------------------------------------------------
    # 參加 / 取消參加
    # ------------------------------------------------------------------
    async def join_giveaway(self, giveaway_id: str, user_id: int) -> tuple[bool, str]:
        """參加抽獎。回傳 (成功, 訊息鍵)。"""
        giveaway = self._get_giveaway(giveaway_id)
        if giveaway is None:
            return False, "giveaway.join.not_found"
        if giveaway["status"] != "active":
            return False, "giveaway.join.closed"
        if giveaway["ends_at"] <= time.time():
            return False, "giveaway.join.closed"
        if self._add_entry(giveaway_id, user_id):
            return True, "giveaway.join.success"
        return False, "giveaway.join.already"

    async def leave_giveaway(self, giveaway_id: str, user_id: int) -> tuple[bool, str]:
        """取消參加抽獎。"""
        giveaway = self._get_giveaway(giveaway_id)
        if giveaway is None:
            return False, "giveaway.join.not_found"
        if self._remove_entry(giveaway_id, user_id):
            return True, "giveaway.join.success"
        return False, "giveaway.join.not_found"

    # ------------------------------------------------------------------
    # 查看參與者
    # ------------------------------------------------------------------
    async def get_participants(
        self, giveaway_id: str, page: int = 0, page_size: int = 10
    ) -> tuple[list[int], int]:
        """取得參加者分頁列表。"""
        with closing(sqlite3_connect(self.database_path)) as connection:
            total = connection.execute(
                "SELECT COUNT(*) FROM giveaway_entries WHERE giveaway_id = ?",
                (giveaway_id,),
            ).fetchone()[0]
            rows = connection.execute(
                """
                SELECT user_id FROM giveaway_entries
                WHERE giveaway_id = ?
                ORDER BY joined_at ASC
                LIMIT ? OFFSET ?
                """,
                (giveaway_id, page_size, page * page_size),
            ).fetchall()
        return [row[0] for row in rows], total

    # ------------------------------------------------------------------
    # 開獎（自然結束或提前結束）
    # ------------------------------------------------------------------
    async def draw_giveaway(self, giveaway_id: str) -> bool:
        """執行開獎。回傳是否成功。"""
        giveaway = self._get_giveaway(giveaway_id)
        if giveaway is None or giveaway["status"] != "active":
            return False
        if giveaway["ends_at"] > time.time():
            return False

        entries = self._get_entries(giveaway_id)
        winner_count = giveaway["winner_count"]

        if not entries:
            self._set_status(giveaway_id, "completed")
            self._set_winners(giveaway_id, [])
            self._set_announced(giveaway_id)
            await self._announce_giveaway(giveaway_id, [])
            return True

        winners = random.SystemRandom().sample(
            entries, min(winner_count, len(entries))
        )
        self._set_status(giveaway_id, "completed")
        self._set_winners(giveaway_id, winners)
        self._set_announced(giveaway_id)

        for user_id in winners:
            self._record_winner_history(giveaway_id, user_id)

        await self._announce_giveaway(giveaway_id, winners)
        self.stop_countdown(giveaway_id)
        return True

    async def end_giveaway_early(
        self, giveaway_id: str, interaction: discord.Interaction
    ) -> tuple[bool, str]:
        """提前結束抽獎。"""
        guild_id = interaction.guild_id
        if guild_id is None:
            return False, "giveaway.end.error_guild"

        giveaway = self._get_giveaway(giveaway_id)
        if giveaway is None:
            return False, "giveaway.end.not_found"
        if giveaway["status"] != "active":
            return False, "giveaway.end.already_ended"

        entries = self._get_entries(giveaway_id)
        winner_count = giveaway["winner_count"]

        if not entries:
            self._set_status(giveaway_id, "completed")
            self._set_winners(giveaway_id, [])
            self._set_announced(giveaway_id)
            await self._announce_giveaway(giveaway_id, [])
            self.stop_countdown(giveaway_id)
            return True, "giveaway.end.success"

        winners = random.SystemRandom().sample(
            entries, min(winner_count, len(entries))
        )
        self._set_status(giveaway_id, "completed")
        self._set_winners(giveaway_id, winners)
        self._set_announced(giveaway_id)

        for user_id in winners:
            self._record_winner_history(giveaway_id, user_id)

        await self._announce_giveaway(giveaway_id, winners)
        self.stop_countdown(giveaway_id)

        # 記錄日誌
        if self.send_log_callback:
            await self.send_log_callback(
                guild_id,
                make_embed(
                    title=self.t.t("giveaway.worker.end_title", guild_id=guild_id),
                    description=self.t.t("giveaway.worker.end_description", guild_id=guild_id).format(
                        id=giveaway_id,
                        user=interaction.user.mention,
                        count=len(entries),
                        count2=len(winners),
                    ),
                    color=COLOR_WARNING,
                ),
            )

        return True, "giveaway.end.success"

    # ------------------------------------------------------------------
    # 重抽
    # ------------------------------------------------------------------
    async def reroll_giveaway(
        self, giveaway_id: str, interaction: discord.Interaction
    ) -> tuple[bool, str]:
        """重新抽選中獎者，排除已中獎者。"""
        guild_id = interaction.guild_id
        if guild_id is None:
            return False, "giveaway.reroll.error_permission"

        giveaway = self._get_giveaway(giveaway_id)
        if giveaway is None:
            return False, "giveaway.reroll.error_not_found"
        if giveaway["status"] != "completed":
            return False, "giveaway.reroll.error_not_found"

        entries = self._get_entries(giveaway_id)
        current_winners = json.loads(giveaway["winners_json"] or "[]")
        previous_winners = self._get_previous_winners(giveaway_id)
        winner_count = giveaway["winner_count"]

        # 排除所有已中獎者（當前 + 歷史）
        all_previous = set(current_winners) | set(previous_winners)
        eligible = [uid for uid in entries if uid not in all_previous]

        if not eligible:
            return False, "giveaway.reroll.error_no_eligible"

        new_winners = random.SystemRandom().sample(
            eligible, min(winner_count, len(eligible))
        )

        self._set_winners(giveaway_id, new_winners)
        for user_id in new_winners:
            self._record_winner_history(giveaway_id, user_id, reroll_count=1)

        # 更新結果訊息
        await self._update_result_message(giveaway_id, new_winners)

        # 公布重抽結果
        channel = self.client.get_channel(giveaway["channel_id"])
        if channel:
            winner_mentions = "、".join(f"<@{uid}>" for uid in new_winners)
            announcement = self.t.t(
                "giveaway.reroll_button.announcement",
                guild_id=guild_id,
                prize=giveaway["prize"],
                winners=winner_mentions,
            )
            try:
                await channel.send(
                    announcement,
                    allowed_mentions=discord.AllowedMentions(users=True),
                )
            except discord.HTTPException:
                logger.exception("無法發布重抽結果公告")

        if self.send_log_callback:
            await self.send_log_callback(
                guild_id,
                make_embed(
                    title=self.t.t("giveaway.reroll_button.title", guild_id=guild_id),
                    description=self.t.t("giveaway.reroll_button.description", guild_id=guild_id),
                    color=COLOR_PRIMARY,
                ),
            )

        return True, "giveaway.reroll.success"

    # ------------------------------------------------------------------
    # 結果公告與訊息更新
    # ------------------------------------------------------------------
    async def _announce_giveaway(self, giveaway_id: str, winners: list[int]) -> None:
        """公布抽獎結果並更新訊息。"""
        giveaway = self._get_giveaway(giveaway_id)
        if giveaway is None:
            return

        channel = self.client.get_channel(giveaway["channel_id"])
        if channel is None:
            return

        # 更新原訊息 - 顯示結果
        try:
            message = await channel.fetch_message(giveaway["message_id"]) if giveaway["message_id"] else None
        except (discord.NotFound, discord.HTTPException):
            message = None

        if message:
            embed = make_embed(
                title=self.t.t("giveaway.worker.title", guild_id=giveaway["guild_id"]),
                description=self.t.t("giveaway.worker.ended_content", guild_id=giveaway["guild_id"]),
                color=COLOR_PRIMARY,
            )
            if winners:
                winner_mentions = "\n".join(f"• <@{uid}>" for uid in winners)
                embed.add_field(
                    name=self.t.t("giveaway.worker.winners_label", guild_id=giveaway["guild_id"]),
                    value=winner_mentions,
                    inline=False,
                )
            else:
                embed.description = self.t.t("giveaway.worker.no_participants", guild_id=giveaway["guild_id"])

            embed.set_footer(
                text=self.t.t("giveaway.worker.footer", guild_id=giveaway["guild_id"]).format(id=giveaway_id)
            )

            try:
                await message.edit(embed=embed, view=None)
            except discord.HTTPException:
                logger.exception("無法更新抽獎結果訊息")

        # 發送結果通知
        if winners:
            winner_mentions = "\n".join(f"• <@{uid}>" for uid in winners)
            result_text = self.t.t(
                "giveaway.end.success", guild_id=giveaway["guild_id"]
            ) + "\n" + winner_mentions
        else:
            result_text = self.t.t("giveaway.end.no_winners", guild_id=giveaway["guild_id"])

        try:
            await channel.send(
                result_text,
                allowed_mentions=discord.AllowedMentions(users=True),
            )
        except discord.HTTPException:
            logger.exception("無法發送抽獎結果")

        # 記錄日誌
        if self.send_log_callback:
            await self.send_log_callback(
                giveaway["guild_id"],
                make_embed(
                    title=self.t.t("giveaway.worker.log_title", guild_id=giveaway["guild_id"]),
                    description=self.t.t("giveaway.worker.log_description", guild_id=giveaway["guild_id"]).format(
                        id=giveaway_id,
                        count=giveaway["participant_count"],
                        count2=len(winners),
                    ),
                    color=COLOR_SUCCESS,
                ),
            )

    async def _update_result_message(self, giveaway_id: str, winners: list[int]) -> None:
        """更新抽獎結果訊息（重抽後）。"""
        giveaway = self._get_giveaway(giveaway_id)
        if giveaway is None or not giveaway["message_id"]:
            return

        channel = self.client.get_channel(giveaway["channel_id"])
        if channel is None:
            return

        try:
            message = await channel.fetch_message(giveaway["message_id"])
        except (discord.NotFound, discord.HTTPException):
            return

        embed = make_embed(
            title=self.t.t("giveaway.reroll_button.title", guild_id=giveaway["guild_id"]),
            description=self.t.t("giveaway.reroll_button.description", guild_id=giveaway["guild_id"]),
            color=COLOR_PRIMARY,
        )
        if winners:
            winner_mentions = "\n".join(f"• <@{uid}>" for uid in winners)
            embed.add_field(
                name=self.t.t("giveaway.worker.winners_label", guild_id=giveaway["guild_id"]),
                value=winner_mentions,
                inline=False,
            )
        embed.set_footer(
            text=self.t.t("giveaway.worker.footer", guild_id=giveaway["guild_id"]).format(id=giveaway_id)
        )

        try:
            await message.edit(embed=embed, view=GiveawayResultView(giveaway_id, self))
        except discord.HTTPException:
            logger.exception("無法更新重抽結果訊息")

    # ------------------------------------------------------------------
    # 通知
    # ------------------------------------------------------------------
    async def _send_notification(
        self,
        giveaway_id: str,
        guild_id: int,
        channel: discord.TextChannel,
        message: discord.Message,
        prize: str,
        host: discord.User,
        description: str,
        ends_at: float,
    ) -> None:
        """發送抽獎通知。"""
        giveaway = self._get_giveaway(giveaway_id)
        if giveaway is None or giveaway["notification_sent"]:
            return

        notify_channel_id = giveaway["notification_channel_id"]
        notify_role_id = giveaway["notify_role_id"]
        custom_message = giveaway["custom_notification_message"]

        target_channel = None
        if notify_channel_id:
            target_channel = self.client.get_channel(notify_channel_id)
        if target_channel is None:
            target_channel = channel

        role_mention = f"<@&{notify_role_id}>" if notify_role_id else ""

        content_parts = []
        if custom_message:
            content_parts.append(custom_message)
        if role_mention:
            content_parts.append(role_mention)
        if not content_parts:
            content_parts.append(self.t.t("giveaway.notification.title", guild_id=guild_id))

        embed = make_embed(
            title=self.t.t("giveaway.notification.title", guild_id=guild_id),
            description=self.t.t("giveaway.notification.description", guild_id=guild_id),
            color=COLOR_PRIMARY,
        )
        embed.add_field(
            name=self.t.t("giveaway.notification.prize", guild_id=guild_id).format(prize=prize),
            value="",
            inline=False,
        )
        embed.add_field(
            name=self.t.t("giveaway.notification.host", guild_id=guild_id).format(host=host.mention),
            value="",
            inline=False,
        )
        embed.add_field(
            name=self.t.t("giveaway.notification.ends_at", guild_id=guild_id).format(
                time=format_datetime_taiwan(ends_at)
            ),
            value="",
            inline=False,
        )

        try:
            await target_channel.send(
                "\n".join(content_parts),
                embed=embed,
                allowed_mentions=discord.AllowedMentions(roles=True, users=True),
            )
        except discord.HTTPException:
            logger.exception("無法發送抽獎通知")

        self._set_notification_sent(giveaway_id)

    # ------------------------------------------------------------------
    # Worker：自動開獎與恢復
    # ------------------------------------------------------------------
    async def start_worker(self) -> None:
        """啟動抽獎 worker，恢復尚未結束的抽獎。"""
        if self._worker_task is not None and not self._worker_task.done():
            return

        # 恢復活躍抽獎的視圖
        await self._restore_views()

        self._worker_task = asyncio.create_task(self._worker_loop())
        logger.info("抽獎 worker 已啟動")

    async def _restore_views(self) -> None:
        """從資料庫恢復活躍抽獎的視圖。"""
        with closing(sqlite3_connect(self.database_path)) as connection:
            rows = connection.execute(
                """
                SELECT giveaway_id, message_id, channel_id
                FROM giveaways
                WHERE status = 'active' AND message_id IS NOT NULL
                """
            ).fetchall()
            completed = connection.execute(
                """
                SELECT giveaway_id, message_id, channel_id
                FROM giveaways
                WHERE status = 'completed' AND announced_at IS NOT NULL AND message_id IS NOT NULL
                """
            ).fetchall()

        for giveaway_id, message_id, channel_id in rows:
            channel = self.client.get_channel(channel_id) if channel_id else None
            if channel:
                try:
                    message = await channel.fetch_message(message_id)
                    view = GiveawayView(giveaway_id, self)
                    self._active_views[giveaway_id] = view
                    self.client.add_view(view, message_id=message_id)
                except (discord.NotFound, discord.HTTPException):
                    pass

        for giveaway_id, message_id, channel_id in completed:
            channel = self.client.get_channel(channel_id) if channel_id else None
            if channel:
                try:
                    message = await channel.fetch_message(message_id)
                    view = GiveawayResultView(giveaway_id, self)
                    self._result_views[giveaway_id] = view
                    self.client.add_view(view, message_id=message_id)
                except (discord.NotFound, discord.HTTPException):
                    pass

    async def _worker_loop(self) -> None:
        """抽獎 worker 主迴路，每 15 秒檢查一次。"""
        while not self.client.is_closed():
            try:
                # 檢查到期的抽獎
                with closing(sqlite3_connect(self.database_path)) as connection:
                    due = connection.execute(
                        """
                        SELECT giveaway_id FROM giveaways
                        WHERE status = 'active' AND ends_at <= ?
                        """,
                        (time.time(),),
                    ).fetchall()

                for (giveaway_id,) in due:
                    await self.draw_giveaway(giveaway_id)

                # 公布尚未公布的已完成抽獎
                with closing(sqlite3_connect(self.database_path)) as connection:
                    unannounced = connection.execute(
                        """
                        SELECT giveaway_id FROM giveaways
                        WHERE status = 'completed' AND announced_at IS NULL
                        """,
                    ).fetchall()

                for (giveaway_id,) in unannounced:
                    giveaway = self._get_giveaway(giveaway_id)
                    if giveaway:
                        winners = json.loads(giveaway["winners_json"] or "[]")
                        await self._announce_giveaway(giveaway_id, winners)

            except Exception:
                logger.exception("抽獎 worker 發生錯誤")

            await asyncio.sleep(1)

    async def stop_worker(self) -> None:
        """停止抽獎 worker。"""
        if self._worker_task:
            self._worker_task.cancel()
            self._worker_task = None
        for task in self._countdown_tasks.values():
            task.cancel()
        self._countdown_tasks.clear()

    async def register_command(self, tree: app_commands.CommandTree, t: TranslationManager) -> None:
        """註冊抽獎指令群組。"""
        register_giveaway_commands(tree, self, t)


# ------------------------------------------------------------------
# Discord UI Views
# ------------------------------------------------------------------
class GiveawayView(discord.ui.View):
    """抽獎主視圖，包含四個按鈕。"""

    def __init__(self, giveaway_id: str, manager: GiveawayManager) -> None:
        super().__init__(timeout=None)
        self.giveaway_id = giveaway_id
        self.manager = manager

    @discord.ui.button(
        label="🎉 參與人數 (0)",
        style=discord.ButtonStyle.success,
        custom_id="giveaway:join",
        emoji="🎉",
    )
    async def join_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        guild_id = interaction.guild_id
        user_id = interaction.user.id

        await interaction.response.defer()
        success, key = await self.manager.join_giveaway(self.giveaway_id, user_id)

        if success:
            # 更新按鈕人數
            giveaway = self.manager._get_giveaway(self.giveaway_id)
            count = giveaway["participant_count"] if giveaway else 0
            button.label = f"🎉 參與人數 ({count})"

            # 更新 Embed 參與人數
            try:
                embed = interaction.message.embeds[0] if interaction.message.embeds else None
                if embed:
                    # 更新參與人數欄位
                    for i, field in enumerate(embed.fields):
                        if "參與人數" in field.name or "Participants" in field.name:
                            embed.set_field_at(
                                i,
                                name=self.manager.t.t(
                                    "giveaway.embed.participants",
                                    guild_id=guild_id,
                                ).format(count=count),
                                value="",
                                inline=False,
                            )
                            break
                    await interaction.message.edit(embed=embed, view=self)
            except (discord.HTTPException, IndexError):
                pass

            await interaction.followup.send(
                self.manager.t.t("giveaway.join.success", guild_id=guild_id),
                ephemeral=True,
            )
        else:
            await interaction.response.send_message(
                self.manager.t.t(key, guild_id=guild_id),
                ephemeral=True,
            )

    @discord.ui.button(
        label="ℹ️ 查看參與者",
        style=discord.ButtonStyle.secondary,
        custom_id="giveaway:participants",
        emoji="ℹ️",
    )
    async def participants_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        user_ids, total = await self.manager.get_participants(self.giveaway_id, page=0)
        view = GiveawayParticipantsView(self.giveaway_id, self.manager, user_ids, total, page=0)
        embed = view.make_embed()
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)

    @discord.ui.button(
        label="🔄 重抽",
        style=discord.ButtonStyle.secondary,
        custom_id="giveaway:reroll",
        emoji="🔄",
    )
    async def reroll_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        guild_id = interaction.guild_id
        if not interaction.permissions.manage_guild:
            await interaction.response.send_message(
                self.manager.t.t("giveaway.reroll.error_permission", guild_id=guild_id),
                ephemeral=True,
            )
            return

        success, key = await self.manager.reroll_giveaway(self.giveaway_id, interaction)
        if success:
            await interaction.response.send_message(
                self.manager.t.t(key, guild_id=guild_id),
                ephemeral=True,
            )
        else:
            await interaction.response.send_message(
                self.manager.t.t(key, guild_id=guild_id),
                ephemeral=True,
            )

    @discord.ui.button(
        label="🟥 結束抽獎",
        style=discord.ButtonStyle.danger,
        custom_id="giveaway:end",
        emoji="🟥",
    )
    async def end_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        guild_id = interaction.guild_id
        if not interaction.permissions.manage_guild:
            await interaction.response.send_message(
                self.manager.t.t("giveaway.end.permission", guild_id=guild_id),
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        success, key = await self.manager.end_giveaway_early(self.giveaway_id, interaction)
        if success:
            await interaction.followup.send(
                self.manager.t.t(key, guild_id=guild_id),
                ephemeral=True,
            )
            # 更新按鈕狀態為停用
            for item in self.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True
            try:
                await interaction.message.edit(view=self)
            except discord.HTTPException:
                pass
        else:
            await interaction.response.send_message(
                self.manager.t.t(key, guild_id=guild_id),
                ephemeral=True,
            )


class GiveawayResultView(discord.ui.View):
    """抽獎結果視圖（結束後顯示）。"""

    def __init__(self, giveaway_id: str, manager: GiveawayManager) -> None:
        super().__init__(timeout=None)
        self.giveaway_id = giveaway_id
        self.manager = manager

    @discord.ui.button(
        label="🔄 重抽",
        style=discord.ButtonStyle.secondary,
        custom_id="giveaway:result:reroll",
        emoji="🔄",
    )
    async def reroll_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        guild_id = interaction.guild_id
        if not interaction.permissions.manage_guild:
            await interaction.response.send_message(
                self.manager.t.t("giveaway.reroll.error_permission", guild_id=guild_id),
                ephemeral=True,
            )
            return

        success, key = await self.manager.reroll_giveaway(self.giveaway_id, interaction)
        if success:
            await interaction.response.send_message(
                self.manager.t.t(key, guild_id=guild_id),
                ephemeral=True,
            )
        else:
            await interaction.response.send_message(
                self.manager.t.t(key, guild_id=guild_id),
                ephemeral=True,
            )


class GiveawayParticipantsView(discord.ui.View):
    """參與者分頁視圖。"""

    def __init__(
        self,
        giveaway_id: str,
        manager: GiveawayManager,
        user_ids: list[int],
        total: int,
        page: int = 0,
    ) -> None:
        super().__init__(timeout=180)
        self.giveaway_id = giveaway_id
        self.manager = manager
        self.user_ids = user_ids
        self.total = total
        self.page = page
        self.page_size = 10

        self.previous_page.disabled = page == 0
        self.next_page.disabled = (page + 1) * self.page_size >= total

    def make_embed(self) -> discord.Embed:
        guild_id = None
        # 嘗試從給獎取得 guild_id
        giveaway = self.manager._get_giveaway(self.giveaway_id)
        if giveaway:
            guild_id = giveaway["guild_id"]

        embed = discord.Embed(
            title=self.manager.t.t(
                "giveaway.participants_view.title", guild_id=guild_id, total=self.total
            ),
            color=COLOR_PRIMARY,
        )

        if not self.user_ids:
            embed.description = self.manager.t.t(
                "giveaway.participants_view.none", guild_id=guild_id
            )
        else:
            entries = []
            for index, user_id in enumerate(self.user_ids):
                page_index = self.page * self.page_size + index + 1
                try:
                    user = self.manager.client.get_user(user_id)
                    name = user.display_name if user else f"使用者 {user_id}"
                    entries.append(f"{page_index}. <@{user_id}> ({name})")
                except Exception:
                    entries.append(f"{page_index}. <@{user_id}>")
            embed.description = "\n".join(entries)

        total_pages = (self.total + self.page_size - 1) // self.page_size
        embed.set_footer(
            text=self.manager.t.t(
                "giveaway.participants_view.footer",
                guild_id=guild_id,
                page=self.page + 1,
                total=max(1, total_pages),
            )
        )
        return embed

    async def change_page(self, interaction: discord.Interaction, page: int) -> None:
        self.page = page
        self.previous_page.disabled = page == 0
        self.next_page.disabled = (page + 1) * self.page_size >= self.total

        user_ids, total = await self.manager.get_participants(
            self.giveaway_id, page=page, page_size=self.page_size
        )
        self.user_ids = user_ids
        self.total = total

        await interaction.response.defer()
        await interaction.edit_original_response(
            embed=self.make_embed(), view=self
        )

    @discord.ui.button(
        label="上一頁",
        style=discord.ButtonStyle.secondary,
        custom_id="giveaway:participants:prev",
    )
    async def previous_page(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.change_page(interaction, max(0, self.page - 1))

    @discord.ui.button(
        label="下一頁",
        style=discord.ButtonStyle.secondary,
        custom_id="giveaway:participants:next",
    )
    async def next_page(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.change_page(interaction, self.page + 1)


# ------------------------------------------------------------------
# 指令群組註冊
# ------------------------------------------------------------------
def register_giveaway_commands(
    tree: app_commands.CommandTree,
    manager: GiveawayManager,
    t: TranslationManager,
) -> None:
    """註冊抽獎指令群組。"""

    giveaway_group = app_commands.Group(
        name="giveaway",
        description="建立並管理自動抽獎",
        default_permissions=discord.Permissions(manage_guild=True),
    )

    @giveaway_group.command(
        name="create", description="建立按鈕參加的自動抽獎"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.describe(
        prize="抽獎獎品",
        duration_minutes="抽獎時間（分鐘，1 到 10080）",
        winners="中獎人數（1 到 20 人）",
        channel="發布頻道（預設為當前頻道）",
        notification_channel="通知頻道",
        notify_role="通知身分組",
        custom_message="自訂通知訊息",
    )
    async def giveaway_create(
        interaction: discord.Interaction,
        prize: str,
        duration_minutes: app_commands.Range[int, 1, 10080],
        winners: app_commands.Range[int, 1, 20],
        channel: discord.TextChannel | None = None,
        notification_channel: discord.TextChannel | None = None,
        notify_role: discord.Role | None = None,
        custom_message: str | None = None,
    ) -> None:
        guild_id = interaction.guild_id
        target_channel = channel or interaction.channel
        if not isinstance(target_channel, discord.TextChannel):
            await interaction.response.send_message(
                t.t("giveaway.create.error_guild", guild_id=guild_id),
                ephemeral=True,
            )
            return

        await manager.create_giveaway(
            interaction=interaction,
            prize=prize,
            duration_minutes=duration_minutes,
            winner_count=winners,
            channel=target_channel,
            notification_channel=notification_channel,
            notify_role=notify_role,
            custom_message=custom_message,
        )

    @giveaway_group.command(
        name="list", description="列出本伺服器已完成並公布的抽獎"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def giveaway_list(interaction: discord.Interaction) -> None:
        guild_id = interaction.guild_id
        if guild_id is None:
            await interaction.response.send_message(
                t.t("giveaway.create.error_guild", guild_id=None),
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        with closing(sqlite3_connect(manager.database_path)) as connection:
            rows = connection.execute(
                """
                SELECT giveaway_id, prize, winner_count, winners_json, ended_at
                FROM giveaways
                WHERE guild_id = ? AND status = 'completed' AND announced_at IS NOT NULL
                ORDER BY ended_at DESC
                LIMIT 25
                """,
                (guild_id,),
            ).fetchall()

        if not rows:
            await interaction.followup.send(
                t.t("giveaway.list.none", guild_id=guild_id),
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
            time_str = format_datetime_taiwan(ended_at) if ended_at else "未知"
            lines.append(
                f"• `{giveaway_id}` — {discord.utils.escape_markdown(prize)} "
                f"（{t.t('giveaway.list.entry', guild_id=guild_id).format(id=giveaway_id, prize=prize, count=actual_winners, time=time_str)})"
            )
            # 簡化：只顯示基本資訊
            lines[-1] = (
                f"• `{giveaway_id}` — {discord.utils.escape_markdown(prize)} "
                f"（得主 {actual_winners} 人，結束 {time_str}）"
            )

        embed = discord.Embed(
            title=t.t("giveaway.list.title", guild_id=guild_id, guild_name=interaction.guild.name if interaction.guild else ""),
            description="\n".join(lines),
            color=COLOR_PRIMARY,
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @giveaway_group.command(
        name="reroll", description="重新抽出已完成且已公布抽獎的得主"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.describe(
        giveaway_id="要重新抽獎的抽獎 ID（見 /giveaway list）"
    )
    async def giveaway_reroll(
        interaction: discord.Interaction,
        giveaway_id: str,
    ) -> None:
        guild_id = interaction.guild_id
        if guild_id is None:
            await interaction.response.send_message(
                t.t("giveaway.create.error_guild", guild_id=None),
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        success, key = await manager.reroll_giveaway(giveaway_id, interaction)
        if success:
            await interaction.followup.send(
                t.t(key, guild_id=guild_id),
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                t.t(key, guild_id=guild_id),
                ephemeral=True,
            )

    tree.add_command(giveaway_group)
