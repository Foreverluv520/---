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
                bot.initialize_bot3_database()
                database_path = bot.bot3_database_path()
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

                bot.initialize_bot3_database()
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

                bot.initialize_bot3_database()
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
            with (
                patch.object(bot, "get_logger", return_value=Mock()),
                patch.object(bot, "load_webhooks", return_value={}),
                patch.object(bot, "load_channel_config", return_value={}),
                patch.object(bot, "initialize_bot3_database"),
                patch.object(bot, "register_bot3_features"),
            ):
                client = bot.create_bot(3)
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
                    ["常用指令", "社群功能"],
                )
            finally:
                await client.close()

        asyncio.run(verify_commands())


if __name__ == "__main__":
    unittest.main()
