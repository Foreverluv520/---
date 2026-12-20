import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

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


if __name__ == "__main__":
    unittest.main()
