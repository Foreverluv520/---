import asyncio
import logging
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import bot
from community_features import (
    apply_invite_snapshot,
    initialize_community_database,
)


class InviteSnapshotTests(unittest.TestCase):
    def test_baseline_and_new_invite_uses_are_counted_once(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "community.sqlite3"
            initialize_community_database(database_path)
            with closing(sqlite3.connect(database_path)) as connection, connection:
                self.assertIsNone(
                    apply_invite_snapshot(
                        connection,
                        guild_id=1,
                        snapshot=[
                            ("existing-code", 4, 10),
                            ("vanity-code", 8, None),
                        ],
                    )
                )
                self.assertIsNone(
                    apply_invite_snapshot(
                        connection,
                        guild_id=1,
                        snapshot=[
                            ("existing-code", 4, 10),
                            ("vanity-code", 8, None),
                        ],
                    )
                )
                self.assertEqual(
                    connection.execute(
                        "SELECT regular FROM invite_stats WHERE guild_id = 1 "
                        "AND inviter_id = 10"
                    ).fetchone(),
                    (4,),
                )
                self.assertEqual(
                    apply_invite_snapshot(
                        connection,
                        guild_id=1,
                        snapshot=[
                            ("existing-code", 5, 10),
                            ("vanity-code", 8, None),
                        ],
                        member_id=20,
                    ),
                    (10, "existing-code"),
                )
                self.assertEqual(
                    connection.execute(
                        "SELECT inviter_id, invite_code FROM invited_members "
                        "WHERE guild_id = 1 AND member_id = 20"
                    ).fetchone(),
                    (10, "existing-code"),
                )
                self.assertEqual(
                    connection.execute(
                        "SELECT regular FROM invite_stats WHERE guild_id = 1 "
                        "AND inviter_id = 10"
                    ).fetchone(),
                    (5,),
                )

    def test_ticket_database_allows_only_one_active_ticket_per_member(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "community.sqlite3"
            initialize_community_database(database_path)
            with closing(sqlite3.connect(database_path)) as connection, connection:
                connection.execute(
                    """
                    INSERT INTO tickets (guild_id, user_id, status, created_at)
                    VALUES (1, 10, 'open', 1)
                    """
                )
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(
                        """
                        INSERT INTO tickets (guild_id, user_id, status, created_at)
                        VALUES (1, 10, 'creating', 2)
                        """
                    )
                connection.execute(
                    """
                    INSERT INTO tickets (guild_id, user_id, status, created_at)
                    VALUES (2, 10, 'open', 3)
                    """
                )


class PresenceConfigTests(unittest.TestCase):
    def test_presence_settings_persist_and_invalid_state_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(bot, "DATA_DIR", Path(directory)):
                expected = {"status": "invisible", "activity": "Support"}
                bot.save_presence_config(expected)
                self.assertEqual(bot.load_presence_config(), expected)

                path = bot.presence_config_path()
                path.write_text('{"status": [], "activity": null}', encoding="utf-8")
                with self.assertRaises(RuntimeError):
                    bot.load_presence_config()


class CommunityCommandTests(unittest.TestCase):
    def test_single_bot_registers_ticket_and_invite_commands(self) -> None:
        async def verify_commands() -> None:
            with tempfile.TemporaryDirectory() as directory:
                with (
                    patch.object(bot, "DATA_DIR", Path(directory)),
                    patch.object(bot, "LOG_DIR", Path(directory) / "logs"),
                    patch.object(
                        bot,
                        "get_logger",
                        return_value=logging.getLogger("community-test"),
                    ),
                ):
                    client = bot.create_bot()
                    try:
                        names = {command.name for command in client.tree.get_commands()}
                        self.assertTrue({"status", "ticket", "invites"} <= names)
                        status = client.tree.get_command("status")
                        self.assertIsNotNone(status)
                        self.assertTrue(status.checks)
                        ticket = client.tree.get_command("ticket")
                        invites = client.tree.get_command("invites")
                        self.assertIsNotNone(ticket)
                        self.assertIsNotNone(invites)
                        self.assertEqual(
                            {command.name for command in ticket.commands},
                            {"setup", "panel"},
                        )
                        self.assertEqual(
                            {command.name for command in invites.commands},
                            {"check", "bonus", "fake", "left", "regular", "leaderboard"},
                        )
                    finally:
                        await client.close()

        asyncio.run(verify_commands())


if __name__ == "__main__":
    unittest.main()
