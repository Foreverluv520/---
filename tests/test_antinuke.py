import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from antinuke import (
    _read_settings,
    _save_settings,
    has_security_sensitive_guild_change,
    initialize_antinuke_database,
)


class AntiNukeSettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temporary_directory.name) / "antinuke.sqlite3"
        initialize_antinuke_database(self.database_path)

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_default_is_enabled_with_three_actions_in_ten_seconds(self) -> None:
        self.assertEqual(_read_settings(self.database_path, 123), (True, 3, 10))

    def test_admin_settings_persist_and_validate_limits(self) -> None:
        _save_settings(self.database_path, 123, False, 5, 20)
        self.assertEqual(_read_settings(self.database_path, 123), (False, 5, 20))
        with self.assertRaises(ValueError):
            _save_settings(self.database_path, 123, True, 1, 10)
        with self.assertRaises(ValueError):
            _save_settings(self.database_path, 123, True, 3, 61)

        with closing(sqlite3.connect(self.database_path)) as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM antinuke_settings"
            ).fetchone()[0]
        self.assertEqual(count, 1)

    def test_security_sensitive_guild_settings_changes_are_detected(self) -> None:
        before = SimpleNamespace(
            verification_level=1,
            explicit_content_filter=1,
            mfa_level=0,
            system_channel_id=10,
            rules_channel_id=11,
            public_updates_channel_id=12,
        )
        after = SimpleNamespace(
            verification_level=2,
            explicit_content_filter=1,
            mfa_level=0,
            system_channel_id=10,
            rules_channel_id=11,
            public_updates_channel_id=12,
        )
        self.assertTrue(has_security_sensitive_guild_change(before, after))

        harmless_change = SimpleNamespace(
            verification_level=1,
            explicit_content_filter=1,
            mfa_level=0,
            system_channel_id=10,
            rules_channel_id=11,
            public_updates_channel_id=12,
            name="Renamed server",
        )
        self.assertFalse(
            has_security_sensitive_guild_change(before, harmless_change)
        )


if __name__ == "__main__":
    unittest.main()
