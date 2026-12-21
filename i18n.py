"""多語言翻譯管理模組 - i18n Translation Manager

支援繁體中文 (zh-TW) 與英文 (en-US) 雙語系統。
每個伺服器可獨立設定預設語言，使用者可設定個人偏好語言。
個人偏好優先於伺服器預設，缺少翻譯時回退至英文。
"""

import json
import logging
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

logger = logging.getLogger("discord_bot.i18n")

DEFAULT_LANGUAGE = "en-US"
FALLBACK_LANGUAGE = "en-US"
SUPPORTED_LANGUAGES = {"zh-TW", "en-US"}

PROJECT_DIR = Path(__file__).resolve().parent
LOCALES_DIR = PROJECT_DIR / "locales"


def _load_language_file(language_code: str) -> dict[str, Any]:
    """載入指定語言的翻譯檔案。"""
    path = LOCALES_DIR / f"{language_code}.json"
    if not path.exists():
        logger.warning("語言檔案不存在：%s", path)
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            logger.warning("語言檔案格式錯誤：%s", path)
            return {}
        return data
    except (OSError, json.JSONDecodeError) as error:
        logger.exception("無法載入語言檔案 %s: %s", path, error)
        return {}


# 快取已載入的語言檔
_language_cache: dict[str, dict[str, Any]] = {}


def get_language_data(language_code: str) -> dict[str, Any]:
    """取得指定語言的翻譯資料（快取）。"""
    if language_code not in _language_cache:
        _language_cache[language_code] = _load_language_file(language_code)
    return _language_cache[language_code]


def clear_language_cache() -> None:
    """清除語言檔快取。"""
    _language_cache.clear()


def resolve_key(
    data: dict[str, Any], key_path: str, default: str | None = None
) -> str:
    """以點號路徑從巢狀字典中取得翻譯字串。

    例如 resolve_key(data, "giveaway.title") 會回傳 data["giveaway"]["title"]。
    若找不到則回傳 default 或 key_path 的最後一段。
    """
    keys = key_path.split(".")
    current: Any = data
    for key in keys:
        if not isinstance(current, dict) or key not in current:
            return default or key_path.split(".")[-1]
        current = current[key]
    if isinstance(current, str):
        return current
    return default or key_path.split(".")[-1]


def format_text(template: str, **kwargs: Any) -> str:
    """將關鍵字參數格式化進翻譯模板。"""
    try:
        return template.format(**kwargs)
    except (KeyError, IndexError):
        return template


class TranslationManager:
    """統一翻譯管理器，支援伺服器與使用者語言偏好。"""

    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path
        self._guild_language_cache: dict[int, str] = {}
        self._user_language_cache: dict[int, str] = {}
        self._ensure_tables()

    def _ensure_tables(self) -> None:
        """確保語言設定資料表存在。"""
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS guild_language (
                    guild_id INTEGER PRIMARY KEY,
                    language_code TEXT NOT NULL DEFAULT 'en-US'
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS user_language (
                    user_id INTEGER PRIMARY KEY,
                    language_code TEXT NOT NULL DEFAULT 'en-US'
                )
                """
            )

    def set_guild_language(self, guild_id: int, language_code: str) -> None:
        """設定伺服器預設語言。"""
        if language_code not in SUPPORTED_LANGUAGES:
            raise ValueError(f"不支援的語言代碼：{language_code}")
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute(
                """
                INSERT INTO guild_language (guild_id, language_code)
                VALUES (?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET language_code = excluded.language_code
                """,
                (guild_id, language_code),
            )
        self._guild_language_cache[guild_id] = language_code
        logger.info("伺服器 %s 語言設定為 %s", guild_id, language_code)

    def get_guild_language(self, guild_id: int) -> str:
        """取得伺服器預設語言。"""
        if guild_id in self._guild_language_cache:
            return self._guild_language_cache[guild_id]
        try:
            with closing(sqlite3.connect(self.database_path)) as connection:
                row = connection.execute(
                    "SELECT language_code FROM guild_language WHERE guild_id = ?",
                    (guild_id,),
                ).fetchone()
            language = row[0] if row else DEFAULT_LANGUAGE
            if language not in SUPPORTED_LANGUAGES:
                language = DEFAULT_LANGUAGE
            self._guild_language_cache[guild_id] = language
            return language
        except sqlite3.Error:
            logger.exception("無法讀取伺服器 %s 語言設定", guild_id)
            return DEFAULT_LANGUAGE

    def set_user_language(self, user_id: int, language_code: str) -> None:
        """設定使用者個人偏好語言。"""
        if language_code not in SUPPORTED_LANGUAGES:
            raise ValueError(f"不支援的語言代碼：{language_code}")
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute(
                """
                INSERT INTO user_language (user_id, language_code)
                VALUES (?, ?)
                ON CONFLICT(user_id) DO UPDATE SET language_code = excluded.language_code
                """,
                (user_id, language_code),
            )
        self._user_language_cache[user_id] = language_code
        logger.info("使用者 %s 語言設定為 %s", user_id, language_code)

    def get_user_language(self, user_id: int) -> str | None:
        """取得使用者個人偏好語言，未設定則回傳 None。"""
        if user_id in self._user_language_cache:
            return self._user_language_cache[user_id]
        try:
            with closing(sqlite3.connect(self.database_path)) as connection:
                row = connection.execute(
                    "SELECT language_code FROM user_language WHERE user_id = ?",
                    (user_id,),
                ).fetchone()
            language = row[0] if row else None
            if language and language not in SUPPORTED_LANGUAGES:
                language = None
            self._user_language_cache[user_id] = language
            return language
        except sqlite3.Error:
            logger.exception("無法讀取使用者 %s 語言設定", user_id)
            return None

    def resolve_language(self, guild_id: int | None, user_id: int | None) -> str:
        """解析應使用的語言代碼。

        優先順序：使用者個人偏好 > 伺服器預設 > 預設語言 (en-US)
        """
        if user_id is not None:
            user_lang = self.get_user_language(user_id)
            if user_lang is not None:
                return user_lang
        if guild_id is not None:
            return self.get_guild_language(guild_id)
        return DEFAULT_LANGUAGE

    def t(
        self,
        key_path: str,
        guild_id: int | None = None,
        user_id: int | None = None,
        **kwargs: Any,
    ) -> str:
        """取得並格式化翻譯字串。

        Args:
            key_path: 翻譯鍵路徑，例如 "giveaway.title"
            guild_id: 伺服器 ID（用於解析語言）
            user_id: 使用者 ID（用於解析語言）
            **kwargs: 格式化參數

        Returns:
            格式化後的翻譯字串
        """
        language = self.resolve_language(guild_id, user_id)
        data = get_language_data(language)

        # 嘗試目標語言
        template = resolve_key(data, key_path)
        if template == key_path.split(".")[-1] and language != FALLBACK_LANGUAGE:
            # 嘗試回退語言
            fallback_data = get_language_data(FALLBACK_LANGUAGE)
            template = resolve_key(fallback_data, key_path)

        return format_text(template, **kwargs)

    def get_language_name(self, language_code: str) -> str:
        """取得語言顯示名稱。"""
        data = get_language_data(language_code)
        return resolve_key(data, "language.name", language_code)

    def get_supported_languages(self) -> dict[str, str]:
        """取得所有支援的語言代碼與名稱。"""
        return {
            code: self.get_language_name(code) for code in sorted(SUPPORTED_LANGUAGES)
        }
