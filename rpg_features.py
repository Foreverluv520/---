import json
import logging
import random
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands


MAX_LEVEL = 100
CLASS_NAMES = {
    "warrior": "戰士",
    "mage": "法師",
    "archer": "弓箭手",
    "assassin": "刺客",
    "priest": "祭司",
    "knight": "騎士",
    "summoner": "召喚師",
    "monk": "武僧",
    "bard": "吟遊詩人",
    "alchemist": "鍊金術師",
}
CLASS_POWER = {
    "warrior": 1.15,
    "mage": 1.12,
    "archer": 1.1,
    "assassin": 1.2,
    "priest": 0.98,
    "knight": 1.08,
    "summoner": 1.05,
    "monk": 1.12,
    "bard": 1.0,
    "alchemist": 1.04,
}
CLASS_BRANCHES: dict[str, tuple[str, ...]] = {
    "warrior": (
        "狂戰士", "盾衛", "踏星", "血聖", "鎧獄",
        "破鎚", "凜銳", "永曜", "泰禍", "王座",
    ),
    "mage": (
        "魔導", "滅火", "冰封", "雷電", "幽影",
        "次元", "星環", "崩界", "靈魂", "終焉",
    ),
    "archer": (
        "射手", "毒矢", "迅箭", "旋風", "陷阱",
        "狙擊", "幻影", "群飛", "終端", "超音",
    ),
    "assassin": (
        "刺客", "毒刃", "幻舞", "暗影", "瞬殺",
        "背刺", "迷宮", "死神", "幽恨", "終結",
    ),
    "priest": (
        "祭司", "恢復", "光域", "護民", "祝福",
        "驅逐", "聖光", "信仰", "復活", "神裁",
    ),
    "knight": (
        "騎士", "守護", "突擊", "震撼", "戒律",
        "萬夫", "龍騎", "誓約", "王權", "不朽",
    ),
    "summoner": (
        "召喚", "精靈", "魔像", "祝福", "契約",
        "幽靈", "巨獸", "聖陣", "世界", "終焉",
    ),
    "monk": (
        "武僧", "鐵皮", "連擊", "龍掌", "泰山",
        "流星", "獨舞", "剛體", "佛心", "圓空",
    ),
    "bard": (
        "吟遊", "激勵", "幻聽", "戰歌", "舞蹈",
        "憑藉", "華麗", "交響", "狂喜", "終曲",
    ),
    "alchemist": (
        "鍊金", "藥劑", "火藥", "腐敗", "錬成",
        "複雜", "巨變", "災難", "創造", "終極",
    ),
}


def class_branches(class_id: str) -> tuple[str, ...]:
    """Return branch ids for a base class (branch id = class:index)."""
    names = CLASS_BRANCHES.get(class_id, ())
    return tuple(f"{class_id}:{index}" for index in range(1, len(names) + 1))


def branch_name(class_id: str, branch_id: str) -> str:
    names = CLASS_BRANCHES.get(class_id, ())
    try:
        index = int(branch_id.split(":")[-1]) - 1
    except ValueError:
        return branch_id
    if 0 <= index < len(names):
        return names[index]
    return branch_id


def branch_display(class_id: str, branch_id: str) -> str:
    return f"{branch_name(class_id, branch_id)}（{branch_id}）"


GEAR_SLOTS = {
    "weapon": "主手武器",
    "offhand": "副手",
    "head": "頭盔",
    "chest": "胸甲",
    "shoulders": "肩甲",
    "hands": "手套",
    "legs": "腿甲",
    "feet": "鞋子",
    "waist": "腰帶",
    "neck": "項鍊",
    "ring1": "戒指一",
    "ring2": "戒指二",
    "earrings": "耳環",
}
GEAR_MATERIALS = (
    "旅者",
    "青銅",
    "精鋼",
    "秘銀",
    "星鐵",
    "龍骨",
    "聖耀",
    "深淵",
    "神話",
    "創世",
)
MONSTERS = ("史萊姆", "森林狼", "骷髏兵", "洞穴巨蛛", "荒野魔像", "古代魔龍")

HIDDEN_CLASSES: dict[str, tuple[str, float]] = {
    "void_reaver": ("虛空奪者", 1.45),
    "shadow_duelist": ("暗影劍客", 1.4),
    "storm_archon": ("暴風巨帝", 1.35),
    "sun_soul": ("陽炎之靈", 1.3),
}

HIDDEN_CLASS_CODES: dict[str, tuple[str, str]] = {
    "void_reaver": ("void_knob", "擁有「虛空」NPC 擊殺 50 次"),
    "shadow_duelist": ("shadow_knob", "在 PvP 勝場累計 100 傷害"),
    "storm_archon": ("storm_knob", "完成 5 層地城"),
    "sun_soul": ("sun_knob", "累計 1000 金幣"),
}


def xp_to_next_level(level: int) -> int:
    if not 1 <= level < MAX_LEVEL:
        return 0
    return 90 + level * 10


def gear_catalog() -> tuple[dict[str, object], ...]:
    return tuple(
        {
            "item_id": f"{slot}:{tier}",
            "slot": slot,
            "tier": tier,
            "name": f"{GEAR_MATERIALS[tier - 1]}{label}",
        }
        for slot, label in GEAR_SLOTS.items()
        for tier in range(1, len(GEAR_MATERIALS) + 1)
    )


def get_gear(item_id: str) -> dict[str, object] | None:
    slot, separator, tier_text = item_id.partition(":")
    if not separator or slot not in GEAR_SLOTS or not tier_text.isdigit():
        return None
    tier = int(tier_text)
    if not 1 <= tier <= len(GEAR_MATERIALS):
        return None
    return {
        "item_id": item_id,
        "slot": slot,
        "tier": tier,
        "name": f"{GEAR_MATERIALS[tier - 1]}{GEAR_SLOTS[slot]}",
    }


def initialize_rpg_database(database_path: Path) -> None:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database_path)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS rpg_players (
                user_id INTEGER PRIMARY KEY,
                character_name TEXT NOT NULL,
                class_id TEXT NOT NULL,
                level INTEGER NOT NULL DEFAULT 1,
                xp INTEGER NOT NULL DEFAULT 0,
                gold INTEGER NOT NULL DEFAULT 0,
                promotions_json TEXT NOT NULL DEFAULT '[]',
                next_adventure_at REAL NOT NULL DEFAULT 0,
                next_dungeon_at REAL NOT NULL DEFAULT 0,
                next_pvp_at REAL NOT NULL DEFAULT 0
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS rpg_inventory (
                user_id INTEGER NOT NULL,
                item_id TEXT NOT NULL,
                quantity INTEGER NOT NULL DEFAULT 1,
                enchant_level INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, item_id)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS rpg_equipment (
                user_id INTEGER NOT NULL,
                slot TEXT NOT NULL,
                item_id TEXT NOT NULL,
                PRIMARY KEY (user_id, slot)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS rpg_guild_settings (
                guild_id INTEGER PRIMARY KEY,
                xp_rate REAL NOT NULL DEFAULT 1.0,
                gold_rate REAL NOT NULL DEFAULT 1.0,
                monster_offset INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        try:
            connection.execute(
                """
                ALTER TABLE rpg_guild_settings ADD COLUMN
                monster_cooldown_minutes INTEGER NOT NULL DEFAULT 30
                """
            )
        except sqlite3.OperationalError:
            pass
        for column, default in (
            ("monster_respawn_minutes", 60),
            ("dungeon_cooldown_minutes", 240),
            ("pvp_cooldown_minutes", 60),
        ):
            try:
                connection.execute(
                    f"""
                    ALTER TABLE rpg_guild_settings ADD COLUMN
                    {column} INTEGER NOT NULL DEFAULT {default}
                    """
                )
            except sqlite3.OperationalError:
                pass
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS rpg_hidden_grants (
                user_id INTEGER NOT NULL,
                class_id TEXT NOT NULL,
                granted_at REAL NOT NULL,
                PRIMARY KEY (user_id, class_id)
            )
            """
        )
        legacy_exists = connection.execute(
            """
            SELECT 1 FROM sqlite_master
            WHERE type = 'table' AND name = 'characters'
            """
        ).fetchone()
        if legacy_exists:
            legacy_rows = connection.execute(
                """
                SELECT user_id, character_name, level, xp, gold,
                       next_adventure_at
                FROM characters
                """
            ).fetchall()
            migrated_rows = []
            for user_id, name, level, xp, gold, next_adventure_at in legacy_rows:
                level, xp = _award_xp(
                    max(1, min(MAX_LEVEL, int(level))),
                    max(0, int(xp)),
                    0,
                )
                migrated_rows.append(
                    (user_id, name, level, xp, gold, next_adventure_at)
                )
            migrated_rows.sort(
                key=lambda row: (row[2], row[3], row[4]),
                reverse=True,
            )
            connection.executemany(
                """
                INSERT OR IGNORE INTO rpg_players (
                    user_id, character_name, class_id, level, xp, gold,
                    next_adventure_at
                ) VALUES (?, ?, 'warrior', ?, ?, ?, ?)
                """,
                migrated_rows,
            )


def _connect(database_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(database_path, timeout=10)


def _player(connection: sqlite3.Connection, user_id: int) -> tuple | None:
    return connection.execute(
        """
        SELECT character_name, class_id, level, xp, gold, promotions_json,
               next_adventure_at, next_dungeon_at, next_pvp_at
        FROM rpg_players WHERE user_id = ?
        """,
        (user_id,),
    ).fetchone()


def _award_xp(level: int, xp: int, amount: int) -> tuple[int, int]:
    xp += max(0, amount)
    while level < MAX_LEVEL and xp >= xp_to_next_level(level):
        xp -= xp_to_next_level(level)
        level += 1
    if level >= MAX_LEVEL:
        return MAX_LEVEL, 0
    return level, xp


def hidden_class_exists(class_id: str) -> bool:
    return class_id in HIDDEN_CLASSES


def grant_hidden_class(database_path: Path, user_id: int, class_id: str) -> str:
    if not hidden_class_exists(class_id):
        return "這個職業不是隱藏職業。"
    with closing(_connect(database_path)) as connection, connection:
        player = _player(connection, user_id)
        if player is None:
            return "該成員尚未建立 RPG 角色。"
        connection.execute(
            """
            INSERT INTO rpg_hidden_grants (user_id, class_id, granted_at)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id, class_id) DO UPDATE SET granted_at = ?
            """,
            (user_id, class_id, time.time(), time.time()),
        )
        connection.execute(
            "UPDATE rpg_players SET class_id = ? WHERE user_id = ?",
            (class_id, user_id),
        )
    return (
        f"已授予隱藏職業「{HIDDEN_CLASSES[class_id][0]}」"
        f"（原職業已替換）。"
    )


def revoke_hidden_class(database_path: Path, user_id: int, class_id: str) -> str:
    if not hidden_class_exists(class_id):
        return "這個職業不是隱藏職業。"
    with closing(_connect(database_path)) as connection, connection:
        connection.execute(
            "DELETE FROM rpg_hidden_grants WHERE user_id = ? AND class_id = ?",
            (user_id, class_id),
        )
        row = connection.execute(
            "SELECT class_id FROM rpg_players WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    if row is not None and row[0] == class_id:
        with closing(_connect(database_path)) as connection, connection:
            connection.execute(
                "UPDATE rpg_players SET class_id = 'warrior' WHERE user_id = ?",
                (user_id,),
            )
    return f"已撤回隱藏職業「{HIDDEN_CLASSES[class_id][0]}」。"


def _gear_bonus(connection: sqlite3.Connection, user_id: int) -> tuple[int, int]:
    bonus = 0
    defense = 0
    rows = connection.execute(
        """
        SELECT e.item_id, i.enchant_level
        FROM rpg_equipment e
        JOIN rpg_inventory i
          ON i.user_id = e.user_id AND i.item_id = e.item_id
        WHERE e.user_id = ?
        """,
        (user_id,),
    ).fetchall()
    for item_id, enchant_level in rows:
        gear = get_gear(item_id)
        if gear is None:
            continue
        tier = int(gear["tier"])
        bonus += tier * 4 + enchant_level * 3
        if gear["slot"] not in {"weapon", "offhand"}:
            defense += tier * 2 + enchant_level
    return bonus, defense


def _combat_stats(
    connection: sqlite3.Connection,
    user_id: int,
    player: tuple,
) -> tuple[int, int, int]:
    class_id, level = player[1], player[2]
    promotions = json.loads(player[5])
    equipment, defense = _gear_bonus(connection, user_id)
    if class_id in HIDDEN_CLASSES:
        multiplier = HIDDEN_CLASSES[class_id][1]
    else:
        multiplier = CLASS_POWER.get(class_id, 1.0)
    attack = int(
        (12 + level * 4 + equipment // 3 + len(promotions) * 2) * multiplier
    )
    health = 100 + level * 13 + equipment
    defense += level * 2 + len(promotions) * 2
    return max(1, attack), health, defense


def _combat_roll(attack: int, defense: int) -> tuple[int, str]:
    """Return (damage, kind). kind in {"miss", "hit", "crit"}."""
    roll = random.random()
    if roll < 0.08:
        return 0, "miss"
    if roll > 0.92:
        damage = int((attack + random.randint(0, max(1, attack // 2))) * 1.5)
        return max(1, damage - defense), "crit"
    damage = int(attack + random.randint(0, max(1, attack // 3))) - defense
    return max(1, damage), "hit"


def _battle(
    player_attack: int,
    player_health: int,
    player_defense: int,
    monster_level: int,
) -> dict[str, object]:
    monster_health = 45 + monster_level * 11
    monster_attack = 8 + monster_level * 4
    monster_defense = monster_level * 2
    turns: list[str] = []
    round_index = 0
    while round_index < 30:
        round_index += 1
        # Player turn
        dmg, kind = _combat_roll(player_attack, monster_defense)
        monster_health -= dmg
        if kind == "miss":
            turns.append(f"第 {round_index} 回合：你的攻擊落空了（缺卡！）。")
        elif kind == "crit":
            turns.append(
                f"第 {round_index} 回合：暴擊！對怪物造成 {dmg} 傷害。"
            )
        else:
            turns.append(f"第 {round_index} 回合：你對怪物造成 {dmg} 傷害。")
        if monster_health <= 0:
            turns.append("怪物被擊敗了！")
            return {"won": True, "turns": turns}
        # Monster turn
        mdmg, mkind = _combat_roll(monster_attack, player_defense)
        player_health -= mdmg
        if mkind == "miss":
            turns.append(f"怪物的攻擊落空了（缺卡！）。")
        elif mkind == "crit":
            turns.append(
                f"怪物暴擊！你受到 {mdmg} 傷害。（剩餘血量 {max(0, player_health)}）"
            )
        else:
            turns.append(
                f"怪物攻擊你，你受到 {mdmg} 傷害。（剩餘血量 {max(0, player_health)}）"
            )
        if player_health <= 0:
            turns.append("你倒下了，冒險失敗。")
            return {"won": False, "turns": turns}
    return {
        "won": player_health > 0,
        "turns": turns + ["戰鬥超過 30 回合尚未分出勝負。"],
    }


def _add_item(
    connection: sqlite3.Connection,
    user_id: int,
    item_id: str,
) -> None:
    connection.execute(
        """
        INSERT INTO rpg_inventory (user_id, item_id, quantity)
        VALUES (?, ?, 1)
        ON CONFLICT(user_id, item_id)
        DO UPDATE SET quantity = quantity + 1
        """,
        (user_id, item_id),
    )


def run_activity(
    database_path: Path,
    guild_id: int,
    user_id: int,
    activity: str,
) -> dict[str, object]:
    if activity not in {"adventure", "dungeon"}:
        raise ValueError("未知的冒險活動。")

    now = time.time()
    result: dict[str, object] = {}
    with closing(_connect(database_path)) as connection:
        connection.execute("BEGIN IMMEDIATE")
        player = _player(connection, user_id)
        if player is None:
            connection.rollback()
            return {"status": "no_character"}

        cooldown_index = 6 if activity == "adventure" else 7
        if player[cooldown_index] > now:
            connection.rollback()
            return {
                "status": "cooldown",
                "seconds": int(player[cooldown_index] - now),
            }

        connection.execute(
            """
            INSERT OR IGNORE INTO rpg_guild_settings (guild_id)
            VALUES (?)
            """,
            (guild_id,),
        )
        settings = connection.execute(
            """
            SELECT xp_rate, gold_rate, monster_offset,
                   monster_cooldown_minutes, monster_respawn_minutes,
                   dungeon_cooldown_minutes, pvp_cooldown_minutes
            FROM rpg_guild_settings WHERE guild_id = ?
            """,
            (guild_id,),
        ).fetchone()
        (
            xp_rate,
            gold_rate,
            monster_offset,
            monster_cooldown,
            monster_respawn,
            dungeon_cooldown,
            pvp_cooldown,
        ) = settings
        attack, health, defense = _combat_stats(connection, user_id, player)
        floors = 5 if activity == "dungeon" else 1
        cleared = 0
        battle_turns: list[str] = []
        xp_reward = 0
        gold_reward = 0
        loot: dict[str, object] | None = None
        max_monster = int(player[2])
        monster_name = random.choice(MONSTERS)

        if activity == "adventure":
            cooldown = max(0, int(monster_respawn)) * 60
        else:
            cooldown = max(0, int(dungeon_cooldown)) * 60

        for floor in range(1, floors + 1):
            monster_name = random.choice(MONSTERS)
            base_level = int(player[2]) + (4 if activity == "dungeon" else 0)
            monster_level = max(
                1,
                min(
                    MAX_LEVEL,
                    base_level + monster_offset + random.randint(-2, 2),
                ),
            )
            if activity == "dungeon" and floor == floors:
                monster_level = min(MAX_LEVEL, monster_level + 3)
            max_monster = max(max_monster, monster_level)
            battle_result = _battle(attack, health, defense, monster_level)
            battle_turns.extend(battle_result["turns"])
            if not battle_result["won"]:
                break
            cleared += 1
            multiplier = 1.0 if activity == "adventure" else 1.6
            xp_reward += int((30 + monster_level * 7) * xp_rate * multiplier)
            gold_reward += int((12 + monster_level * 4) * gold_rate * multiplier)

        won = cleared == floors
        next_adventure = player[6]
        next_dungeon = player[7]
        next_pvp = player[8]
        level = int(player[2])
        xp = int(player[3])
        gold = int(player[4])
        if won:
            level, xp = _award_xp(level, xp, xp_reward)
            gold += gold_reward
            drop_chance = 1.0 if activity == "dungeon" else 0.25
            if random.random() < drop_chance:
                tier = max(1, min(10, (max_monster + 9) // 10))
                slot = random.choice(tuple(GEAR_SLOTS))
                item_id = f"{slot}:{tier}"
                _add_item(connection, user_id, item_id)
                loot = get_gear(item_id)

        if activity == "adventure":
            next_adventure = now + cooldown
        else:
            next_dungeon = now + cooldown

        connection.execute(
            """
            UPDATE rpg_players
            SET level = ?, xp = ?, gold = ?, next_adventure_at = ?,
                next_dungeon_at = ?, next_pvp_at = ?
            WHERE user_id = ?
            """,
            (
                level,
                xp,
                gold,
                next_adventure,
                next_dungeon,
                next_pvp,
                user_id,
            ),
        )
        connection.commit()

    result.update(
        status="won" if won else "lost",
        cleared=cleared,
        floors=floors,
        monster=monster_name,
        monster_level=max_monster,
        xp=xp_reward if won else 0,
        gold=gold_reward if won else 0,
        level=level,
        current_xp=xp,
        next_xp=xp_to_next_level(level),
        loot=loot,
        activity=activity,
        turns=battle_turns,
    )
    return result


def inventory_for_slot(
    database_path: Path,
    user_id: int,
    slot: str,
) -> list[tuple[str, int, int]]:
    with closing(_connect(database_path)) as connection:
        rows = connection.execute(
            """
            SELECT item_id, quantity, enchant_level
            FROM rpg_inventory WHERE user_id = ?
            ORDER BY item_id
            """,
            (user_id,),
        ).fetchall()
    return [
        row
        for row in rows
        if (gear := get_gear(row[0])) is not None and gear["slot"] == slot
    ]


def equipped_items(
    database_path: Path,
    user_id: int,
) -> dict[str, tuple[str, int]]:
    with closing(_connect(database_path)) as connection:
        rows = connection.execute(
            """
            SELECT e.slot, e.item_id, i.enchant_level
            FROM rpg_equipment e
            JOIN rpg_inventory i
              ON i.user_id = e.user_id AND i.item_id = e.item_id
            WHERE e.user_id = ?
            """,
            (user_id,),
        ).fetchall()
    return {slot: (item_id, enchant_level) for slot, item_id, enchant_level in rows}


def equip_item(
    database_path: Path,
    user_id: int,
    item_id: str,
) -> str:
    gear = get_gear(item_id)
    if gear is None:
        return "找不到這件裝備。"
    with closing(_connect(database_path)) as connection, connection:
        owned = connection.execute(
            "SELECT quantity FROM rpg_inventory WHERE user_id = ? AND item_id = ?",
            (user_id, item_id),
        ).fetchone()
        if owned is None or owned[0] < 1:
            return "背包中沒有這件裝備。"
        connection.execute(
            """
            INSERT INTO rpg_equipment (user_id, slot, item_id)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id, slot)
            DO UPDATE SET item_id = excluded.item_id
            """,
            (user_id, gear["slot"], item_id),
        )
    return f"已裝備「{gear['name']}」。"


def enchant_item(
    database_path: Path,
    user_id: int,
    slot: str,
    amount: int,
) -> str:
    if slot not in GEAR_SLOTS or not 1 <= amount <= 10:
        return "附魔設定無效。"
    with closing(_connect(database_path)) as connection:
        connection.execute("BEGIN IMMEDIATE")
        player = _player(connection, user_id)
        if player is None:
            connection.rollback()
            return "請先建立角色。"
        if player[2] < 50:
            connection.rollback()
            return "角色需達 50 級才能附魔。"
        equipped = connection.execute(
            """
            SELECT e.item_id, i.enchant_level
            FROM rpg_equipment e
            JOIN rpg_inventory i
              ON i.user_id = e.user_id AND i.item_id = e.item_id
            WHERE e.user_id = ? AND e.slot = ?
            """,
            (user_id, slot),
        ).fetchone()
        if equipped is None:
            connection.rollback()
            return "這個部位尚未裝備物品。"
        current = int(equipped[1])
        if current + amount > 10:
            connection.rollback()
            return f"附魔上限為 +10，目前為 +{current}。"
        cost = sum((current + step) * 100 for step in range(1, amount + 1))
        if player[4] < cost:
            connection.rollback()
            return f"金幣不足，需要 {cost} 金幣。"
        connection.execute(
            """
            UPDATE rpg_inventory SET enchant_level = enchant_level + ?
            WHERE user_id = ? AND item_id = ?
            """,
            (amount, user_id, equipped[0]),
        )
        connection.execute(
            "UPDATE rpg_players SET gold = gold - ? WHERE user_id = ?",
            (cost, user_id),
        )
        connection.commit()
    return f"附魔成功：+{current} → +{current + amount}，花費 {cost} 金幣。"


def promote_character(
    database_path: Path,
    user_id: int,
    branch_id: str,
) -> str:
    with closing(_connect(database_path)) as connection, connection:
        player = _player(connection, user_id)
        if player is None:
            return "請先建立角色。"
        class_id = player[1]
        if branch_id not in class_branches(class_id):
            return "分支選擇無效。"
        promotions = json.loads(player[5])
        if branch_id in promotions:
            return "已選擇此分支。"
        next_tier = len(promotions) + 1
        required_level = next_tier * 10
        if next_tier > 10 or player[2] < required_level:
            return f"需達 {required_level} 級才能進行下一次轉職。"
        promotions.append(branch_id)
        connection.execute(
            """
            UPDATE rpg_players
            SET promotions_json = ?
            WHERE user_id = ?
            """,
            (json.dumps(promotions), user_id),
        )
    return (
        f"轉職成功：第 {next_tier} 階，"
        f"現在是「{CLASS_NAMES.get(class_id, class_id)}」的"
        f"「{branch_name(class_id, branch_id)}」。"
    )


def create_character(
    database_path: Path,
    user_id: int,
    name: str,
    class_id: str,
) -> str:
    name = name.strip()
    if not 2 <= len(name) <= 24:
        return "角色名稱需為 2 到 24 個字元。"
    if class_id not in CLASS_NAMES:
        return "職業選擇無效。"
    with closing(_connect(database_path)) as connection, connection:
        try:
            connection.execute(
                """
                INSERT INTO rpg_players (user_id, character_name, class_id)
                VALUES (?, ?, ?)
                """,
                (user_id, name, class_id),
            )
        except sqlite3.IntegrityError:
            return "你已經有一名跨伺服器共用的角色。"
    return f"角色「{name}」建立完成，職業為{CLASS_NAMES[class_id]}。"


def _guild_config(connection: sqlite3.Connection, guild_id: int) -> tuple:
    connection.execute(
        "INSERT OR IGNORE INTO rpg_guild_settings (guild_id) VALUES (?)",
        (guild_id,),
    )
    return connection.execute(
        """
        SELECT xp_rate, gold_rate, monster_offset,
               monster_cooldown_minutes,
               monster_respawn_minutes, dungeon_cooldown_minutes,
               pvp_cooldown_minutes
        FROM rpg_guild_settings WHERE guild_id = ?
        """,
        (guild_id,),
    ).fetchone()


def set_guild_config(
    database_path: Path,
    guild_id: int,
    xp_rate: float,
    gold_rate: float,
    monster_offset: int,
    monster_cooldown_minutes: int = 30,
    monster_respawn_minutes: int = 60,
    dungeon_cooldown_minutes: int = 240,
    pvp_cooldown_minutes: int = 60,
) -> None:
    if not 0.25 <= xp_rate <= 5 or not 0.25 <= gold_rate <= 5:
        raise ValueError("經驗與金幣倍率需介於 0.25 到 5。")
    if not -10 <= monster_offset <= 10:
        raise ValueError("怪物等級調整需介於 -10 到 10。")
    if not 0 <= monster_cooldown_minutes <= 1440:
        raise ValueError("怪物出生冷卻需介於 0 到 1440 分鐘。")
    for name, value in (
        ("monster_respawn_minutes", monster_respawn_minutes),
        ("dungeon_cooldown_minutes", dungeon_cooldown_minutes),
        ("pvp_cooldown_minutes", pvp_cooldown_minutes),
    ):
        if not 0 <= value <= 1440:
            raise ValueError(f"{name} 需介於 0 到 1440 分鐘。")
    with closing(_connect(database_path)) as connection, connection:
        connection.execute(
            """
            INSERT INTO rpg_guild_settings (
                guild_id, xp_rate, gold_rate, monster_offset,
                monster_cooldown_minutes, monster_respawn_minutes,
                dungeon_cooldown_minutes, pvp_cooldown_minutes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                xp_rate = excluded.xp_rate,
                gold_rate = excluded.gold_rate,
                monster_offset = excluded.monster_offset,
                monster_cooldown_minutes = excluded.monster_cooldown_minutes,
                monster_respawn_minutes = excluded.monster_respawn_minutes,
                dungeon_cooldown_minutes = excluded.dungeon_cooldown_minutes,
                pvp_cooldown_minutes = excluded.pvp_cooldown_minutes
            """,
            (guild_id, xp_rate, gold_rate, monster_offset,
             monster_cooldown_minutes, monster_respawn_minutes,
             dungeon_cooldown_minutes, pvp_cooldown_minutes),
        )


def adjust_player(
    database_path: Path,
    user_id: int,
    level: int | None,
    xp: int | None,
    gold: int | None,
) -> str:
    if level is not None and not 1 <= level <= MAX_LEVEL:
        return "等級需介於 1 到 100。"
    if xp is not None and xp < 0:
        return "經驗值不可小於 0。"
    if gold is not None and gold < 0:
        return "金幣不可小於 0。"
    with closing(_connect(database_path)) as connection, connection:
        player = _player(connection, user_id)
        if player is None:
            return "該成員尚未建立 RPG 角色。"
        new_level = level if level is not None else player[2]
        new_xp = xp if xp is not None else player[3]
        if new_level >= MAX_LEVEL:
            new_xp = 0
        else:
            new_xp = min(new_xp, xp_to_next_level(new_level) - 1)
        new_gold = gold if gold is not None else player[4]
        connection.execute(
            """
            UPDATE rpg_players SET level = ?, xp = ?, gold = ?
            WHERE user_id = ?
            """,
            (new_level, new_xp, new_gold, user_id),
        )
    return f"已調整角色：Lv.{new_level}、{new_xp} XP、{new_gold} 金幣。"


def resolve_duel(
    database_path: Path,
    challenger_id: int,
    opponent_id: int,
    forced: bool = False,
) -> str:
    now = time.time()
    with closing(_connect(database_path)) as connection:
        connection.execute("BEGIN IMMEDIATE")
        challenger = _player(connection, challenger_id)
        opponent = _player(connection, opponent_id)
        if challenger is None or opponent is None:
            connection.rollback()
            return "雙方都必須先建立 RPG 角色。"
        if not forced and (challenger[8] > now or opponent[8] > now):
            connection.rollback()
            return "其中一方的 PvP 冷卻尚未結束。"
        challenger_stats = _combat_stats(connection, challenger_id, challenger)
        opponent_stats = _combat_stats(connection, opponent_id, opponent)
        challenger_health = challenger_stats[1]
        opponent_health = opponent_stats[1]
        turns: list[str] = []
        winner_id = None
        for round_index in range(1, 21):
            # Challenger attacks
            dmg, kind = _combat_roll(challenger_stats[0], opponent_stats[2])
            opponent_health -= dmg
            if kind == "miss":
                turns.append(f"第 {round_index} 回合：{challenger[0]} 攻擊落空（缺卡！）。")
            elif kind == "crit":
                turns.append(
                    f"第 {round_index} 回合：{challenger[0]} 暴擊！對 {opponent[0]} 造成 {dmg} 傷害。"
                )
            else:
                turns.append(
                    f"第 {round_index} 回合：{challenger[0]} 對 {opponent[0]} 造成 {dmg} 傷害。"
                )
            if opponent_health <= 0:
                winner_id = challenger_id
                turns.append(f"{opponent[0]} 被擊敗了！")
                break
            # Opponent attacks
            mdmg, mkind = _combat_roll(opponent_stats[0], challenger_stats[2])
            challenger_health -= mdmg
            if mkind == "miss":
                turns.append(f"{opponent[0]} 的攻擊落空（缺卡！）。")
            elif mkind == "crit":
                turns.append(
                    f"第 {round_index} 回合：{opponent[0]} 暴擊！對 {challenger[0]} 造成 {mdmg} 傷害。（{challenger[0]} 剩餘血量 {max(0, challenger_health)}）"
                )
            else:
                turns.append(
                    f"第 {round_index} 回合：{opponent[0]} 攻擊 {challenger[0]}，造成 {mdmg} 傷害。（{challenger[0]} 剩餘血量 {max(0, challenger_health)}）"
                )
            if challenger_health <= 0:
                winner_id = opponent_id
                turns.append(f"{challenger[0]} 被擊敗了！")
                break
        if winner_id is None:
            winner_id = (
                challenger_id if challenger_health > opponent_health else opponent_id
            )
            turns.append("戰鬥達到回合上限，血量較多者獲勝。")
        loser_id = opponent_id if winner_id == challenger_id else challenger_id
        winner = challenger if winner_id == challenger_id else opponent
        loser = opponent if loser_id == opponent_id else challenger
        xp_reward = 50 + int(winner[2]) * 3
        gold_reward = 40 + int(winner[2]) * 2
        if forced:
            xp_reward = xp_reward // 2
            gold_reward = gold_reward // 2
        new_level, new_xp = _award_xp(int(winner[2]), int(winner[3]), xp_reward)
        connection.execute(
            """
            UPDATE rpg_players
            SET level = ?, xp = ?, gold = gold + ?, next_pvp_at = ?
            WHERE user_id = ?
            """,
            (new_level, new_xp, gold_reward, now + 3600, winner_id),
        )
        if not forced:
            connection.execute(
                "UPDATE rpg_players SET next_pvp_at = ? WHERE user_id = ?",
                (now + 3600, loser_id),
            )
        connection.commit()
    winner_name = discord.utils.escape_markdown(str(winner[0]))
    loser_name = discord.utils.escape_markdown(str(loser[0]))
    highlight = "\n".join(turns[-6:])
    suffix = (
        "（單方對戰：勝者獎勵減半，敗者不受 PvP 冷卻懲罰）"
        if forced
        else "；雙方 PvP 冷卻 1 小時。"
    )
    return (
        f"🏆 **{winner_name}** 戰勝 **{loser_name}**！（**{loser_name}** 落敗）\n"
        f"{highlight}\n"
        f"勝者獲得 {xp_reward} 經驗與 {gold_reward} 金幣{suffix}"
    )


def register_rpg_features(
    client: commands.Bot,
    database_path: Path,
    logger: logging.Logger,
    admin_command_name: str = "admin",
) -> None:
    class OwnedView(discord.ui.View):
        def __init__(self, owner_id: int) -> None:
            super().__init__(timeout=180)
            self.owner_id = owner_id

        async def interaction_check(self, interaction: discord.Interaction) -> bool:
            if interaction.user.id == self.owner_id:
                return True
            await interaction.response.send_message(
                "這個 RPG 面板只屬於開啟它的玩家。",
                ephemeral=True,
            )
            return False

    class CharacterNameModal(discord.ui.Modal, title="建立冒險角色"):
        name = discord.ui.TextInput(
            label="角色名稱",
            min_length=2,
            max_length=24,
            placeholder="2 到 24 個字元",
        )

        async def on_submit(self, interaction: discord.Interaction) -> None:
            await interaction.response.send_message(
                "選擇你的初始職業：",
                view=ClassChoiceView(interaction.user.id, str(self.name.value)),
                ephemeral=True,
            )

    class ClassChoice(discord.ui.Select):
        def __init__(self, owner_id: int, character_name: str) -> None:
            self.owner_id = owner_id
            self.character_name = character_name
            super().__init__(
                placeholder="選擇一個職業",
                min_values=1,
                max_values=1,
                options=[
                    discord.SelectOption(label=name, value=class_id)
                    for class_id, name in CLASS_NAMES.items()
                ],
            )

        async def callback(self, interaction: discord.Interaction) -> None:
            if interaction.user.id != self.owner_id:
                await interaction.response.send_message(
                    "這個職業選單只屬於開啟它的玩家。",
                    ephemeral=True,
                )
                return
            result = create_character(
                database_path,
                interaction.user.id,
                self.character_name,
                self.values[0],
            )
            await interaction.response.send_message(result, ephemeral=True)

    class ClassChoiceView(OwnedView):
        def __init__(self, owner_id: int, character_name: str) -> None:
            super().__init__(owner_id)
            self.add_item(ClassChoice(owner_id, character_name))

    class ActivityButton(discord.ui.Select):
        def __init__(self, owner_id: int) -> None:
            self.owner_id = owner_id
            super().__init__(
                placeholder="選擇冒險內容",
                min_values=1,
                max_values=1,
                options=[
                    discord.SelectOption(label="角色資料", value="profile"),
                    discord.SelectOption(label="建立角色", value="create"),
                    discord.SelectOption(label="野外探索", value="adventure"),
                    discord.SelectOption(label="挑戰地城", value="dungeon"),
                    discord.SelectOption(label="挑戰玩家 PvP", value="pvp"),
                    discord.SelectOption(label="查看裝備", value="equipment"),
                    discord.SelectOption(label="背包與裝備", value="inventory"),
                    discord.SelectOption(label="附魔裝備", value="enchant"),
                    discord.SelectOption(label="轉職", value="promote"),
                    discord.SelectOption(label="冒險者排行", value="leaderboard"),
                ],
            )

        async def callback(self, interaction: discord.Interaction) -> None:
            if interaction.user.id != self.owner_id:
                await interaction.response.send_message(
                    "這個 RPG 面板只屬於開啟它的玩家。",
                    ephemeral=True,
                )
                return
            action = self.values[0]
            player = _read_player(database_path, interaction.user.id)
            if action == "create":
                if player is not None:
                    await interaction.response.send_message(
                        "你已有跨伺服器共用的角色。",
                        ephemeral=True,
                    )
                else:
                    await interaction.response.send_modal(CharacterNameModal())
            elif action == "profile":
                await _send_profile(interaction, database_path)
            elif action in {"adventure", "dungeon"}:
                if interaction.guild_id is None:
                    await interaction.response.send_message(
                        "冒險只能在伺服器中進行。",
                        ephemeral=True,
                    )
                    return
                await interaction.response.defer(ephemeral=True)
                result = run_activity(
                    database_path,
                    interaction.guild_id,
                    interaction.user.id,
                    action,
                )
                await interaction.followup.send(
                    _activity_message(result),
                    ephemeral=True,
                )
            elif action == "pvp":
                if interaction.guild is None or not isinstance(
                    interaction.user, discord.Member
                ):
                    await interaction.response.send_message(
                        "PvP 只能在伺服器中使用。",
                        ephemeral=True,
                    )
                    return
                if player is None:
                    await interaction.response.send_message(
                        "請先建立角色。",
                        ephemeral=True,
                    )
                    return
                await interaction.response.send_message(
                    "選擇一位同伺服器且已建立角色的玩家：",
                    view=PvPTargetView(interaction.user.id),
                    ephemeral=True,
                )
            elif action == "equipment":
                await _send_equipment(interaction, database_path)
            elif action == "inventory":
                await interaction.response.send_message(
                    "選擇要查看的裝備部位：",
                    view=InventorySlotView(interaction.user.id),
                    ephemeral=True,
                )
            elif action == "enchant":
                await interaction.response.send_message(
                    "選擇要附魔的已裝備部位：",
                    view=EnchantSlotView(interaction.user.id),
                    ephemeral=True,
                )
            elif action == "promote":
                await _send_promotion(interaction, database_path)
            else:
                await _send_leaderboard(interaction, database_path)

    class MainRPGView(OwnedView):
        def __init__(self, owner_id: int) -> None:
            super().__init__(owner_id)
            self.add_item(ActivityButton(owner_id))

    class InventorySlot(discord.ui.Select):
        def __init__(self, owner_id: int) -> None:
            self.owner_id = owner_id
            super().__init__(
                placeholder="選擇裝備部位",
                min_values=1,
                max_values=1,
                options=[
                    discord.SelectOption(label=label, value=slot)
                    for slot, label in GEAR_SLOTS.items()
                ],
            )

        async def callback(self, interaction: discord.Interaction) -> None:
            items = inventory_for_slot(
                database_path,
                self.owner_id,
                self.values[0],
            )
            if not items:
                await interaction.response.send_message(
                    "這個部位的背包目前沒有裝備。",
                    ephemeral=True,
                )
                return
            await interaction.response.send_message(
                "選擇要裝備的物品：",
                view=InventoryItemView(self.owner_id, items),
                ephemeral=True,
            )

    class InventorySlotView(OwnedView):
        def __init__(self, owner_id: int) -> None:
            super().__init__(owner_id)
            self.add_item(InventorySlot(owner_id))

    class InventoryItemSelect(discord.ui.Select):
        def __init__(
            self,
            owner_id: int,
            items: list[tuple[str, int, int]],
        ) -> None:
            self.owner_id = owner_id
            options = []
            for item_id, quantity, enchant in items[:25]:
                gear = get_gear(item_id)
                if gear is None:
                    continue
                label = str(gear["name"])
                if enchant:
                    label += f" +{enchant}"
                options.append(
                    discord.SelectOption(
                        label=label[:100],
                        value=item_id,
                        description=f"持有 {quantity} 件",
                    )
                )
            super().__init__(
                placeholder="選擇裝備",
                min_values=1,
                max_values=1,
                options=options,
            )

        async def callback(self, interaction: discord.Interaction) -> None:
            result = equip_item(
                database_path,
                self.owner_id,
                self.values[0],
            )
            await interaction.response.send_message(result, ephemeral=True)

    class InventoryItemView(OwnedView):
        def __init__(
            self,
            owner_id: int,
            items: list[tuple[str, int, int]],
        ) -> None:
            super().__init__(owner_id)
            self.add_item(InventoryItemSelect(owner_id, items))

    class EnchantSlot(discord.ui.Select):
        def __init__(self, owner_id: int) -> None:
            self.owner_id = owner_id
            equipment = equipped_items(database_path, owner_id)
            options = [
                discord.SelectOption(label=GEAR_SLOTS[slot], value=slot)
                for slot in GEAR_SLOTS
                if slot in equipment
            ]
            super().__init__(
                placeholder="選擇裝備部位",
                min_values=1,
                max_values=1,
                options=options or [
                    discord.SelectOption(
                        label="尚未裝備物品",
                        value="none",
                        default=True,
                    )
                ],
                disabled=not options,
            )

        async def callback(self, interaction: discord.Interaction) -> None:
            player = _read_player(database_path, self.owner_id)
            if player is None or player[2] < 50:
                await interaction.response.send_message(
                    "角色需達 50 級才能附魔。",
                    ephemeral=True,
                )
                return
            if self.values[0] == "none":
                await interaction.response.send_message(
                    "請先裝備物品。",
                    ephemeral=True,
                )
                return
            await interaction.response.send_modal(EnchantModal(self.values[0]))

    class EnchantSlotView(OwnedView):
        def __init__(self, owner_id: int) -> None:
            super().__init__(owner_id)
            self.add_item(EnchantSlot(owner_id))

    class EnchantModal(discord.ui.Modal, title="裝備附魔"):
        amount = discord.ui.TextInput(
            label="增加附魔等級（1 到 10）",
            max_length=2,
            placeholder="例如：1",
        )

        def __init__(self, slot: str) -> None:
            super().__init__()
            self.slot = slot

        async def on_submit(self, interaction: discord.Interaction) -> None:
            try:
                amount = int(self.amount.value)
            except ValueError:
                await interaction.response.send_message(
                    "請輸入 1 到 10 的整數。",
                    ephemeral=True,
                )
                return
            await interaction.response.send_message(
                enchant_item(
                    database_path,
                    interaction.user.id,
                    self.slot,
                    amount,
                ),
                ephemeral=True,
            )

    class PromotionSelect(discord.ui.Select):
        def __init__(
            self,
            owner_id: int,
            next_tier: int,
            base_class: str,
        ) -> None:
            self.owner_id = owner_id
            self.base_class = base_class
            options = [
                discord.SelectOption(
                    label=branch_name(base_class, branch_id),
                    value=branch_id,
                    description=f"第 {index} 階分支",
                )
                for index, branch_id in enumerate(
                    class_branches(base_class),
                    start=1,
                )
            ]
            super().__init__(
                placeholder=(
                    f"選擇第 {next_tier} 階分支"
                    f"（{CLASS_NAMES.get(base_class, base_class)}）"
                ),
                min_values=1,
                max_values=1,
                options=options,
            )

        async def callback(self, interaction: discord.Interaction) -> None:
            result = promote_character(
                database_path,
                self.owner_id,
                self.values[0],
            )
            await interaction.response.send_message(result, ephemeral=True)

    class PromotionView(OwnedView):
        def __init__(
            self,
            owner_id: int,
            next_tier: int,
            base_class: str,
        ) -> None:
            super().__init__(owner_id)
            self.add_item(PromotionSelect(owner_id, next_tier, base_class))

    class PvPTarget(discord.ui.UserSelect):
        def __init__(self, challenger_id: int) -> None:
            self.challenger_id = challenger_id
            super().__init__(
                placeholder="挑選 PvP 對手",
                min_values=1,
                max_values=1,
            )

        async def callback(self, interaction: discord.Interaction) -> None:
            target = self.values[0]
            if (
                target.id == self.challenger_id
                or target.bot
                or not isinstance(target, discord.Member)
                or target.guild.id != interaction.guild_id
            ):
                await interaction.response.send_message(
                    "請選擇其他同伺服器的真人玩家。",
                    ephemeral=True,
                )
                return
            if interaction.guild is None or interaction.channel is None:
                await interaction.response.send_message(
                    "無法在此頻道建立 PvP 挑戰。",
                    ephemeral=True,
                )
                return
            challenger = _read_player(database_path, self.challenger_id)
            opponent = _read_player(database_path, target.id)
            if challenger is None or opponent is None:
                await interaction.response.send_message(
                    "雙方都必須先建立 RPG 角色。",
                    ephemeral=True,
                )
                return
            if challenger[8] > time.time() or opponent[8] > time.time():
                await interaction.response.send_message(
                    "其中一方的 PvP 冷卻尚未結束。",
                    ephemeral=True,
                )
                return
            promotions = json.loads(opponent[5])
            branch_names = [
                branch_name(opponent[1], value) for value in promotions[-3:]
            ]
            profile_lines = [
                f"名字：{discord.utils.escape_markdown(opponent[0])}",
                f"職業：{CLASS_NAMES.get(opponent[1], opponent[1])}",
                f"分支：{'、'.join(branch_names) if branch_names else '尚未選擇'}",
                f"等級：{opponent[2]}/{MAX_LEVEL}",
                f"金幣：{opponent[4]}",
            ]
            await interaction.response.defer(ephemeral=True)
            view = DuelInvitationView(
                database_path,
                self.challenger_id,
                target.id,
            )
            try:
                view.message = await interaction.channel.send(
                    f"{target.mention}，{interaction.user.mention} 向你發起 1v1 PvP！\n"
                    "【對手資料】\n" + "\n".join(profile_lines)
                    + "\n\n請在 3 分鐘內選擇「對戰」接受，或「取消」拒絕。"
                    "\n（若你不接受，發起者可選「單方對戰」，但獎勵減半、對方不受冷卻懲罰。）",
                    view=view,
                    allowed_mentions=discord.AllowedMentions(users=[target]),
                )
            except discord.HTTPException:
                logger.exception("Could not publish PvP challenge")
                await interaction.followup.send(
                    "無法發布 PvP 挑戰，請確認 Bot 有頻道發言權限。",
                    ephemeral=True,
                )
                return
            await interaction.followup.send("PvP 挑戰已送出。", ephemeral=True)

    class PvPTargetView(OwnedView):
        def __init__(self, owner_id: int) -> None:
            super().__init__(owner_id)
            self.add_item(PvPTarget(owner_id))

    class DuelInvitationView(discord.ui.View):
        def __init__(
            self,
            path: Path,
            challenger_id: int,
            target_id: int,
        ) -> None:
            super().__init__(timeout=180)
            self.database_path = path
            self.challenger_id = challenger_id
            self.target_id = target_id
            self.message: discord.Message | None = None

        @discord.ui.button(label="對戰", style=discord.ButtonStyle.danger)
        async def accept(
            self,
            interaction: discord.Interaction,
            _button: discord.ui.Button,
        ) -> None:
            _ = _button
            if interaction.user.id != self.target_id:
                await interaction.response.send_message(
                    "只有被挑戰的玩家可以接受。",
                    ephemeral=True,
                )
                return
            await interaction.response.defer()
            result = resolve_duel(
                self.database_path,
                self.challenger_id,
                self.target_id,
            )
            await interaction.edit_original_response(
                content=result,
                view=None,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            self.stop()

        @discord.ui.button(label="單方對戰", style=discord.ButtonStyle.primary)
        async def force(
            self,
            interaction: discord.Interaction,
            _button: discord.ui.Button,
        ) -> None:
            _ = _button
            if interaction.user.id != self.challenger_id:
                await interaction.response.send_message(
                    "只有發起挑戰的玩家可以單方對戰。",
                    ephemeral=True,
                )
                return
            await interaction.response.defer()
            result = resolve_duel(
                self.database_path,
                self.challenger_id,
                self.target_id,
                forced=True,
            )
            await interaction.edit_original_response(
                content=result,
                view=None,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            self.stop()

        @discord.ui.button(label="取消", style=discord.ButtonStyle.secondary)
        async def decline(
            self,
            interaction: discord.Interaction,
            _button: discord.ui.Button,
        ) -> None:
            _ = _button
            if interaction.user.id != self.target_id:
                await interaction.response.send_message(
                    "只有被挑戰的玩家可以拒絕。",
                    ephemeral=True,
                )
                return
            await interaction.response.edit_message(
                content="PvP 挑戰已取消。",
                view=None,
            )
            self.stop()

        async def on_timeout(self) -> None:
            if self.message is not None:
                try:
                    await self.message.edit(
                        content="PvP 挑戰已逾時。",
                        view=None,
                    )
                except discord.HTTPException:
                    logger.warning("Could not update expired PvP challenge")

    class AdminAction(discord.ui.Select):
        def __init__(self) -> None:
            super().__init__(
                placeholder="選擇管理功能",
                min_values=1,
                max_values=1,
                options=[
                    discord.SelectOption(
                        label="調整本伺服器 RPG 規則",
                        value="settings",
                    ),
                    discord.SelectOption(
                        label="調整伺服器玩家數值",
                        value="player",
                    ),
                    discord.SelectOption(
                        label="管理帳號（重製/切換/改名）",
                        value="account",
                    ),
                    discord.SelectOption(
                        label="授予/撤回隱藏職業",
                        value="hidden",
                    ),
                ],
            )

        async def callback(self, interaction: discord.Interaction) -> None:
            if not _is_guild_admin(interaction):
                await interaction.response.send_message(
                    "此功能只允許具備「管理伺服器」權限的成員使用。",
                    ephemeral=True,
                )
                return
            if interaction.guild_id is None:
                await interaction.response.send_message(
                    "此管理面板只能在伺服器中使用。",
                    ephemeral=True,
                )
                return
            if self.values[0] == "settings":
                config = _read_guild_config(database_path, interaction.guild_id)
                await interaction.response.send_modal(
                    RPGSettingsModal(*config[:5])
                )
            elif self.values[0] == "account":
                await interaction.response.send_message(
                    "選擇要管理的伺服器成員：",
                    view=AdminAccountTargetView(interaction.user.id),
                    ephemeral=True,
                )
            elif self.values[0] == "hidden":
                await interaction.response.send_message(
                    "選擇要管理隱藏職業的伺服器成員：",
                    view=AdminHiddenTargetView(interaction.user.id),
                    ephemeral=True,
                )
            else:
                await interaction.response.send_message(
                    "選擇要調整的伺服器成員：",
                    view=AdminTargetView(interaction.user.id),
                    ephemeral=True,
                )

    class AdminView(OwnedView):
        def __init__(self, owner_id: int) -> None:
            super().__init__(owner_id)
            self.add_item(AdminAction())

    class RPGSettingsModal(discord.ui.Modal, title="伺服器 RPG 規則（1/2）"):
        xp_rate = discord.ui.TextInput(label="經驗倍率（0.25–5）", max_length=5)
        gold_rate = discord.ui.TextInput(label="金幣倍率（0.25–5）", max_length=5)
        monster_offset = discord.ui.TextInput(
            label="怪物等級調整（-10–10）",
            max_length=3,
        )
        monster_cooldown = discord.ui.TextInput(
            label="怪物出生冷卻（分鐘，0 代表關閉）",
            max_length=4,
        )
        monster_respawn = discord.ui.TextInput(
            label="野外怪物重生間隔（分鐘，0 代表關閉）",
            max_length=4,
        )

        def __init__(
            self,
            current_xp: float,
            current_gold: float,
            current_offset: int,
            current_cooldown: int,
            current_respawn: int,
        ) -> None:
            super().__init__()
            self.xp_rate.default = str(current_xp)
            self.gold_rate.default = str(current_gold)
            self.monster_offset.default = str(current_offset)
            self.monster_cooldown.default = str(current_cooldown)
            self.monster_respawn.default = str(current_respawn)

        async def on_submit(self, interaction: discord.Interaction) -> None:
            if not _is_guild_admin(interaction) or interaction.guild_id is None:
                await interaction.response.send_message(
                    "此功能只允許伺服器管理員使用。",
                    ephemeral=True,
                )
                return
            try:
                xp_rate = float(self.xp_rate.value)
                gold_rate = float(self.gold_rate.value)
                monster_offset = int(self.monster_offset.value)
                monster_cooldown = int(self.monster_cooldown.value)
                monster_respawn = int(self.monster_respawn.value)
            except ValueError:
                await interaction.response.send_message(
                    "請輸入有效的數字。",
                    ephemeral=True,
                )
                return
            try:
                with closing(_connect(database_path)) as connection:
                    row = _guild_config(connection, interaction.guild_id)
                current_dungeon = row[5] if row else 240
                current_pvp = row[6] if row else 60
                set_guild_config(
                    database_path,
                    interaction.guild_id,
                    xp_rate,
                    gold_rate,
                    monster_offset,
                    monster_cooldown,
                    monster_respawn,
                    current_dungeon,
                    current_pvp,
                )
            except ValueError as error:
                await interaction.response.send_message(
                    str(error),
                    ephemeral=True,
                )
                return
            await interaction.response.send_modal(
                RPGAdvancedSettingsModal(
                    database_path,
                    interaction.guild_id,
                    current_dungeon,
                    current_pvp,
                )
            )

    class RPGAdvancedSettingsModal(discord.ui.Modal, title="伺服器 RPG 規則（2/2）"):
        dungeon_cooldown = discord.ui.TextInput(
            label="地城冷卻（分鐘，0 代表關閉）",
            max_length=4,
        )
        pvp_cooldown = discord.ui.TextInput(
            label="PvP 冷卻（分鐘，0 代表關閉）",
            max_length=4,
        )

        def __init__(
            self,
            database_path: Path,
            guild_id: int,
            current_dungeon: int,
            current_pvp: int,
        ) -> None:
            super().__init__()
            self.database_path = database_path
            self.guild_id = guild_id
            self.dungeon_cooldown.default = str(current_dungeon)
            self.pvp_cooldown.default = str(current_pvp)

        async def on_submit(self, interaction: discord.Interaction) -> None:
            if not _is_guild_admin(interaction) or interaction.guild_id is None:
                await interaction.response.send_message(
                    "此功能只允許伺服器管理員使用。",
                    ephemeral=True,
                )
                return
            try:
                dungeon_cooldown = int(self.dungeon_cooldown.value)
                pvp_cooldown = int(self.pvp_cooldown.value)
            except ValueError:
                await interaction.response.send_message(
                    "請輸入有效的數字。",
                    ephemeral=True,
                )
                return
            try:
                with closing(_connect(database_path)) as connection:
                    row = _guild_config(connection, self.guild_id)
                current_xp = row[0] if row else 1.0
                current_gold = row[1] if row else 1.0
                current_offset = row[2] if row else 0
                current_cooldown = row[3] if row else 30
                current_respawn = row[4] if row else 60
                set_guild_config(
                    self.database_path,
                    self.guild_id,
                    current_xp,
                    current_gold,
                    current_offset,
                    current_cooldown,
                    current_respawn,
                    dungeon_cooldown,
                    pvp_cooldown,
                )
            except ValueError as error:
                await interaction.response.send_message(
                    str(error),
                    ephemeral=True,
                )
                return
            await interaction.response.send_message(
                "已更新本伺服器 RPG 經驗、金幣、怪物等級、怪物重生、地城與 PvP 冷卻設定。",
                ephemeral=True,
            )
            logger.info(
                "RPG admin updated server settings guild=%s actor=%s",
                self.guild_id,
                interaction.user.id,
            )

    class AdminTarget(discord.ui.UserSelect):
        def __init__(self, owner_id: int) -> None:
            self.owner_id = owner_id
            super().__init__(
                placeholder="選擇伺服器玩家",
                min_values=1,
                max_values=1,
            )

        async def callback(self, interaction: discord.Interaction) -> None:
            if (
                interaction.user.id != self.owner_id
                or not _is_guild_admin(interaction)
                or not isinstance(self.values[0], discord.Member)
            ):
                await interaction.response.send_message(
                    "此功能只允許伺服器管理員選擇伺服器成員。",
                    ephemeral=True,
                )
                return
            await interaction.response.send_modal(
                PlayerAdjustmentModal(self.values[0].id)
            )

    class AdminTargetView(OwnedView):
        def __init__(self, owner_id: int) -> None:
            super().__init__(owner_id)
            self.add_item(AdminTarget(owner_id))

    class PlayerAdjustmentModal(discord.ui.Modal, title="調整 RPG 玩家數值"):
        level = discord.ui.TextInput(
            label="等級（留白不變，1–100）",
            required=False,
            max_length=3,
        )
        xp = discord.ui.TextInput(
            label="經驗值（留白不變）",
            required=False,
            max_length=8,
        )
        gold = discord.ui.TextInput(
            label="金幣（留白不變）",
            required=False,
            max_length=12,
        )

        def __init__(self, user_id: int) -> None:
            super().__init__()
            self.user_id = user_id

        async def on_submit(self, interaction: discord.Interaction) -> None:
            if not _is_guild_admin(interaction) or interaction.guild_id is None:
                await interaction.response.send_message(
                    "此功能只允許伺服器管理員使用。",
                    ephemeral=True,
                )
                return
            try:
                level = int(self.level.value) if self.level.value else None
                xp = int(self.xp.value) if self.xp.value else None
                gold = int(self.gold.value) if self.gold.value else None
            except ValueError:
                await interaction.response.send_message(
                    "等級、經驗與金幣欄位只接受非負整數。",
                    ephemeral=True,
                )
                return
            result = adjust_player(
                database_path,
                self.user_id,
                level,
                xp,
                gold,
            )
            await interaction.response.send_message(result, ephemeral=True)
            logger.info(
                "RPG admin adjusted guild=%s actor=%s target=%s",
                interaction.guild_id,
                interaction.user.id,
                self.user_id,
            )


    class AdminAccountTarget(discord.ui.UserSelect):
        def __init__(self, owner_id: int) -> None:
            self.owner_id = owner_id
            super().__init__(
                placeholder="選擇伺服器玩家",
                min_values=1,
                max_values=1,
            )

        async def callback(self, interaction: discord.Interaction) -> None:
            if (
                interaction.user.id != self.owner_id
                or not _is_guild_admin(interaction)
                or not isinstance(self.values[0], discord.Member)
            ):
                await interaction.response.send_message(
                    "此功能只允許伺服器管理員選擇伺服器成員。",
                    ephemeral=True,
                )
                return
            await interaction.response.send_modal(
                AccountManagementModal(database_path, self.values[0].id)
            )


    class AdminAccountTargetView(discord.ui.View):
        def __init__(self, owner_id: int) -> None:
            super().__init__(timeout=180)
            self.owner_id = owner_id
            self.add_item(AdminAccountTarget(owner_id))

        async def interaction_check(self, interaction: discord.Interaction) -> bool:
            if interaction.user.id == self.owner_id:
                return True
            await interaction.response.send_message(
                "這個面板只屬於開啟它的管理員。",
                ephemeral=True,
            )
            return False


    class AdminHiddenTarget(discord.ui.UserSelect):
        def __init__(self, owner_id: int) -> None:
            self.owner_id = owner_id
            super().__init__(
                placeholder="選擇伺服器玩家",
                min_values=1,
                max_values=1,
            )

        async def callback(self, interaction: discord.Interaction) -> None:
            if (
                interaction.user.id != self.owner_id
                or not _is_guild_admin(interaction)
                or not isinstance(self.values[0], discord.Member)
            ):
                await interaction.response.send_message(
                    "此功能只允許伺服器管理員選擇伺服器成員。",
                    ephemeral=True,
                )
                return
            await interaction.response.send_modal(
                HiddenClassModal(database_path, self.values[0].id)
            )


    class AdminHiddenTargetView(discord.ui.View):
        def __init__(self, owner_id: int) -> None:
            super().__init__(timeout=180)
            self.owner_id = owner_id
            self.add_item(AdminHiddenTarget(owner_id))

        async def interaction_check(self, interaction: discord.Interaction) -> bool:
            if interaction.user.id == self.owner_id:
                return True
            await interaction.response.send_message(
                "這個面板只屬於開啟它的管理員。",
                ephemeral=True,
            )
            return False


    class AccountManagementModal(discord.ui.Modal, title="管理帳號"):
        action = discord.ui.TextInput(
            label="帳號操作（reset 重製 / rename 改名）",
            max_length=10,
        )
        name = discord.ui.TextInput(
            label="新角色名稱（改名時填寫）",
            required=False,
            max_length=24,
        )

        def __init__(self, database_path: Path, user_id: int) -> None:
            super().__init__()
            self.database_path = database_path
            self.user_id = user_id

        async def on_submit(self, interaction: discord.Interaction) -> None:
            if not _is_guild_admin(interaction):
                await interaction.response.send_message(
                    "此功能只允許伺服器管理員使用。",
                    ephemeral=True,
                )
                return
            action = self.action.value.strip().lower()
            if action == "reset":
                result = reset_player(self.database_path, self.user_id)
            elif action == "rename":
                if not self.name.value:
                    await interaction.response.send_message(
                        "改名需要填寫新角色名稱。",
                        ephemeral=True,
                    )
                    return
                result = rename_player(
                    self.database_path, self.user_id, self.name.value
                )
            else:
                result = "未知的操作，請使用 reset 或 rename。"
            await interaction.response.send_message(result, ephemeral=True)
            logger.info(
                "RPG admin account action guild=%s actor=%s target=%s action=%s",
                interaction.guild_id,
                interaction.user.id,
                self.user_id,
                action,
            )


    class HiddenClassModal(discord.ui.Modal, title="隱藏職業管理"):
        class_id = discord.ui.TextInput(
            label="隱藏職業 ID（如 void_reaver）",
            max_length=50,
        )
        action = discord.ui.TextInput(
            label="操作（grant 授予 / revoke 撤回）",
            max_length=10,
        )

        def __init__(self, database_path: Path, user_id: int) -> None:
            super().__init__()
            self.database_path = database_path
            self.user_id = user_id

        async def on_submit(self, interaction: discord.Interaction) -> None:
            if not _is_guild_admin(interaction):
                await interaction.response.send_message(
                    "此功能只允許伺服器管理員使用。",
                    ephemeral=True,
                )
                return
            class_id = self.class_id.value.strip()
            action = self.action.value.strip().lower()
            if action == "grant":
                result = grant_hidden_class(self.database_path, self.user_id, class_id)
            elif action == "revoke":
                result = revoke_hidden_class(self.database_path, self.user_id, class_id)
            else:
                result = "未知的操作，請使用 grant 或 revoke。"
            await interaction.response.send_message(result, ephemeral=True)
            logger.info(
                "RPG admin hidden class guild=%s actor=%s target=%s class=%s action=%s",
                interaction.guild_id,
                interaction.user.id,
                self.user_id,
                class_id,
                action,
            )


    def _is_guild_admin(interaction: discord.Interaction) -> bool:
        return bool(
            interaction.guild is not None
            and interaction.permissions.manage_guild
        )


    def _read_player(path: Path, user_id: int) -> tuple | None:
        with closing(_connect(path)) as connection:
            return _player(connection, user_id)


    def _read_guild_config(path: Path, guild_id: int) -> tuple:
        with closing(_connect(path)) as connection, connection:
            return _guild_config(connection, guild_id)

    async def _send_profile(
        interaction: discord.Interaction,
        path: Path,
    ) -> None:
        player = _read_player(path, interaction.user.id)
        if player is None:
            await interaction.response.send_message(
                "尚未建立角色，請從 RPG 選單選擇「建立角色」。",
                ephemeral=True,
            )
            return
        base_class = player[1]
        promotions = json.loads(player[5])
        branch_names = [
            branch_name(base_class, value) for value in promotions[-3:]
        ]
        promotion_text = (
            "、".join(branch_names)
            if branch_names
            else "尚未選擇分支"
        )
        embed = discord.Embed(
            title=f"冒險者：{discord.utils.escape_markdown(player[0])}",
            color=discord.Color.green(),
        )
        embed.add_field(
            name="基本職業",
            value=CLASS_NAMES.get(base_class, base_class),
        )
        embed.add_field(name="分支進階", value=promotion_text, inline=False)
        embed.add_field(name="等級", value=f"{player[2]}/{MAX_LEVEL}")
        embed.add_field(
            name="經驗",
            value=(
                f"{player[3]}/{xp_to_next_level(player[2])}"
                if player[2] < MAX_LEVEL
                else "MAX"
            ),
        )
        embed.add_field(name="金幣", value=str(player[4]))
        embed.add_field(name="轉職", value=promotion_text, inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def _send_equipment(
        interaction: discord.Interaction,
        path: Path,
    ) -> None:
        equipment = equipped_items(path, interaction.user.id)
        lines = []
        for slot, label in GEAR_SLOTS.items():
            equipped = equipment.get(slot)
            if equipped is None:
                value = "空"
            else:
                gear = get_gear(equipped[0])
                value = str(gear["name"]) if gear else "未知裝備"
                if equipped[1]:
                    value += f" +{equipped[1]}"
            lines.append(f"**{label}**：{value}")
        await interaction.response.send_message(
            "\n".join(lines),
            ephemeral=True,
        )

    def _activity_message(result: dict[str, object]) -> str:
        status = result["status"]
        if status == "no_character":
            return "請先建立角色。"
        if status == "cooldown":
            remaining = max(1, (int(result["seconds"]) + 59) // 60)
            return f"冷卻中，約 {remaining} 分鐘後可再次挑戰。"
        if status == "lost":
            turns = result.get("turns", [])
            tail = "\n".join(turns[-6:]) if turns else ""
            return (
                f"挑戰失敗，已通過 {result['cleared']}/{result['floors']} 個關卡。\n"
                f"{tail}\n"
                "休整後再來挑戰吧。"
            )
        activity_name = "地城" if result["activity"] == "dungeon" else "野外探索"
        turns = result.get("turns", [])
        highlight = "\n".join(turns[-4:]) if turns else ""
        message = (
            f"⚔️ **{activity_name}戰鬥紀錄**\n"
            f"{highlight}\n"
            f"✅ {activity_name}完成！擊敗 {result['monster']} "
            f"Lv.{result['monster_level']}，"
            f"獲得 {result['xp']} 經驗、{result['gold']} 金幣。\n"
            f"目前 Lv.{result['level']}（{result['current_xp']}/"
            f"{result['next_xp'] or 'MAX'} XP）。"
        )
        loot = result["loot"]
        if loot:
            message += f"\n🎁 裝備掉落：**{loot['name']}**"
        return message

    async def _send_promotion(
        interaction: discord.Interaction,
        path: Path,
    ) -> None:
        player = _read_player(path, interaction.user.id)
        if player is None:
            await interaction.response.send_message("請先建立角色。", ephemeral=True)
            return
        promotions = json.loads(player[5])
        next_tier = len(promotions) + 1
        required_level = next_tier * 10
        if next_tier > 10:
            await interaction.response.send_message(
                "已完成全部轉職階段。",
                ephemeral=True,
            )
            return
        if player[2] < required_level:
            await interaction.response.send_message(
                f"下一次轉職於 {required_level} 級開放。",
                ephemeral=True,
            )
            return
        base_class = player[1]
        await interaction.response.send_message(
            f"現在的職業：{CLASS_NAMES.get(base_class, base_class)}\n"
            f"選擇第 {next_tier} 階的分支（不會更換基本職業）：",
            view=PromotionView(interaction.user.id, next_tier, base_class),
            ephemeral=True,
        )

    async def _send_leaderboard(
        interaction: discord.Interaction,
        path: Path,
    ) -> None:
        try:
            with closing(_connect(path)) as connection:
                rows = connection.execute(
                    """
                    SELECT character_name, class_id, level, xp, gold
                    FROM rpg_players
                    ORDER BY level DESC, xp DESC, gold DESC
                    LIMIT 10
                    """
                ).fetchall()
        except sqlite3.Error:
            logger.exception("Could not load RPG leaderboard")
            await interaction.response.send_message(
                "讀取排行榜失敗，請稍後再試。",
                ephemeral=True,
            )
            return
        if not rows:
            await interaction.response.send_message(
                "目前沒有冒險者。",
                ephemeral=True,
            )
            return
        lines = [
            f"**{index}. {discord.utils.escape_markdown(row[0])}** "
            f"({CLASS_NAMES.get(row[1], row[1])}) — Lv.{row[2]}，"
            f"{row[3]} XP，{row[4]} 金幣"
            for index, row in enumerate(rows, start=1)
        ]
        await interaction.response.send_message(
            embed=discord.Embed(
                title="全域冒險者排行",
                description="\n".join(lines),
                color=discord.Color.gold(),
            ),
            ephemeral=True,
        )

    @client.tree.command(name="rpg", description="開啟冒險者遊戲面板")
    @app_commands.guild_only()
    async def rpg_command(interaction: discord.Interaction) -> None:
        player = _read_player(database_path, interaction.user.id)
        description = (
            f"歡迎回來，**{discord.utils.escape_markdown(player[0])}**！"
            if player
            else "從下方選擇建立角色，或瀏覽 RPG 功能。"
        )
        await interaction.response.send_message(
            embed=discord.Embed(
                title="冒險者公會",
                description=description,
                color=discord.Color.blurple(),
            ),
            view=MainRPGView(interaction.user.id),
            ephemeral=False,
        )

    @client.tree.command(
        name=admin_command_name,
        description="開啟 RPG 管理面板",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def rpg_admin(interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            "RPG 管理員面板：管理本伺服器規則或調整玩家數值。",
            view=AdminView(interaction.user.id),
            ephemeral=True,
            )


def reset_player(database_path: Path, user_id: int) -> str:
    with closing(_connect(database_path)) as connection, connection:
        player = _player(connection, user_id)
        if player is None:
            return "該成員尚未建立 RPG 角色。"
        connection.execute(
            "DELETE FROM rpg_equipment WHERE user_id = ?",
            (user_id,),
        )
        connection.execute(
            "DELETE FROM rpg_inventory WHERE user_id = ?",
            (user_id,),
        )
        connection.execute(
            "DELETE FROM rpg_hidden_grants WHERE user_id = ?",
            (user_id,),
        )
        connection.execute(
            """
            UPDATE rpg_players
            SET class_id = 'warrior', level = 1, xp = 0, gold = 0,
                promotions_json = '[]',
                next_adventure_at = 0, next_dungeon_at = 0, next_pvp_at = 0
            WHERE user_id = ?
            """,
            (user_id,),
        )
    return "帳號已重製（已清除進度、裝備、分支與隱藏職業，基本職業回到戰士 Lv.1）。"


def rename_player(database_path: Path, user_id: int, new_name: str) -> str:
    new_name = new_name.strip()
    if not 2 <= len(new_name) <= 24:
        return "角色名稱需為 2 到 24 個字元。"
    with closing(_connect(database_path)) as connection, connection:
        player = _player(connection, user_id)
        if player is None:
            return "該成員尚未建立 RPG 角色。"
        connection.execute(
            "UPDATE rpg_players SET character_name = ? WHERE user_id = ?",
            (new_name, user_id),
        )
    return f"角色名稱已改為「{new_name}」。"