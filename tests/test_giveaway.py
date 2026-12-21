import asyncio
import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import bot
from bot import (
    compute_reroll_winners,
    giveaway_result_description,
    message_edit_has_changed,
    parse_snowflake,
    select_reroll_winners,
)


class GiveawayRerollTests(unittest.TestCase):
    def test_reroll_excludes_all_previous_winners_and_caps_to_eligible_entries(self) -> None:
        winners = select_reroll_winners(
            entries=[1, 2, 3, 4],
            previous_winners=[1, 2],
            winner_count=5,
        )
        self.assertEqual(set(winners), {3, 4})

    def test_reroll_returns_no_winners_when_all_entries_won_before(self) -> None:
        self.assertEqual(
            select_reroll_winners(
                entries=[1, 2],
                previous_winners=[1, 2],
                winner_count=1,
            ),
            [],
        )

    def test_reroll_rejects_non_positive_winner_count(self) -> None:
        with self.assertRaises(ValueError):
            select_reroll_winners([1], [], 0)

    def test_reroll_excludes_current_and_previous_winners(self) -> None:
        winners = compute_reroll_winners(
            entries=[1, 2, 3, 4],
            current_winners=[1, 2],
            previous_winners=[1],
            winner_count=2,
        )
        self.assertEqual(set(winners), {3, 4})

    def test_reroll_returns_no_winners_when_current_winners_cover_entries(self) -> None:
        self.assertEqual(
            compute_reroll_winners(
                entries=[1, 2],
                current_winners=[1, 2],
                previous_winners=[],
                winner_count=1,
            ),
            [],
        )

    def test_draw_result_description_shows_each_winner(self) -> None:
        description = giveaway_result_description("獎品", [123, 456])
        self.assertIn("<@123>", description)
        self.assertIn("<@456>", description)

    def test_draw_result_description_handles_no_entries(self) -> None:
        self.assertIn(
            "沒有參加者",
            giveaway_result_description("獎品", []),
        )


class BotInputAndEventTests(unittest.TestCase):
    def test_snowflake_parser_accepts_valid_discord_ids(self) -> None:
        self.assertEqual(parse_snowflake("123456789012345678"), 123456789012345678)

    def test_snowflake_parser_rejects_non_ascii_and_out_of_range_ids(self) -> None:
        for value in ("²", "１２３", "0", "9223372036854775808", "1" * 20):
            with self.subTest(value=value):
                self.assertIsNone(parse_snowflake(value))

    def test_message_edit_is_detected_without_message_content_intent(self) -> None:
        before = SimpleNamespace(content="", edited_at=None)
        after = SimpleNamespace(
            content="",
            edited_at=datetime(2025, 1, 1, tzinfo=timezone.utc),
        )
        self.assertTrue(message_edit_has_changed(before, after))

    def test_message_edit_without_content_or_timestamp_change_is_ignored(self) -> None:
        timestamp = datetime(2025, 1, 1, tzinfo=timezone.utc)
        before = SimpleNamespace(content="", edited_at=timestamp)
        after = SimpleNamespace(content="", edited_at=timestamp)
        self.assertFalse(message_edit_has_changed(before, after))

    def test_giveaway_history_migration_runs_once(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(bot, "DATA_DIR", Path(directory)):
                bot.initialize_giveaway_database()
                database_path = bot.giveaway_database_path()
                with closing(sqlite3.connect(database_path)) as connection, connection:
                    due_plan = connection.execute(
                        """
                        EXPLAIN QUERY PLAN
                        SELECT giveaway_id FROM giveaways
                        WHERE status = 'active' AND ends_at <= ?
                        """,
                        (time.time(),),
                    ).fetchall()
                    pending_plan = connection.execute(
                        """
                        EXPLAIN QUERY PLAN
                        SELECT giveaway_id FROM giveaways
                        WHERE status = 'completed' AND announced_at IS NULL
                        """
                    ).fetchall()
                    self.assertIn(
                        "idx_giveaways_due",
                        " ".join(str(row[3]) for row in due_plan),
                    )
                    self.assertIn(
                        "idx_giveaways_unannounced",
                        " ".join(str(row[3]) for row in pending_plan),
                    )
                    connection.execute(
                        """
                        INSERT INTO giveaways (
                            giveaway_id, guild_id, channel_id, prize,
                            winner_count, ends_at, status, winners_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            "legacy",
                            1,
                            2,
                            "test",
                            1,
                            0,
                            "completed",
                            json.dumps([123]),
                        ),
                    )
                    connection.execute("PRAGMA user_version = 0")

                bot.initialize_giveaway_database()
                with closing(sqlite3.connect(database_path)) as connection, connection:
                    self.assertEqual(
                        connection.execute(
                            """
                            SELECT user_id FROM giveaway_winner_history
                            WHERE giveaway_id = 'legacy'
                            """
                        ).fetchall(),
                        [(123,)],
                    )
                    connection.execute(
                        "UPDATE giveaways SET winners_json = 'invalid' "
                        "WHERE giveaway_id = 'legacy'"
                    )

                bot.initialize_giveaway_database()
                with closing(sqlite3.connect(database_path)) as connection, connection:
                    self.assertEqual(
                        connection.execute(
                            "PRAGMA user_version"
                        ).fetchone()[0],
                        1,
                    )
                    self.assertEqual(
                        connection.execute(
                            """
                            SELECT user_id FROM giveaway_winner_history
                            WHERE giveaway_id = 'legacy'
                            """
                        ).fetchall(),
                        [(123,)],
                    )

    def test_say_is_restricted_and_help_uses_categories(self) -> None:
        class FakeResponse:
            sent: dict[str, object]

            async def send_message(self, **kwargs: object) -> None:
                self.sent = kwargs

        class FakeInteraction:
            def __init__(self) -> None:
                self.response = FakeResponse()

        async def verify_commands() -> None:
            with tempfile.TemporaryDirectory() as directory:
                with (
                    patch.object(bot, "DATA_DIR", Path(directory)),
                    patch.object(bot, "LOG_DIR", Path(directory) / "logs"),
                    patch.object(bot, "get_logger", return_value=Mock()),
                ):
                    client = bot.create_bot()
                try:
                    say = client.tree.get_command("say")
                    self.assertIsNotNone(say)
                    self.assertTrue(say.default_permissions.manage_messages)
                    self.assertTrue(say.checks)

                    interaction = FakeInteraction()
                    help_command = client.tree.get_command("help")
                    self.assertIsNotNone(help_command)
                    await help_command.callback(interaction)
                    view = interaction.response.sent["view"]
                    select = view.children[0]
                    self.assertEqual(
                        [option.label for option in select.options],
                        [
                            "常用指令",
                            "管理與防護",
                            "RPG 遊戲",
                            "RPG 管理",
                            "社群功能",
                        ],
                    )
                finally:
                    await client.close()

        asyncio.run(verify_commands())

    def test_single_bot_registers_integrated_commands_without_admin_collision(self) -> None:
        async def verify_commands() -> None:
            with tempfile.TemporaryDirectory() as directory:
                with (
                    patch.object(bot, "DATA_DIR", Path(directory)),
                    patch.object(bot, "LOG_DIR", Path(directory) / "logs"),
                    patch.object(bot, "get_logger", return_value=Mock()),
                ):
                    bot.initialize_giveaway_database()
                    with closing(
                        sqlite3.connect(bot.giveaway_database_path())
                    ) as connection, connection:
                        connection.executemany(
                            """
                            INSERT INTO giveaways (
                                giveaway_id, guild_id, channel_id, message_id,
                                prize, winner_count, ends_at, status,
                                winners_json, announced_at
                            ) VALUES (?, 1, 2, ?, ?, 1, 1, ?, ?, ?)
                            """,
                            [
                                (
                                    "a" * 32,
                                    111,
                                    "active",
                                    "active",
                                    "[]",
                                    None,
                                ),
                                (
                                    "b" * 32,
                                    222,
                                    "completed",
                                    "completed",
                                    "[123]",
                                    1,
                                ),
                            ],
                        )
                    client = bot.create_bot()
                try:
                    names = {command.name for command in client.tree.get_commands()}
                    self.assertTrue(
                        {
                            "admin",
                            "giveaway",
                            "invites",
                            "log",
                            "mod",
                            "rpg",
                            "rpg-admin",
                            "ticket",
                            "welcome",
                        }
                        <= names
                    )
                    self.assertNotIn("webhooklog", names)
                    giveaway = client.tree.get_command("giveaway")
                    self.assertIsNotNone(giveaway)
                    self.assertEqual(
                        {command.name for command in giveaway.commands},
                        {"create", "list", "reroll"},
                    )
                    view_store = client._connection._view_store
                    active_custom_ids = {
                        key[1] for key in view_store._views[111]
                    }
                    result_custom_ids = {
                        key[1] for key in view_store._views[222]
                    }
                    self.assertIn(
                        f"giveaway:participants:{'a' * 32}",
                        active_custom_ids,
                    )
                    self.assertIn(
                        f"giveaway:reroll:{'b' * 32}",
                        result_custom_ids,
                    )
                    self.assertTrue(
                        {
                            "on_guild_emojis_update",
                            "on_guild_integrations_update",
                            "on_guild_stickers_update",
                            "on_guild_update",
                            "on_member_join",
                            "on_webhooks_update",
                        }
                        <= set(client.extra_events)
                    )
                finally:
                    await client.close()

        asyncio.run(verify_commands())

    def test_command_logging_records_path_without_arguments(self) -> None:
        async def verify_logging() -> None:
            logger = Mock()
            with tempfile.TemporaryDirectory() as directory:
                with (
                    patch.object(bot, "DATA_DIR", Path(directory)),
                    patch.object(bot, "LOG_DIR", Path(directory) / "logs"),
                    patch.object(bot, "get_logger", return_value=logger),
                ):
                    client = bot.create_bot()
                try:
                    interaction = SimpleNamespace(
                        type=bot.discord.InteractionType.application_command,
                        data={
                            "name": "ticket",
                            "options": [
                                {
                                    "type": 1,
                                    "name": "setup",
                                    "options": [
                                        {
                                            "type": 3,
                                            "name": "staff_role",
                                            "value": "private-value",
                                        }
                                    ],
                                }
                            ],
                        },
                        guild=SimpleNamespace(name="Test Guild"),
                        guild_id=123,
                        channel=SimpleNamespace(id=456),
                        user=SimpleNamespace(
                            id=789,
                            mention="<@789>",
                        ),
                    )
                    self.assertTrue(
                        await client.tree.interaction_check(interaction)
                    )
                    await asyncio.sleep(0)
                    log_call = next(
                        call
                        for call in logger.info.call_args_list
                        if call.args
                        and call.args[0] == (
                            "Application command used command=%s user=%s "
                            "user_id=%s guild=%s guild_id=%s channel_id=%s"
                        )
                    )
                    self.assertIn("ticket setup", str(log_call))
                    self.assertNotIn("private-value", str(log_call))
                finally:
                    await client.close()

        asyncio.run(verify_logging())

    def test_legacy_files_migrate_to_single_bot_layout(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data_directory = root / "data"
            log_directory = root / "logs"
            (data_directory / "bot1").mkdir(parents=True)
            (data_directory / "bot2").mkdir()
            (data_directory / "bot3").mkdir()
            (data_directory / "bot1" / "webhook_config.json").write_text(
                json.dumps({"guild": "https://example.test/one"}),
                encoding="utf-8",
            )
            (data_directory / "bot3" / "webhook_config.json").write_text(
                json.dumps({"guild": "https://example.test/three"}),
                encoding="utf-8",
            )
            (data_directory / "bot2" / "rpg.sqlite3").write_bytes(b"rpg-data")
            log_directory.mkdir()
            (log_directory / "bot1.log").write_text("old log", encoding="utf-8")

            with (
                patch.object(bot, "DATA_DIR", data_directory),
                patch.object(bot, "LOG_DIR", log_directory),
            ):
                bot.migrate_legacy_layout(Mock())
                self.assertEqual(
                    bot.load_webhooks(),
                    {"guild": "https://example.test/three"},
                )
                self.assertEqual(
                    bot.rpg_database_path().read_bytes(),
                    b"rpg-data",
                )
                self.assertFalse((data_directory / "bot1").exists())
                self.assertFalse((data_directory / "bot2").exists())
                self.assertFalse((data_directory / "bot3").exists())
                self.assertTrue(
                    (data_directory / "bot" / "archive").is_dir()
                )
                self.assertTrue(
                    (log_directory / "archive" / "legacy-management.log").exists()
                )


class ReactionParticipationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self._original_data_dir = bot.DATA_DIR
        bot.DATA_DIR = Path(self.temporary_directory.name)
        self.database_path = bot.giveaway_database_path()
        bot.initialize_giveaway_database()
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute(
                "INSERT INTO giveaways (giveaway_id, guild_id, channel_id, message_id, prize, winner_count, ends_at, status) VALUES (?, 1, 2, ?, 'p', 1, ?, 'active')",
                ("g1", 999, time.time() + 3600),
            )

    def tearDown(self) -> None:
        bot.DATA_DIR = self._original_data_dir
        self.temporary_directory.cleanup()

    def test_find_giveaway_by_message_returns_id(self) -> None:
        self.assertEqual(
            bot.find_giveaway_by_message(self.database_path, 999), "g1"
        )

    def test_find_giveaway_by_message_returns_none_for_unknown(self) -> None:
        self.assertIsNone(
            bot.find_giveaway_by_message(self.database_path, 12345)
        )

    def test_toggle_reaction_participation_joins_and_leaves(self) -> None:
        self.assertEqual(
            bot.toggle_reaction_participation(self.database_path, "g1", 42, True),
            "joined",
        )
        self.assertEqual(
            bot.toggle_reaction_participation(self.database_path, "g1", 42, True),
            "already_joined",
        )
        self.assertEqual(
            bot.toggle_reaction_participation(self.database_path, "g1", 42, False),
            "left",
        )
        self.assertEqual(
            bot.toggle_reaction_participation(self.database_path, "g1", 42, False),
            "not_participant",
        )

    def test_toggle_reaction_participation_closed_giveaway(self) -> None:
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute(
                "UPDATE giveaways SET ends_at = ? WHERE giveaway_id = ?",
                (time.time() - 10, "g1"),
            )
        self.assertEqual(
            bot.toggle_reaction_participation(self.database_path, "g1", 7, True),
            "closed",
        )


if __name__ == "__main__":
    unittest.main()
