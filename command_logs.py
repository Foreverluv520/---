"""指令使用紀錄模組

記錄每次斜線指令的執行詳情，包括使用者、指令名稱、參數、輸出、結果、錯誤原因、時間、頻道及耗時。
安全要求：Token、密碼等敏感資訊不得寫入日誌。
"""

import logging
import re
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import discord

from ui_helpers import COLOR_ERROR, COLOR_SUCCESS, make_command_log_embed

logger = logging.getLogger("discord_bot.command_logs")

# 需遮蔽的敏感關鍵字
SENSITIVE_PATTERNS = [
    re.compile(r"token\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"password\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"pwd\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"secret\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"apikey\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"api_key\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"[A-Za-z0-9]{24,}", re.IGNORECASE),  # 類似 token 的長字串
]


def sanitize_log_value(value: str) -> str:
    """遮蔽日誌中的敏感資訊。"""
    sanitized = value
    for pattern in SENSITIVE_PATTERNS:
        sanitized = pattern.sub("[REDACTED]", sanitized)
    return sanitized


def sanitize_params(params: dict[str, Any]) -> dict[str, Any]:
    """遮蔽參數中的敏感資訊。"""
    result = {}
    for key, val in params.items():
        key_lower = str(key).lower()
        if any(s in key_lower for s in ["token", "password", "pwd", "secret", "api_key", "apikey"]):
            result[key] = "[REDACTED]"
        else:
            result[key] = sanitize_log_value(str(val))
    return result


def initialize_command_logs_database(database_path: Path) -> None:
    """確保指令日誌資料表存在。"""
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3_connect(database_path)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS command_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER,
                channel_id INTEGER,
                user_id INTEGER NOT NULL,
                command_name TEXT NOT NULL,
                parameters TEXT,
                output TEXT,
                result TEXT NOT NULL,
                error TEXT,
                duration_ms REAL,
                executed_at REAL NOT NULL
            )
            """
        )


def sqlite3_connect(database_path: Path):
    import sqlite3
    return sqlite3.connect(database_path, timeout=10)


class CommandLogsManager:
    """指令使用紀錄管理器。"""

    def __init__(self, database_path: Path, send_log_callback=None, t=None):
        self.database_path = database_path
        self.send_log_callback = send_log_callback
        self.t = t
        initialize_command_logs_database(database_path)

    async def log_command(
        self,
        guild: discord.Guild | None,
        channel: discord.abc.Messageable | None,
        user: discord.User | discord.Member,
        command_name: str,
        params: dict[str, Any],
        output: str,
        result: str = "success",
        error: str | None = None,
        duration_ms: float | None = None,
    ) -> None:
        """記錄指令使用紀錄。

        Args:
            guild: 所在伺服器（可為 None）
            channel: 執行頻道（可為 None）
            user: 使用者
            command_name: 指令名稱
            params: 輸入參數（會被遮蔽敏感資訊）
            output: Bot 輸出內容
            result: 執行結果 ("success" 或 "failure")
            error: 錯誤原因（若失敗）
            duration_ms: 執行耗時（毫秒）
        """
        guild_id = guild.id if guild else None
        channel_id = channel.id if hasattr(channel, "id") else None
        user_id = user.id
        sanitized_params = sanitize_params(params)
        params_str = str(sanitized_params)[:500] if sanitized_params else ""
        output_str = sanitize_log_value(output)[:500] if output else ""
        error_str = sanitize_log_value(error)[:500] if error else None
        executed_at = datetime.now(timezone.utc).timestamp()

        # 持久化儲存
        try:
            with closing(sqlite3_connect(self.database_path)) as connection, connection:
                connection.execute(
                    """
                    INSERT INTO command_logs (
                        guild_id, channel_id, user_id, command_name,
                        parameters, output, result, error,
                        duration_ms, executed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        guild_id,
                        channel_id,
                        user_id,
                        command_name,
                        params_str,
                        output_str,
                        result,
                        error_str,
                        duration_ms,
                        executed_at,
                    ),
                )
        except Exception:
            logger.exception("無法儲存指令使用紀錄")

        # 發送日誌 Embed（若有回調）
        if self.send_log_callback and self.t and guild_id:
            await self._send_command_log_embed(
                guild_id=guild_id,
                user=user,
                command_name=command_name,
                params=params_str,
                output=output_str,
                result=result,
                error=error_str,
                time_str=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                channel=channel,
                duration_ms=duration_ms,
            )

    async def _send_command_log_embed(
        self,
        guild_id: int,
        user: discord.User | discord.Member,
        command_name: str,
        params: str,
        output: str,
        result: str,
        error: str | None,
        time_str: str,
        channel: discord.abc.Messageable | None,
        duration_ms: float | None,
    ) -> None:
        """建立並發送指令日誌 Embed。"""
        user_mention = user.mention if hasattr(user, "mention") else str(user)
        channel_name = getattr(channel, "name", "未知頻道") if channel else "未知頻道"

        embed = make_command_log_embed(
            self.t,
            guild_id=guild_id,
            user_mention=user_mention,
            command_name=command_name,
            params=params,
            output=output,
            result=result,
            error=error,
            time_str=time_str,
            channel=f"#{channel_name}",
            duration_ms=duration_ms,
        )

        try:
            await self.send_log_callback(guild_id, embed)
        except Exception:
            logger.exception("無法發送指令使用日誌")
