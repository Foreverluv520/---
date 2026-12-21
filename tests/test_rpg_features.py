import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from rpg_features import (
    CLASS_NAMES,
    GEAR_SLOTS,
    adjust_player,
    create_character,
    enchant_item,
    gear_catalog,
    grant_hidden_class,
    hidden_class_exists,
    initialize_rpg_database,
    promote_character,
    rename_player,
    reset_player,
    resolve_duel,
    revoke_hidden_class,
    run_activity,
    set_guild_config,
    xp_to_next_level,
)


class RPGFeatureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temporary_directory.name) / "rpg.sqlite3"
        initialize_rpg_database(self.database_path)

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_experience_curve_and_level_cap(self) -> None:
        self.assertEqual(xp_to_next_level(1), 100)
        self.assertEqual(xp_to_next_level(2), 110)
        self.assertEqual(xp_to_next_level(99), 1080)
        self.assertEqual(xp_to_next_level(100), 0)

    def test_catalog_has_ten_items_per_each_of_thirteen_slots(self) -> None:
        catalog = gear_catalog()
        self.assertEqual(len(CLASS_NAMES), 10)
        self.assertEqual(len(GEAR_SLOTS), 13)
        self.assertEqual(len(catalog), 130)
        self.assertEqual(len({item["item_id"] for item in catalog}), 130)
        for slot in GEAR_SLOTS:
            self.assertEqual(
                sum(item["slot"] == slot for item in catalog),
                10,
            )

    def test_global_character_is_unique_and_admin_values_are_bounded(self) -> None:
        self.assertIn("建立完成", create_character(
            self.database_path,
            123,
            "Hero",
            "warrior",
        ))
        self.assertIn("已經有", create_character(
            self.database_path,
            123,
            "Second",
            "mage",
        ))
        self.assertIn("已調整", adjust_player(self.database_path, 123, 100, 5, 500))
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            row = connection.execute(
                "SELECT level, xp, gold FROM rpg_players WHERE user_id = 123"
            ).fetchone()
        self.assertEqual(row, (100, 0, 500))

    def test_enchantment_requires_level_fifty_and_spends_gold(self) -> None:
        create_character(self.database_path, 456, "Enchant", "mage")
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute(
                """
                UPDATE rpg_players SET level = 50, gold = 1000
                WHERE user_id = 456
                """
            )
            connection.execute(
                """
                INSERT INTO rpg_inventory (user_id, item_id, quantity)
                VALUES (456, 'weapon:1', 1)
                """
            )
            connection.execute(
                """
                INSERT INTO rpg_equipment (user_id, slot, item_id)
                VALUES (456, 'weapon', 'weapon:1')
                """
            )
        self.assertIn("附魔成功", enchant_item(
            self.database_path,
            456,
            "weapon",
            1,
        ))
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            row = connection.execute(
                """
                SELECT p.gold, i.enchant_level
                FROM rpg_players p JOIN rpg_inventory i USING (user_id)
                WHERE p.user_id = 456
                """
            ).fetchone()
        self.assertEqual(row, (900, 1))

    def test_adventure_cooldown_and_server_settings(self) -> None:
        create_character(self.database_path, 789, "Cooldown", "archer")
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute(
                """
                UPDATE rpg_players SET next_adventure_at = 4102444800
                WHERE user_id = 789
                """
            )
        result = run_activity(self.database_path, 42, 789, "adventure")
        self.assertEqual(result["status"], "cooldown")
        set_guild_config(self.database_path, 42, 2.0, 1.5, 3)
        with closing(sqlite3.connect(self.database_path)) as connection:
            settings = connection.execute(
                """
                SELECT xp_rate, gold_rate, monster_offset
                FROM rpg_guild_settings WHERE guild_id = 42
                """
            ).fetchone()
        self.assertEqual(settings, (2.0, 1.5, 3))

    def test_server_settings_include_monster_cooldown(self) -> None:
        create_character(self.database_path, 789, "Cooldown", "archer")
        set_guild_config(
            self.database_path, 42, 2.0, 1.5, 3, monster_cooldown_minutes=60
        )
        with closing(sqlite3.connect(self.database_path)) as connection:
            settings = connection.execute(
                """
                SELECT xp_rate, gold_rate, monster_offset,
                       monster_cooldown_minutes
                FROM rpg_guild_settings WHERE guild_id = 42
                """
            ).fetchone()
        self.assertEqual(settings, (2.0, 1.5, 3, 60))

    def test_run_activity_returns_battle_turns(self) -> None:
        create_character(self.database_path, 790, "Battler", "warrior")
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute(
                "UPDATE rpg_players SET level = 50 WHERE user_id = 790"
            )
        set_guild_config(
            self.database_path, 42, 1.0, 1.0, 0, monster_cooldown_minutes=0
        )
        result = run_activity(self.database_path, 42, 790, "adventure")
        self.assertIn("turns", result)
        self.assertGreater(len(result["turns"]), 0)
        self.assertIn(result["status"], {"won", "lost"})

    def test_promotions_unlock_every_ten_levels_through_level_one_hundred(self) -> None:
        create_character(self.database_path, 321, "Promoter", "knight")
        self.assertIn("需達 10 級", promote_character(
            self.database_path,
            321,
            "knight:1",
        ))
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute(
                "UPDATE rpg_players SET level = 100 WHERE user_id = 321"
            )
        for index in range(1, 11):
            self.assertIn("轉職成功", promote_character(
                self.database_path,
                321,
                f"knight:{index}",
            ))
        with closing(sqlite3.connect(self.database_path)) as connection:
            class_id, promotions_json = connection.execute(
                """
                SELECT class_id, promotions_json
                FROM rpg_players WHERE user_id = 321
                """
            ).fetchone()
        promotions = json.loads(promotions_json)
        self.assertEqual(class_id, "knight")
        self.assertEqual(len(promotions), 10)
        self.assertEqual(
            set(promotions),
            {f"knight:{index}" for index in range(1, 11)},
        )

    def test_pvp_resolution_applies_cooldown_to_both_players(self) -> None:
        create_character(self.database_path, 654, "Duel One", "warrior")
        create_character(self.database_path, 655, "Duel Two", "assassin")
        outcome = resolve_duel(self.database_path, 654, 655)
        self.assertIn("戰勝", outcome)
        self.assertIn("落敗", outcome)
        self.assertIn(
            "冷卻",
            resolve_duel(self.database_path, 654, 655),
        )

    def test_legacy_characters_are_migrated_to_global_players(self) -> None:
        legacy_path = Path(self.temporary_directory.name) / "legacy.sqlite3"
        with closing(sqlite3.connect(legacy_path)) as connection, connection:
            connection.execute(
                """
                CREATE TABLE characters (
                    guild_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    character_name TEXT NOT NULL,
                    level INTEGER NOT NULL,
                    xp INTEGER NOT NULL,
                    gold INTEGER NOT NULL,
                    next_adventure_at REAL NOT NULL,
                    PRIMARY KEY (guild_id, user_id)
                )
                """
            )
            connection.executemany(
                """
                INSERT INTO characters VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (1, 900, "Older", 10, 5, 20, 0),
                    (2, 900, "Best", 20, 15, 100, 0),
                    (1, 901, "Curve", 2, 150, 10, 0),
                ],
            )
        initialize_rpg_database(legacy_path)
        with closing(sqlite3.connect(legacy_path)) as connection:
            migrated = connection.execute(
                """
                SELECT character_name, level, xp, gold
                FROM rpg_players WHERE user_id = 900
                """
            ).fetchone()
            normalized = connection.execute(
                "SELECT level, xp FROM rpg_players WHERE user_id = 901"
            ).fetchone()
        self.assertEqual(migrated, ("Best", 20, 15, 100))
        self.assertEqual(normalized, (3, 40))

    def test_reset_player_clears_progress(self) -> None:
        create_character(self.database_path, 900, "ToReset", "warrior")
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute(
                "UPDATE rpg_players SET level = 50, gold = 999 WHERE user_id = 900"
            )
        self.assertIn("帳號已重製", reset_player(self.database_path, 900))
        with closing(sqlite3.connect(self.database_path)) as connection:
            row = connection.execute(
                "SELECT class_id, level, xp, gold, promotions_json FROM rpg_players WHERE user_id = 900"
            ).fetchone()
            grant_count = connection.execute(
                "SELECT COUNT(*) FROM rpg_hidden_grants WHERE user_id = 900"
            ).fetchone()[0]
        self.assertEqual(row, ("warrior", 1, 0, 0, "[]"))
        self.assertEqual(grant_count, 0)

    def test_rename_player_changes_name(self) -> None:
        create_character(self.database_path, 901, "OldName", "mage")
        self.assertIn("已改為", rename_player(self.database_path, 901, "NewName"))
        with closing(sqlite3.connect(self.database_path)) as connection:
            name = connection.execute(
                "SELECT character_name FROM rpg_players WHERE user_id = 901"
            ).fetchone()[0]
        self.assertEqual(name, "NewName")

    def test_grant_and_revoke_hidden_class(self) -> None:
        create_character(self.database_path, 902, "HiddenTest", "warrior")
        self.assertIn("已授予", grant_hidden_class(self.database_path, 902, "void_reaver"))
        self.assertTrue(hidden_class_exists("void_reaver"))
        with closing(sqlite3.connect(self.database_path)) as connection:
            row = connection.execute(
                "SELECT class_id FROM rpg_players WHERE user_id = 902"
            ).fetchone()
            granted = connection.execute(
                "SELECT 1 FROM rpg_hidden_grants WHERE user_id = 902 AND class_id = 'void_reaver'"
            ).fetchone()
        self.assertEqual(row[0], "void_reaver")
        self.assertIsNotNone(granted)
        self.assertIn("已撤回", revoke_hidden_class(self.database_path, 902, "void_reaver"))
        with closing(sqlite3.connect(self.database_path)) as connection:
            row = connection.execute(
                "SELECT class_id FROM rpg_players WHERE user_id = 902"
            ).fetchone()
        self.assertEqual(row[0], "warrior")

    def test_forced_duel_halves_reward_and_no_loser_cooldown(self) -> None:
        create_character(self.database_path, 700, "Forcer", "warrior")
        create_character(self.database_path, 701, "Victim", "assassin")
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute(
                "UPDATE rpg_players SET level = 10 WHERE user_id IN (700, 701)"
            )
        forced = resolve_duel(self.database_path, 700, 701, forced=True)
        self.assertIn("單方對戰", forced)
        normal = resolve_duel(self.database_path, 700, 701, forced=False)
        self.assertIn("冷卻", normal)


class RPGCooldownTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temporary_directory.name) / "rpg.sqlite3"
        initialize_rpg_database(self.database_path)
        set_guild_config(
            self.database_path,
            1,
            1.0,
            1.0,
            0,
            dungeon_cooldown_minutes=120,
            pvp_cooldown_minutes=30,
        )

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_cooldowns_are_independent_and_persist(self) -> None:
        with closing(sqlite3.connect(self.database_path)) as connection:
            row = connection.execute(
                "SELECT dungeon_cooldown_minutes, pvp_cooldown_minutes FROM rpg_guild_settings WHERE guild_id = 1"
            ).fetchone()
        self.assertEqual(row, (120, 30))
        # 修改 PvP 不影響地城
        set_guild_config(
            self.database_path, 1, 1.0, 1.0, 0,
            dungeon_cooldown_minutes=120,
            pvp_cooldown_minutes=45,
        )
        with closing(sqlite3.connect(self.database_path)) as connection:
            row = connection.execute(
                "SELECT dungeon_cooldown_minutes, pvp_cooldown_minutes FROM rpg_guild_settings WHERE guild_id = 1"
            ).fetchone()
        self.assertEqual(row, (120, 45))

    def test_set_guild_config_validates_ranges(self) -> None:
        with self.assertRaises(ValueError):
            set_guild_config(
                self.database_path, 1, 1.0, 1.0, 0,
                dungeon_cooldown_minutes=2000,
            )
        with self.assertRaises(ValueError):
            set_guild_config(
                self.database_path, 1, 1.0, 1.0, 0,
                pvp_cooldown_minutes=-1,
            )


if __name__ == "__main__":
    unittest.main()
