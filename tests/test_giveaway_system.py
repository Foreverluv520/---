"""抽獎系統模組測試 - Giveaway System Tests

測試內容：
1. 舊資料庫遷移：建立沒有 notified_at 欄位的舊資料庫，驗證 migration 正確補齊
2. 新資料庫初始化：驗證所有必要欄位存在
3. 抽獎建立、參加、取消參加
4. 開獎（自動與提前結束）
5. 重抽排除歷史得主
6. Worker 迴路正常運作
"""

import asyncio
import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import Mock, patch, AsyncMock

from giveaway_system import (
    GiveawayManager,
    initialize_giveaway_database,
    _add_column_if_missing,
)


TAIWAN_TZ = timezone(timedelta(hours=8))


def _make_client_mock():
    """建立一個最小的 Discord.Client mock，供 GiveawayManager 使用。"""
    client = Mock()
    client.is_closed.return_value = False
    client.get_channel.return_value = None
    client.add_view = Mock()
    return client


def _make_t_mock():
    """建立一個 TranslationManager mock，回傳鍵本身。"""
    t = Mock()
    t.t.side_effect = lambda key, **kwargs: key
    return t


class GiveawayDatabaseMigrationTests(unittest.TestCase):
    """資料庫遷移測試：驗證舊資料庫能安全補齊缺欄位。"""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test.sqlite3"

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_new_database_has_all_columns(self) -> None:
        """新建立的資料庫應包含所有必要欄位。"""
        initialize_giveaway_database(self.db_path)
        with closing(sqlite3.connect(self.db_path)) as connection:
            columns = {
                row[1] for row in connection.execute(
                    "PRAGMA table_info(giveaways)"
                ).fetchall()
            }
        required = {
            "giveaway_id", "guild_id", "channel_id", "message_id", "prize",
            "description", "winner_count", "participant_count", "ends_at",
            "status", "notified_at", "announced_at", "ended_at",
            "winners_json", "notification_channel_id", "notify_role_id",
            "custom_notification_message", "notification_sent",
        }
        self.assertTrue(required.issubset(columns),
                        f"缺欄位：{required - columns}")

    def test_old_database_without_notified_at_gets_migrated(self) -> None:
        """舊資料庫（無 notified_at）應在 init 時補齊該欄位。"""
        # 建立一個沒有 notified_at 的舊版資料庫
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute(
                """
                CREATE TABLE giveaways (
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
            connection.execute(
                "INSERT INTO giveaways (giveaway_id, guild_id, channel_id, prize, winner_count, ends_at, status) "
                "VALUES ('old1', 1, 2, '舊獎品', 1, 0, 'active')"
            )

        # 執行 migration
        initialize_giveaway_database(self.db_path)

        # 驗證 notified_at 已補齊且舊資料保留
        with closing(sqlite3.connect(self.db_path)) as connection:
            columns = {
                row[1] for row in connection.execute(
                    "PRAGMA table_info(giveaways)"
                ).fetchall()
            }
            self.assertIn("notified_at", columns)
            row = connection.execute(
                "SELECT prize FROM giveaways WHERE giveaway_id = 'old1'"
            ).fetchone()
            self.assertEqual(row[0], "舊獎品")

    def test_add_column_if_missing_is_idempotent(self) -> None:
        """_add_column_if_missing 重複呼叫不應錯誤。"""
        initialize_giveaway_database(self.db_path)
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            # 第一次補齊
            _add_column_if_missing(connection, "giveaways", "notified_at", "REAL")
            columns_before = {
                row[1] for row in connection.execute(
                    "PRAGMA table_info(giveaways)"
                ).fetchall()
            }
            # 第二次應該不會重複新增或報错
            _add_column_if_missing(connection, "giveaways", "notified_at", "REAL")
            columns_after = {
                row[1] for row in connection.execute(
                    "PRAGMA table_info(giveaways)"
                ).fetchall()
            }
            self.assertEqual(columns_before, columns_after)


class GiveawayManagerFunctionalTests(unittest.TestCase):
    """GiveawayManager 功能測試。"""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "giveaway.sqlite3"
        initialize_giveaway_database(self.db_path)
        self.manager = GiveawayManager(
            database_path=self.db_path,
            client=_make_client_mock(),
            t=_make_t_mock(),
        )

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_get_giveaway_returns_none_for_unknown(self) -> None:
        self.assertIsNone(self.manager._get_giveaway("nonexistent"))

    def test_join_and_leave_toggle(self) -> None:
        """參加與取消參加應正確切換。"""
        # 建立抽獎（直接寫入資料庫，繞過 Discord 訊息發送）
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute(
                """
                INSERT INTO giveaways (
                    giveaway_id, guild_id, channel_id, prize,
                    winner_count, ends_at, status
                ) VALUES (?, 1, 2, '測試獎品', 1, ?, 'active')
                """,
                ("g1", time.time() + 3600),
            )

        # 參加
        success, key = self.manager.join_giveaway("g1", 42)
        self.assertTrue(success)
        self.assertEqual(key, "giveaway.join.success")

        # 重複參加
        success, key = self.manager.join_giveaway("g1", 42)
        self.assertFalse(success)
        self.assertEqual(key, "giveaway.join.already")

        # 取消參加
        success, key = self.manager.leave_giveaway("g1", 42)
        self.assertTrue(success)
        self.assertEqual(key, "giveaway.join.success")

        # 再次取消（未參加）
        success, key = self.manager.leave_giveaway("g1", 42)
        self.assertFalse(success)
        self.assertEqual(key, "giveaway.join.not_found")

    def test_join_closed_giveaway(self) -> None:
        """已結束的抽獎不應允許參加。"""
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute(
                """
                INSERT INTO giveaways (
                    giveaway_id, guild_id, channel_id, prize,
                    winner_count, ends_at, status
                ) VALUES (?, 1, 2, '已結束獎品', 1, ?, 'active')
                """,
                ("g2", time.time() - 10),
            )

        success, key = self.manager.join_giveaway("g2", 42)
        self.assertFalse(success)
        self.assertEqual(key, "giveaway.join.closed")

    def test_draw_giveaway_selects_winners(self) -> None:
        """開獎應從參加者中隨機選出得主。"""
        giveaway_id = "g3"
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute(
                """
                INSERT INTO giveaways (
                    giveaway_id, guild_id, channel_id, prize,
                    winner_count, ends_at, status
                ) VALUES (?, 1, 2, '獎品', 2, ?, 'active')
                """,
                (giveaway_id, time.time() - 10),
            )
            for uid in (101, 102, 103, 104, 105):
                connection.execute(
                    "INSERT INTO giveaway_entries (giveaway_id, user_id, joined_at) VALUES (?, ?, ?)",
                    (giveaway_id, uid, time.time()),
                )

        success = asyncio.run(self.manager.draw_giveaway(giveaway_id))
        self.assertTrue(success)

        giveaway = self.manager._get_giveaway(giveaway_id)
        self.assertEqual(giveaway["status"], "completed")
        winners = json.loads(giveaway["winners_json"])
        self.assertEqual(len(winners), 2)
        self.assertTrue(all(w in (101, 102, 103, 104, 105) for w in winners))

    def test_draw_giveaway_no_entries(self) -> None:
        """無參加者時應標記完成且得主為空。"""
        giveaway_id = "g4"
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute(
                """
                INSERT INTO giveaways (
                    giveaway_id, guild_id, channel_id, prize,
                    winner_count, ends_at, status
                ) VALUES (?, 1, 2, '無人參加獎品', 1, ?, 'active')
                """,
                (giveaway_id, time.time() - 10),
            )

        success = asyncio.run(self.manager.draw_giveaway(giveaway_id))
        self.assertTrue(success)
        giveaway = self.manager._get_giveaway(giveaway_id)
        self.assertEqual(giveaway["status"], "completed")
        self.assertEqual(json.loads(giveaway["winners_json"]), [])

    def test_reroll_excludes_previous_winners(self) -> None:
        """重抽應排除當前與歷史得主。"""
        giveaway_id = "g5"
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute(
                """
                INSERT INTO giveaways (
                    giveaway_id, guild_id, channel_id, prize,
                    winner_count, ends_at, status, winners_json
                ) VALUES (?, 1, 2, '重抽獎品', 1, ?, 'completed', ?)
                """,
                (giveaway_id, time.time() - 10, json.dumps([101])),
            )
            for uid in (101, 102, 103):
                connection.execute(
                    "INSERT INTO giveaway_entries (giveaway_id, user_id, joined_at) VALUES (?, ?, ?)",
                    (giveaway_id, uid, time.time()),
                )

        success, key = asyncio.run(self.manager.reroll_giveaway(
            giveaway_id,
            Mock(guild_id=1),
        ))
        self.assertTrue(success)
        self.assertEqual(key, "giveaway.reroll.success")

        giveaway = self.manager._get_giveaway(giveaway_id)
        new_winners = json.loads(giveaway["winners_json"])
        self.assertNotIn(101, new_winners)  # 原得主被排除
        self.assertIn(new_winners[0], (102, 103))

    def test_reroll_no_eligible(self) -> None:
        """所有人都中過獎時，重抽應回報無合格者。"""
        giveaway_id = "g6"
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute(
                """
                INSERT INTO giveaways (
                    giveaway_id, guild_id, channel_id, prize,
                    winner_count, ends_at, status, winners_json
                ) VALUES (?, 1, 2, '全中獎獎品', 1, ?, 'completed', ?)
                """,
                (giveaway_id, time.time() - 10, json.dumps([101])),
            )
            connection.execute(
                "INSERT INTO giveaway_entries (giveaway_id, user_id, joined_at) VALUES (?, ?, ?)",
                (giveaway_id, 101, time.time()),
            )

        success, key = asyncio.run(self.manager.reroll_giveaway(
            giveaway_id,
            Mock(guild_id=1),
        ))
        self.assertFalse(success)
        self.assertEqual(key, "giveaway.reroll.error_no_eligible")

    def test_worker_draws_due_giveaway(self) -> None:
        """Worker 迴路應處理到期的抽獎。"""
        giveaway_id = "g7"
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute(
                """
                INSERT INTO giveaways (
                    giveaway_id, guild_id, channel_id, prize,
                    winner_count, ends_at, status
                ) VALUES (?, 1, 2, '到期獎品', 1, ?, 'active')
                """,
                (giveaway_id, time.time() - 1),  # 已過期
            )
            connection.execute(
                "INSERT INTO giveaway_entries (giveaway_id, user_id, joined_at) VALUES (?, ?, ?)",
                (giveaway_id, 201, time.time()),
            )

        # 啟動 worker 並讓它跑一次
        self.manager._worker_task = asyncio.create_task(self.manager._worker_loop())
        # 等待 worker 處理（最多等 3 秒）
        for _ in range(60):
            giveaway = self.manager._get_giveaway(giveaway_id)
            if giveaway and giveaway["status"] == "completed":
                break
            time.sleep(0.05)
        self.manager._worker_task.cancel()

        giveaway = self.manager._get_giveaway(giveaway_id)
        self.assertEqual(giveaway["status"], "completed")
        winners = json.loads(giveaway["winners_json"])
        self.assertEqual(winners, [201])

    def test_notification_sent_column_exists_after_init(self) -> None:
        """確認 notification_sent 欄位在新資料庫中存在。"""
        initialize_giveaway_database(self.db_path)
        with closing(sqlite3.connect(self.db_path)) as connection:
            row = connection.execute(
                "SELECT notification_sent FROM giveaways LIMIT 1"
            ).fetchone()
            # 無資料時不應拋出欄位不存在錯誤
            self.assertIsNone(row)

    def test_set_notification_sent_on_old_database(self) -> None:
        """在舊資料庫（無 notified_at）上呼叫 _set_notification_sent 應不會失敗。"""
        # 建立無 notified_at 的舊資料庫
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute(
                """
                CREATE TABLE giveaways (
                    giveaway_id TEXT PRIMARY KEY,
                    guild_id INTEGER NOT NULL,
                    channel_id INTEGER NOT NULL,
                    message_id INTEGER,
                    prize TEXT NOT NULL,
                    winner_count INTEGER NOT NULL DEFAULT 1,
                    participant_count INTEGER NOT NULL DEFAULT 0,
                    ends_at REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    announced_at REAL,
                    ended_at REAL,
                    winners_json TEXT DEFAULT '[]'
                )
                """
            )
            connection.execute(
                "INSERT INTO giveaways (giveaway_id, guild_id, channel_id, prize, winner_count, ends_at, status) "
                "VALUES ('old2', 1, 2, '舊獎品', 1, 0, 'active')"
            )

        # 先執行 migration（修復 notified_at），再測試 _set_notification_sent
        initialize_giveaway_database(self.db_path)
        self.manager._set_notification_sent("old2")
        giveaway = self.manager._get_giveaway("old2")
        self.assertEqual(giveaway["notification_sent"], 1)


if __name__ == "__main__":
    unittest.main()
