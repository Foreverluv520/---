import unittest

from bot import select_reroll_winners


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


if __name__ == "__main__":
    unittest.main()
