"""Consolidated Discord Bot — all modules merged into one file.

Original modules merged:
  i18n, ui_helpers, antinuke, community_features, giveaway_system,
  rpg_features, reaction_roles, welcome_leave, message_logs,
  command_logs, say_webhook

All settings and records are stored in SQLite. Supports zh-TW and en-US.
"""

import asyncio
import json
import logging
import os
import random
import re
import sqlite3
import time
import uuid
from collections.abc import Iterable, Sequence
from collections import defaultdict, deque
from contextlib import closing
from datetime import datetime, timezone, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Paths & environment
# ---------------------------------------------------------------------------

PROJECT_DIR = Path(__file__).resolve().parent
DATA_DIR = PROJECT_DIR / "data"
LOG_DIR = PROJECT_DIR / "logs"
DATA_DIR.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)

load_dotenv(PROJECT_DIR / ".env")

BOT_TOKEN = os.getenv("DISCORD_TOKEN", "")
DATABASE_PATH = DATA_DIR / "bot.db"

# Bot 啟動時需執行的非同步任務（由 create_bot 的 setup_hook 統一呼叫）
# 用於重新註冊持久化的 discord.ui.View，讓 Bot 重啟後舊訊息上的按鈕仍可正常使用。
_STARTUP_TASKS: list = []

WEBHOOK_URL_PATTERN = re.compile(r"^/api/webhooks/\d+/[^/]+/?$")
TOKEN_PLACEHOLDER = "[redacted]"
BOT_NAME = "bot"
LEGACY_BOT_LABELS = {
    1: "management",
    2: "rpg",
    3: "community",
    4: "previous",
}

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logger = logging.getLogger("discord_bot")
logger.setLevel(logging.INFO)

_log_file = LOG_DIR / "bot.log"
_file_handler = RotatingFileHandler(_log_file, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
_file_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
logger.addHandler(_file_handler)

_console_handler = logging.StreamHandler()
_console_handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
logger.addHandler(_console_handler)


def get_logger() -> logging.Logger:
    return logger


# ---------------------------------------------------------------------------
# Database connection helper
# ---------------------------------------------------------------------------

def sqlite3_connect(database_path: Path):
    import sqlite3 as _sqlite3
    return _sqlite3.connect(database_path, timeout=10)


# ===========================================================================
# i18n — TranslationManager
# ===========================================================================

DEFAULT_LANGUAGE = "en-US"
FALLBACK_LANGUAGE = "en-US"
SUPPORTED_LANGUAGES = {"zh-TW", "en-US"}

# ===========================================================================
# Translation data (inline — single self-contained file)
# ===========================================================================

EN_TRANSLATIONS: dict[str, Any] = {
    "language": {
        "name": "English",
        "code": "en-US"
    },
    "common": {
        "title": "Bot",
        "success": "✅ Success",
        "error": "❌ Error",
        "warning": "⚠️ Warning",
        "info": "ℹ️ Info",
        "confirm": "✅ Confirm",
        "cancel": "❌ Cancel",
        "close": "🔒 Close",
        "delete": "🗑️ Delete",
        "unknown": "Unknown",
        "administrator": "Administrator",
        "moderator": "Moderator",
        "user": "User",
        "channel": "Channel",
        "time": "Time",
        "date": "Date",
        "server": "Server",
        "member": "Member",
        "role": "Role",
        "message": "Message",
        "command": "Command",
        "permission": "Permission",
        "missing_permission": "You are missing required permissions: {permissions}",
        "bot_owner_only": "Only the bot owner can use this command.",
        "guild_only": "This command can only be used in a server.",
        "loading": "Processing...",
        "completed": "Completed",
        "failed": "Failed",
        "cancelled": "Cancelled",
        "no_results": "No results found",
        "pagination": "Page {page} / {total}",
        "previous": "Previous",
        "next": "Next"
    },
    "help": {
        "title": "Command List",
        "description": "View available bot commands",
        "common": "Common Commands",
        "moderation": "Moderation & Protection",
        "giveaway": "Giveaway System",
        "role": "Role System",
        "ticket": "Ticket System",
        "welcome": "Welcome & Leave",
        "language": "Language Settings",
        "log": "Log System",
        "say": "Broadcast Message",
        "ping": "Check bot latency",
        "info": "View bot information",
        "status": "Set bot status (bot owner only)"
    },
    "commands": {
        "ping": {
            "name": "ping",
            "description": "Check if the bot is online",
            "response": "🏓 Pong! Latency: {latency} ms"
        },
        "info": {
            "name": "info",
            "description": "View bot information",
            "title": "Bot Information",
            "description_text": "{bot} has successfully logged in.",
            "name_field": "Name",
            "latency_field": "Latency"
        },
        "say": {
            "name": "say",
            "description": "Send a message via webhook",
            "message_param": "Content to send",
            "channel_param": "Target channel (default: current channel)",
            "display_name_param": "Display name",
            "avatar_url_param": "Avatar URL",
            "success": "Message sent.",
            "error": "Failed to send message.",
            "missing_webhook_permission": "Bot does not have permission to manage webhooks in that channel.",
            "error_guild": "This command can only be used in a server."
        },
        "language": {
            "name": "language",
            "description": "Set language preference",
            "title": "Language Settings",
            "description": "Select your preferred language.",
            "server_label": "Server Language",
            "user_label": "Your Language",
            "changed_server": "Server language changed to: {language}",
            "changed_user": "Your language has been changed to: {language}",
            "no_change": "No changes made."
        },
        "welcome": {
            "name": "welcome",
            "description": "Configure welcome and leave messages",
            "group_title": "Welcome & Leave Settings",
            "channel_param": "Welcome channel",
            "message_param": "Welcome message",
            "color_param": "Embed color (hex)",
            "image_param": "Image URL",
            "success": "Welcome settings updated.",
            "preview_title": "Welcome Message Preview",
            "preview_desc": "Preview the welcome and leave messages below."
        },
        "role": {
            "name": "rolebutton",
            "description": "Create self-assignable role button panel",
            "group_title": "Role Button Settings",
            "role_param": "Role to assign",
            "emoji_param": "Emoji",
            "channel_param": "Channel for panel",
            "success": "Role button panel created.",
            "removed": "Role button panel removed.",
            "delete_confirm": "Are you sure you want to delete this role button panel?",
            "delete_cancel": "Deletion cancelled."
        },
        "giveaway": {
            "name": "giveaway",
            "description": "Create and manage automatic giveaways",
            "create": {
                "name": "create",
                "description": "Create a button-based automatic giveaway",
                "prize": "Giveaway prize",
                "duration_minutes": "Duration in minutes (1 to 10080)",
                "winners": "Number of winners (1 to 20)",
                "channel": "Publish channel (default: current channel)",
                "notification_channel": "Notification channel",
                "notify_role": "Role to notify",
                "custom_message": "Custom notification message",
                "error_guild": "This command can only be used in a server.",
                "success": "Giveaway created."
            },
            "list": {
                "name": "list",
                "description": "List completed and announced giveaways in this server",
                "title": "{guild_name}｜Giveaway History",
                "entry": "ID: {id}, Prize: {prize}, Winners: {count}, Ended: {time}",
                "none": "No completed giveaways found."
            },
            "reroll": {
                "name": "reroll",
                "description": "Re-roll winners for a completed giveaway",
                "giveaway_id": "Giveaway ID to re-roll (see /giveaway list)",
                "error_guild": "This command can only be used in a server."
            },
            "title": "Giveaway System",
            "embed": {
                "title": "🎉 Giveaway",
                "description": "Giveaway: {description}",
                "info_title": "Giveaway Information",
                "host": "Host: {host}",
                "prize": "Prize: {prize}",
                "winners": "Winners: {count}",
                "participants": "Participants: {count}",
                "ends_at": "Ends: {time}",
                "countdown": "Time remaining: {time}",
                "footer": "Giveaway ID: {id}"
            },
            "notification": {
                "title": "🎉 New Giveaway!",
                "description": "A new giveaway has started!",
                "prize": "Prize: {prize}",
                "host": "Host: {host}",
                "ends_at": "Ends: {time}"
            },
            "join": {
                "success": "You have joined the giveaway!"
            },
            "reroll": {
                "error_permission": "You need Manage Server permission to re-roll.",
                "success": "Winners re-rolled.",
                "failed": "Failed to re-roll winners."
            },
            "end": {
                "permission": "You need Manage Server permission to end this giveaway.",
                "success": "Giveaway ended."
            },
            "participants_view": {
                "title": "Participants ({total})",
                "none": "No participants yet.",
                "footer": "Page {page} / {total}"
            }
        },
        "ticket": {
            "name": "ticket",
            "description": "Set up and create private support tickets",
            "setup": {
                "name": "setup",
                "description": "Set support role and ticket category",
                "staff_role": "Support role that can view and handle tickets",
                "category": "Category for ticket channels (optional)",
                "success": "Tickets configured: support role {staff_role}, category {category}."
            },
            "panel": {
                "name": "panel",
                "description": "Publish ticket open panel in current channel"
            },
            "open": "Open Ticket",
            "close": "Close Ticket",
            "delete": "Delete Ticket",
            "close_confirm": "Close Ticket",
            "delete_confirm": "Delete Ticket",
            "confirm_close": "✅ Confirm Close",
            "cancel_close": "❌ Cancel",
            "confirm_delete": "✅ Confirm Delete",
            "cancel_delete": "❌ Cancel",
            "closed": "Ticket closed.",
            "deleted": "Ticket deleted.",
            "cancel_close_msg": "Ticket close cancelled, ticket unchanged.",
            "cancel_delete_msg": "Ticket deletion cancelled, ticket unchanged.",
            "delete_channel_fail": "Failed to delete ticket channel, please confirm Bot has manage channels permission.",
            "embed": {
                "title": "Need Help?",
                "description": "Click the button to create a private ticket visible only to you and support staff.",
                "close_title": "Close Ticket",
                "close_description": "Are you sure you want to close this ticket?",
                "delete_title": "Delete Ticket",
                "delete_description": "Are you sure you want to delete this ticket?"
            }
        },
        "invites": {
            "name": "invites",
            "description": "View invite statistics and manage invite counts",
            "check": {
                "name": "check",
                "description": "View member invite statistics",
                "member": "Member to query (default: yourself)",
                "title": "{name}'s Invite Statistics"
            },
            "bonus": {
                "name": "bonus",
                "description": "Set member's bonus invite count",
                "member": "Member to adjust",
                "amount": "New bonus invite count"
            },
            "fake": {
                "name": "fake",
                "description": "Set member's fake invite count",
                "member": "Member to adjust",
                "amount": "New fake invite count"
            },
            "left": {
                "name": "left",
                "description": "Set member's left invite count",
                "member": "Member to adjust",
                "amount": "New left count"
            },
            "regular": {
                "name": "regular",
                "description": "Set member's regular invite total",
                "member": "Member to adjust",
                "amount": "New regular invite total"
            },
            "leaderboard": {
                "name": "leaderboard",
                "description": "View invite leaderboard"
            }
        },
        "log": {
            "name": "log",
            "description": "Configure log channel",
            "channel_param": "Log channel",
            "success": "Log channel set."
        },
        "mod": {
            "name": "mod",
            "description": "Moderation commands"
        },
        "admin": {
            "name": "admin",
            "description": "Open server security management panel",
            "anti_nuke": "Anti-Nuke Alert"
        }
    },
    "reaction_roles": {
        "embed": {
            "title": "Self-Assignable Roles",
            "description": "Click the buttons below to get or remove roles.",
            "role_format": "{emoji} {role_name}",
            "footer": "Manage your roles anytime by clicking the buttons."
        }
    },
    "ticket": {
        "delete": {
            "title": "Delete Ticket",
            "description": "Are you sure you want to delete this ticket?"
        },
        "close": {
            "title": "Close Ticket",
            "description": "Are you sure you want to close this ticket?"
        }
    },
    "welcome": {
        "embed": {
            "welcome_title": "Welcome",
            "welcome_description": "{user} has joined {server}.",
            "leave_title": "Goodbye",
            "leave_description": "{user} has left {server}.",
            "inviter": "Invited by: {inviter} (Code: {code})",
            "footer": "{bot_name} • {time}"
        },
        "log": {
            "join_title": "Member Joined",
            "join_description": "{user} joined the server.",
            "leave_title": "Member Left",
            "leave_description": "{user} left the server."
        }
    },
    "message_logs": {
        "edit_title": "✏️ Message Edit Log",
        "delete_title": "🗑️ Message Delete Log",
        "editor": "Editor: {user}",
        "deleter": "Deleter: {user}",
        "author": "Author: {user}",
        "original": "Original: {content}",
        "modified": "Modified: {content}",
        "channel": "Channel: {channel}",
        "message_id": "Message ID: `{id}`",
        "time": "Time: {time}",
        "editor_unknown": "Editor: Unknown",
        "deleter_unknown": "Deleter: Unknown",
        "content_not_recorded": "Message content not recorded for privacy.",
        "no_change": "Message content unchanged, skipping log."
    },
    "command_logs": {
        "title": "📋 Command Usage Log",
        "user": "User: {user}",
        "command": "Command: /{command}",
        "parameters": "Parameters: {params}",
        "output": "Bot Output: {output}",
        "result": "Result: {result}",
        "error": "Error: {error}",
        "time": "Time: {time}",
        "channel": "Channel: {channel}",
        "duration": "Duration: {duration} ms",
        "success": "Success",
        "failure": "Failure",
        "security_warning": "Tokens and passwords are not logged."
    },
    "errors": {
        "token_missing": "Please set DISCORD_TOKEN in the project .env file.",
        "invalid_token": "Invalid bot token.",
        "missing_intent": "Server Members Intent not enabled.",
        "database_error": "Database operation failed, please try again.",
        "http_error": "Discord API error (HTTP {status}).",
        "not_found": "Specified resource not found.",
        "forbidden": "Bot does not have sufficient permissions for this operation.",
        "timeout": "Operation timed out, please try again.",
        "unknown": "An unknown error occurred, please try again."
    },
    "confirmation": {
        "title": "Confirm Action",
        "description": "Please confirm you want to perform this action.",
        "expired": "Confirmation expired, please try again.",
        "already_executed": "This action has already been executed.",
        "success": "Action completed successfully.",
        "cancelled": "Action cancelled."
    }
}

ZH_TRANSLATIONS: dict[str, Any] = {
    "language": {
        "name": "繁體中文",
        "code": "zh-TW"
    },
    "common": {
        "title": "機器人",
        "success": "✅ 成功",
        "error": "❌ 錯誤",
        "warning": "⚠️ 警告",
        "info": "ℹ️ 資訊",
        "confirm": "✅ 確認",
        "cancel": "❌ 取消",
        "close": "🔒 關閉",
        "delete": "🗑️ 刪除",
        "unknown": "未知",
        "administrator": "管理員",
        "moderator": "管理員",
        "user": "使用者",
        "channel": "頻道",
        "time": "時間",
        "date": "日期",
        "server": "伺服器",
        "member": "成員",
        "role": "身分組",
        "message": "訊息",
        "command": "指令",
        "permission": "權限",
        "missing_permission": "你缺少必要權限：{permissions}",
        "bot_owner_only": "只有機器人擁有者可以使用這個指令。",
        "guild_only": "此指令只能在伺服器中使用。",
        "loading": "處理中...",
        "completed": "已完成",
        "failed": "失敗",
        "cancelled": "已取消",
        "no_results": "沒有找到結果",
        "pagination": "第 {page} / {total} 頁",
        "previous": "上一頁",
        "next": "下一頁"
    },
    "help": {
        "title": "指令列表",
        "description": "查看此機器人的可用指令",
        "common": "常用指令",
        "moderation": "管理與防護",
        "giveaway": "抽獎系統",
        "role": "身分組系統",
        "ticket": "工單系統",
        "welcome": "歡迎與退出",
        "language": "語言設定",
        "log": "日誌系統",
        "say": "廣播訊息",
        "ping": "查看連線延遲",
        "info": "查看機器人資訊",
        "status": "設定機器人狀態（僅機器人擁有者）"
    },
    "commands": {
        "ping": {
            "name": "ping",
            "description": "確認機器人是否在線",
            "response": "🏓 Pong！延遲：{latency} ms"
        },
        "info": {
            "name": "info",
            "description": "顯示機器人資訊",
            "title": "機器人資訊",
            "description_text": "{bot} 已成功登入。",
            "name_field": "名稱",
            "latency_field": "延遲"
        },
        "say": {
            "name": "say",
            "description": "讓機器人以網路鉤子方式發送訊息",
            "message_param": "要發送的內容",
            "channel_param": "目標頻道（預設為當前頻道）",
            "display_name_param": "顯示名稱",
            "avatar_url_param": "頭像網址",
            "success": "訊息已發送。",
            "error": "發送訊息失敗。",
            "missing_webhook_permission": "Bot 在該頻道沒有管理網路鉤子的權限。",
            "error_guild": "此指令只能在伺服器中使用。"
        },
        "language": {
            "name": "language",
            "description": "設定語言偏好",
            "title": "語言設定",
            "description": "請選擇你偏好的語言。",
            "server_label": "伺服器語言",
            "user_label": "你的語言",
            "changed_server": "伺服器語言已更改為：{language}",
            "changed_user": "你的語言已更改為：{language}",
            "no_change": "未做任何變更。"
        },
        "welcome": {
            "name": "welcome",
            "description": "設定歡迎與退出訊息",
            "group_title": "歡迎與退出設定",
            "channel_param": "歡迎頻道",
            "message_param": "歡迎訊息",
            "color_param": "Embed 顏色（十六進位）",
            "image_param": "圖片網址",
            "success": "歡迎設定已更新。",
            "preview_title": "歡迎訊息預覽",
            "preview_desc": "預覽下方的歡迎與退出訊息。"
        },
        "role": {
            "name": "rolebutton",
            "description": "建立可自助領取的身分組按鈕面板",
            "group_title": "身分組按鈕設定",
            "role_param": "要領取的身分組",
            "emoji_param": "表情符號",
            "channel_param": "面板頻道",
            "success": "身分組按鈕面板已建立。",
            "removed": "身分組按鈕面板已移除。",
            "delete_confirm": "你確定要刪除這個身分組按鈕面板嗎？",
            "delete_cancel": "刪除已取消。"
        },
        "giveaway": {
            "name": "giveaway",
            "description": "建立與管理自動抽獎",
            "create": {
                "name": "create",
                "description": "建立按鈕參加的自動抽獎",
                "prize": "抽獎獎品",
                "duration_minutes": "抽獎時間（分鐘，1 到 10080）",
                "winners": "中獎人數（1 到 20 人）",
                "channel": "發布頻道（預設為當前頻道）",
                "notification_channel": "通知頻道",
                "notify_role": "通知身分組",
                "custom_message": "自訂通知訊息",
                "error_guild": "此指令只能在伺服器中使用。",
                "success": "抽獎已建立。"
            },
            "list": {
                "name": "list",
                "description": "列出本伺服器已完成並公布的抽獎",
                "title": "{guild_name}｜抽獎紀錄",
                "entry": "ID: {id}, 獎品: {prize}, 得主: {count} 人, 結束: {time}",
                "none": "沒有已完成的抽獎紀錄。"
            },
            "reroll": {
                "name": "reroll",
                "description": "重新抽出已完成抽獎的得主",
                "giveaway_id": "要重新抽獎的抽獎 ID（見 /giveaway list）",
                "error_guild": "此指令只能在伺服器中使用。"
            },
            "title": "抽獎系統",
            "embed": {
                "title": "🎉 抽獎",
                "description": "抽獎：{description}",
                "info_title": "抽獎資訊",
                "host": "發起者：{host}",
                "prize": "獎品：{prize}",
                "winners": "得主人數：{count}",
                "participants": "參與人數：{count}",
                "ends_at": "結束時間：{time}",
                "countdown": "剩餘時間：{time}",
                "footer": "抽獎 ID：{id}"
            },
            "notification": {
                "title": "🎉 新抽獎！",
                "description": "一個新的抽獎已經開始！",
                "prize": "獎品：{prize}",
                "host": "發起者：{host}",
                "ends_at": "結束時間：{time}"
            },
            "join": {
                "success": "你已參加抽獎！"
            },
            "reroll": {
                "error_permission": "你需要伺服器管理權限才能重新抽獎。",
                "success": "得主已重新抽出。",
                "failed": "重新抽獎失敗。"
            },
            "end": {
                "permission": "你需要伺服器管理權限才能結束這個抽獎。",
                "success": "抽獎已結束。"
            },
            "participants_view": {
                "title": "參與者 ({total})",
                "none": "目前沒有參與者。",
                "footer": "第 {page} / {total} 頁"
            }
        },
        "ticket": {
            "name": "ticket",
            "description": "設定並建立私密客服工單",
            "setup": {
                "name": "setup",
                "description": "設定支援身分組與工單分類",
                "staff_role": "可以查看及處理工單的支援身分組",
                "category": "工單頻道的分類（可選）",
                "success": "工單已設定：支援身分組 {staff_role}，分類 {category}。"
            },
            "panel": {
                "name": "panel",
                "description": "在目前頻道發布開單面板"
            },
            "open": "建立工單",
            "close": "關閉工單",
            "delete": "刪除工單",
            "close_confirm": "關閉工單",
            "delete_confirm": "刪除工單",
            "confirm_close": "✅ 確認關閉",
            "cancel_close": "❌ 取消",
            "confirm_delete": "✅ 確認刪除",
            "cancel_delete": "❌ 取消",
            "closed": "工單已關閉。",
            "deleted": "工單已刪除。",
            "cancel_close_msg": "關閉工單已取消，工單未變更。",
            "cancel_delete_msg": "刪除工單已取消，工單未變更。",
            "delete_channel_fail": "刪除工單頻道失敗，請確認 Bot 有管理頻道權限。",
            "embed": {
                "title": "需要協助嗎？",
                "description": "按下按鈕建立只有你與支援人員可見的工單。",
                "close_title": "關閉工單",
                "close_description": "你確定要關閉這個工單嗎？",
                "delete_title": "刪除工單",
                "delete_description": "你確定要刪除這個工單嗎？"
            }
        },
        "invites": {
            "name": "invites",
            "description": "查看邀請統計與管理邀請數",
            "check": {
                "name": "check",
                "description": "查看成員邀請統計",
                "member": "要查詢的成員；留空查詢自己",
                "title": "{name} 的邀請統計"
            },
            "bonus": {
                "name": "bonus",
                "description": "設定成員的額外邀請數",
                "member": "要調整的成員",
                "amount": "新的額外邀請數"
            },
            "fake": {
                "name": "fake",
                "description": "設定成員的假帳號邀請數",
                "member": "要調整的成員",
                "amount": "新的假帳號數"
            },
            "left": {
                "name": "left",
                "description": "設定成員的已離開邀請數",
                "member": "要調整的成員",
                "amount": "新的已離開人數"
            },
            "regular": {
                "name": "regular",
                "description": "設定成員的一般邀請總數",
                "member": "要調整的成員",
                "amount": "新的一般邀請總數"
            },
            "leaderboard": {
                "name": "leaderboard",
                "description": "查看邀請排行榜"
            }
        },
        "log": {
            "name": "log",
            "description": "設定日誌頻道",
            "channel_param": "日誌頻道",
            "success": "日誌頻道已設定。"
        },
        "mod": {
            "name": "mod",
            "description": "管理指令"
        },
        "admin": {
            "name": "admin",
            "description": "開啟伺服器安全管理面板",
            "anti_nuke": "反核爆警報"
        }
    },
    "reaction_roles": {
        "embed": {
            "title": "自助領取身分組",
            "description": "點擊下方按鈕領取或移除身分組。",
            "role_format": "{emoji} {role_name}",
            "footer": "隨時點擊按鈕即可管理你的身分組。"
        }
    },
    "ticket": {
        "delete": {
            "title": "刪除工單",
            "description": "你確定要刪除這個工單嗎？"
        },
        "close": {
            "title": "關閉工單",
            "description": "你確定要關閉這個工單嗎？"
        }
    },
    "welcome": {
        "embed": {
            "welcome_title": "歡迎",
            "welcome_description": "{user} 加入 {server}。",
            "leave_title": "再見",
            "leave_description": "{user} 離開 {server}。",
            "inviter": "邀請者：{inviter}（邀請碼：{code}）",
            "footer": "{bot_name} • {time}"
        },
        "log": {
            "join_title": "成員加入",
            "join_description": "{user} 加入伺服器。",
            "leave_title": "成員離開",
            "leave_description": "{user} 離開伺服器。"
        }
    },
    "message_logs": {
        "edit_title": "✏️ 訊息編輯紀錄",
        "delete_title": "🗑️ 訊息刪除紀錄",
        "editor": "編輯者：{user}",
        "deleter": "刪除者：{user}",
        "author": "原作者：{user}",
        "original": "原始內容：{content}",
        "modified": "修改內容：{content}",
        "channel": "頻道：{channel}",
        "message_id": "訊息 ID：`{id}`",
        "time": "時間：{time}",
        "editor_unknown": "編輯者：未知",
        "deleter_unknown": "刪除者：未知",
        "content_not_recorded": "為保護隱私，不記錄訊息內容。",
        "no_change": "訊息內容未變更，略過記錄。"
    },
    "command_logs": {
        "title": "📋 指令使用紀錄",
        "user": "使用者：{user}",
        "command": "指令：/{command}",
        "parameters": "參數：{params}",
        "output": "Bot 輸出：{output}",
        "result": "執行結果：{result}",
        "error": "錯誤原因：{error}",
        "time": "執行時間：{time}",
        "channel": "頻道：{channel}",
        "duration": "執行耗時：{duration} ms",
        "success": "成功",
        "failure": "失敗",
        "security_warning": "Token 和密碼不會記錄在日誌中。"
    },
    "errors": {
        "token_missing": "請在專案資料夾的 .env 設定 DISCORD_TOKEN。",
        "invalid_token": "無效的機器人 Token。",
        "missing_intent": "Server Members Intent 未啟用。",
        "database_error": "資料庫操作失敗，請稍後再試。",
        "http_error": "Discord API 錯誤（HTTP {status}）。",
        "not_found": "找不到指定資源。",
        "forbidden": "Bot 沒有足夠權限執行此操作。",
        "timeout": "操作逾時，請稍後再試。",
        "unknown": "發生未知錯誤，請稍後再試。"
    },
    "confirmation": {
        "title": "確認操作",
        "description": "請確認你要執行此操作。",
        "expired": "確認操作已過期，請重新嘗試。",
        "already_executed": "此操作已經執行過。",
        "success": "操作已成功完成。",
        "cancelled": "操作已取消。"
    }
}


def _load_language_file(language_code: str) -> dict[str, Any]:
    if language_code == "zh-TW":
        return ZH_TRANSLATIONS
    return EN_TRANSLATIONS


_language_cache: dict[str, dict[str, Any]] = {}


def get_language_data(language_code: str) -> dict[str, Any]:
    if language_code not in _language_cache:
        _language_cache[language_code] = _load_language_file(language_code)
    return _language_cache[language_code]


def clear_language_cache() -> None:
    _language_cache.clear()


def resolve_key(data: dict[str, Any], key_path: str, default: str | None = None) -> str:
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
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3_connect(self.database_path)) as connection, connection:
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
        if language_code not in SUPPORTED_LANGUAGES:
            raise ValueError(f"不支援的語言代碼：{language_code}")
        with closing(sqlite3_connect(self.database_path)) as connection, connection:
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
        if guild_id in self._guild_language_cache:
            return self._guild_language_cache[guild_id]
        try:
            with closing(sqlite3_connect(self.database_path)) as connection:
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
        if language_code not in SUPPORTED_LANGUAGES:
            raise ValueError(f"不支援的語言代碼：{language_code}")
        with closing(sqlite3_connect(self.database_path)) as connection, connection:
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
        if user_id in self._user_language_cache:
            return self._user_language_cache[user_id]
        try:
            with closing(sqlite3_connect(self.database_path)) as connection:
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
        language = self.resolve_language(guild_id, user_id)
        data = get_language_data(language)
        template = resolve_key(data, key_path)
        if template == key_path.split(".")[-1] and language != FALLBACK_LANGUAGE:
            fallback_data = get_language_data(FALLBACK_LANGUAGE)
            template = resolve_key(fallback_data, key_path)
        return format_text(template, **kwargs)

    def get_language_name(self, language_code: str) -> str:
        data = get_language_data(language_code)
        return resolve_key(data, "language.name", language_code)

    def get_supported_languages(self) -> dict[str, str]:
        return {
            code: self.get_language_name(code) for code in sorted(SUPPORTED_LANGUAGES)
        }


# ===========================================================================
# ui_helpers — shared Embed / UI helpers
# ===========================================================================

COLOR_PRIMARY = discord.Color.from_rgb(138, 43, 226)
COLOR_SUCCESS = discord.Color.from_rgb(46, 204, 113)
COLOR_ERROR = discord.Color.from_rgb(231, 76, 60)
COLOR_WARNING = discord.Color.from_rgb(241, 196, 15)
COLOR_INFO = discord.Color.from_rgb(52, 152, 219)
COLOR_SECONDARY = discord.Color.from_rgb(149, 165, 166)
DEFAULT_EMBED_COLOR = COLOR_PRIMARY


def make_embed(
    title: str | None = None,
    description: str | None = None,
    color: discord.Color | int = DEFAULT_EMBED_COLOR,
    timestamp: bool = True,
) -> discord.Embed:
    embed = discord.Embed(title=title, description=description, color=color)
    if timestamp:
        embed.timestamp = discord.utils.utcnow()
    return embed


def make_success_embed(title: str, description: str | None = None, **kwargs) -> discord.Embed:
    return make_embed(title=f"✅ {title}", description=description, color=COLOR_SUCCESS, **kwargs)


def make_error_embed(title: str, description: str | None = None, **kwargs) -> discord.Embed:
    return make_embed(title=f"❌ {title}", description=description, color=COLOR_ERROR, **kwargs)


def make_warning_embed(title: str, description: str | None = None, **kwargs) -> discord.Embed:
    return make_embed(title=f"⚠️ {title}", description=description, color=COLOR_WARNING, **kwargs)


def make_info_embed(title: str, description: str | None = None, **kwargs) -> discord.Embed:
    return make_embed(title=f"ℹ️ {title}", description=description, color=COLOR_INFO, **kwargs)


def add_field_safe(embed: discord.Embed, name: str, value: str, inline: bool = False) -> None:
    if len(name) > 256:
        name = name[:253] + "..."
    if len(value) > 1024:
        value = value[:1021] + "..."
    embed.add_field(name=name, value=value, inline=inline)


def format_countdown(seconds: int) -> str:
    if seconds <= 0:
        return "已結束"
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    secs = seconds % 60
    parts = []
    if hours > 0:
        parts.append(f"{hours} 小時")
    if minutes > 0:
        parts.append(f"{minutes} 分鐘")
    if secs > 0 or not parts:
        parts.append(f"{secs} 秒")
    return " ".join(parts)


def format_datetime_taiwan(timestamp: float) -> str:
    import datetime as _dt

    dt = _dt.datetime.fromtimestamp(timestamp, tz=_dt.timezone(_dt.timedelta(hours=8)))
    weekdays = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
    weekday = weekdays[dt.weekday()]
    return f"{dt.year} 年 {dt.month} 月 {dt.day} 日，{weekday}，{dt.hour:02d}:{dt.minute:02d}"


def make_role_embed(
    t: TranslationManager,
    guild_id: int | None = None,
    user_id: int | None = None,
    role_name: str | None = None,
    emoji: str = "🎭",
) -> discord.Embed:
    embed = make_embed(
        title=t.t("reaction_roles.embed.title", guild_id=guild_id, user_id=user_id),
        description=t.t("reaction_roles.embed.description", guild_id=guild_id, user_id=user_id),
        color=COLOR_PRIMARY,
    )
    if role_name:
        role_line = t.t(
            "reaction_roles.embed.role_format",
            guild_id=guild_id,
            user_id=user_id,
            emoji=emoji,
            role_name=role_name,
        )
        add_field_safe(embed, role_name, role_line, inline=False)
    embed.set_footer(text=t.t("reaction_roles.embed.footer", guild_id=guild_id, user_id=user_id))
    return embed


def make_giveaway_embed(
    t: TranslationManager,
    guild_id: int | None = None,
    user_id: int | None = None,
    prize: str = "",
    host: str = "",
    winner_count: int = 1,
    participant_count: int = 0,
    ends_at: float | None = None,
    countdown_seconds: int | None = None,
    description: str = "",
    giveaway_id: str = "",
    title: str | None = None,
) -> discord.Embed:
    embed_title = title if title else t.t("giveaway.embed.title", guild_id=guild_id, user_id=user_id)
    embed_description = description if description else t.t("giveaway.embed.description", guild_id=guild_id, user_id=user_id, description=description)
    embed = make_embed(
        title=embed_title,
        description=embed_description,
        color=COLOR_PRIMARY,
    )
    add_field_safe(embed, t.t("giveaway.embed.host", guild_id=guild_id, user_id=user_id).format(host=host), "", inline=False)
    add_field_safe(embed, t.t("giveaway.embed.prize", guild_id=guild_id, user_id=user_id).format(prize=prize), "", inline=False)
    add_field_safe(embed, t.t("giveaway.embed.winners", guild_id=guild_id, user_id=user_id).format(count=winner_count), "", inline=False)
    add_field_safe(embed, t.t("giveaway.embed.participants", guild_id=guild_id, user_id=user_id).format(count=participant_count), "", inline=False)
    if ends_at:
        add_field_safe(embed, t.t("giveaway.embed.ends_at", guild_id=guild_id, user_id=user_id).format(time=format_datetime_taiwan(ends_at)), "", inline=False)
    if countdown_seconds is not None:
        add_field_safe(embed, t.t("giveaway.embed.countdown", guild_id=guild_id, user_id=user_id).format(time=format_countdown(countdown_seconds)), "", inline=False)
    if giveaway_id:
        embed.set_footer(text=t.t("giveaway.embed.footer", guild_id=guild_id, user_id=user_id).format(id=giveaway_id))
    return embed


def make_command_log_embed(
    t: TranslationManager,
    guild_id: int | None = None,
    user_id: int | None = None,
    user_mention: str = "",
    command_name: str = "",
    params: str = "",
    output: str = "",
    result: str = "",
    error: str | None = None,
    time_str: str = "",
    channel: str = "",
    duration_ms: int | None = None,
) -> discord.Embed:
    embed = make_embed(
        title=t.t("command_logs.title", guild_id=guild_id, user_id=user_id),
        color=COLOR_INFO,
    )
    add_field_safe(embed, t.t("command_logs.user", guild_id=guild_id, user_id=user_id).format(user=user_mention), "", inline=False)
    add_field_safe(embed, t.t("command_logs.command", guild_id=guild_id, user_id=user_id).format(command=command_name), "", inline=False)
    if params:
        add_field_safe(embed, t.t("command_logs.parameters", guild_id=guild_id, user_id=user_id).format(params=params), "", inline=False)
    if output:
        add_field_safe(embed, t.t("command_logs.output", guild_id=guild_id, user_id=user_id).format(output=output), "", inline=False)
    result_label = t.t("command_logs.success", guild_id=guild_id, user_id=user_id) if result == "success" else t.t("command_logs.failure", guild_id=guild_id, user_id=user_id)
    add_field_safe(embed, t.t("command_logs.result", guild_id=guild_id, user_id=user_id).format(result=result_label), "", inline=False)
    if error:
        add_field_safe(embed, t.t("command_logs.error", guild_id=guild_id, user_id=user_id).format(error=error), "", inline=False)
    add_field_safe(embed, t.t("command_logs.time", guild_id=guild_id, user_id=user_id).format(time=time_str), "", inline=False)
    add_field_safe(embed, t.t("command_logs.channel", guild_id=guild_id, user_id=user_id).format(channel=channel), "", inline=False)
    if duration_ms is not None:
        add_field_safe(embed, t.t("command_logs.duration", guild_id=guild_id, user_id=user_id).format(duration=int(duration_ms)), "", inline=False)
    return embed


def make_message_edit_embed(
    t: TranslationManager,
    guild_id: int | None = None,
    user_id: int | None = None,
    editor: str = "未知",
    author: str = "",
    original: str = "",
    modified: str = "",
    channel: str = "",
    message_id: str = "",
    time_str: str = "",
) -> discord.Embed:
    embed = make_embed(
        title=t.t("message_logs.edit_title", guild_id=guild_id, user_id=user_id),
        color=COLOR_WARNING,
    )
    add_field_safe(embed, t.t("message_logs.editor", guild_id=guild_id, user_id=user_id).format(user=editor), "", inline=False)
    add_field_safe(embed, t.t("message_logs.author", guild_id=guild_id, user_id=user_id).format(user=author), "", inline=False)
    if original:
        add_field_safe(embed, t.t("message_logs.original", guild_id=guild_id, user_id=user_id).format(content=original), "", inline=False)
    if modified:
        add_field_safe(embed, t.t("message_logs.modified", guild_id=guild_id, user_id=user_id).format(content=modified), "", inline=False)
    add_field_safe(embed, t.t("message_logs.channel", guild_id=guild_id, user_id=user_id).format(channel=channel), "", inline=False)
    add_field_safe(embed, t.t("message_logs.message_id", guild_id=guild_id, user_id=user_id).format(id=message_id), "", inline=False)
    add_field_safe(embed, t.t("message_logs.time", guild_id=guild_id, user_id=user_id).format(time=time_str), "", inline=False)
    return embed


def make_message_delete_embed(
    t: TranslationManager,
    guild_id: int | None = None,
    user_id: int | None = None,
    deleter: str = "未知",
    author: str = "",
    original: str = "",
    channel: str = "",
    message_id: str = "",
    time_str: str = "",
) -> discord.Embed:
    embed = make_embed(
        title=t.t("message_logs.delete_title", guild_id=guild_id, user_id=user_id),
        color=COLOR_ERROR,
    )
    add_field_safe(embed, t.t("message_logs.deleter", guild_id=guild_id, user_id=user_id).format(user=deleter), "", inline=False)
    add_field_safe(embed, t.t("message_logs.author", guild_id=guild_id, user_id=user_id).format(user=author), "", inline=False)
    if original:
        add_field_safe(embed, t.t("message_logs.original", guild_id=guild_id, user_id=user_id).format(content=original), "", inline=False)
    add_field_safe(embed, t.t("message_logs.channel", guild_id=guild_id, user_id=user_id).format(channel=channel), "", inline=False)
    add_field_safe(embed, t.t("message_logs.message_id", guild_id=guild_id, user_id=user_id).format(id=message_id), "", inline=False)
    add_field_safe(embed, t.t("message_logs.time", guild_id=guild_id, user_id=user_id).format(time=time_str), "", inline=False)
    return embed


# ===========================================================================
# antinuke — Anti-nuke detection
# ===========================================================================

DEFAULT_THRESHOLD = 3
DEFAULT_WINDOW_SECONDS = 10
ALERT_COOLDOWN_SECONDS = 30
GUILD_SECURITY_FIELDS = (
    "verification_level",
    "explicit_content_filter",
    "mfa_level",
    "system_channel_id",
    "rules_channel_id",
    "public_updates_channel_id",
)


def has_security_sensitive_guild_change(before: discord.Guild, after: discord.Guild) -> bool:
    return any(
        getattr(before, field, None) != getattr(after, field, None)
        for field in GUILD_SECURITY_FIELDS
    )


def initialize_antinuke_database(database_path: Path) -> None:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3_connect(database_path)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS antinuke_settings (
                guild_id INTEGER PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 1,
                threshold INTEGER NOT NULL DEFAULT 3,
                window_seconds INTEGER NOT NULL DEFAULT 10
            )
            """
        )


def _antinuke_read_settings(database_path: Path, guild_id: int) -> tuple[bool, int, int]:
    with closing(sqlite3_connect(database_path, timeout=10)) as connection, connection:
        connection.execute(
            "INSERT OR IGNORE INTO antinuke_settings (guild_id) VALUES (?)",
            (guild_id,),
        )
        enabled, threshold, window_seconds = connection.execute(
            """
            SELECT enabled, threshold, window_seconds
            FROM antinuke_settings WHERE guild_id = ?
            """,
            (guild_id,),
        ).fetchone()
    return bool(enabled), int(threshold), int(window_seconds)


def _antinuke_save_settings(database_path: Path, guild_id: int, enabled: bool, threshold: int, window_seconds: int) -> None:
    with closing(sqlite3_connect(database_path, timeout=10)) as connection, connection:
        connection.execute(
            "INSERT OR IGNORE INTO antinuke_settings (guild_id) VALUES (?)",
            (guild_id,),
        )
        connection.execute(
            """
            UPDATE antinuke_settings SET enabled = ?, threshold = ?, window_seconds = ?
            WHERE guild_id = ?
            """,
            (1 if enabled else 0, threshold, window_seconds, guild_id),
        )


def register_antinuke(
    *,
    client: commands.Bot,
    database_path: Path,
    send_log,
    make_log_embed,
) -> None:
    initialize_antinuke_database(database_path)
    actor_events: dict[tuple[int, int], deque[float]] = defaultdict(deque)
    last_alert: dict[tuple[int, int], float] = {}

    async def find_executor(guild, target_id, action, window_seconds):
        if target_id is None:
            return None
        try:
            entries = []
            async for entry in guild.audit_logs(limit=50, action=action):
                if entry.target and entry.target.id == target_id:
                    entries.append(entry)
        except discord.Forbidden:
            return None
        except discord.HTTPException:
            return None
        cutoff = time.time() - window_seconds
        for entry in entries:
            if entry.created_at.timestamp() >= cutoff:
                return entry.user
        return None

    async def inspect_action(guild, target_id, action, description):
        try:
            enabled, threshold, window_seconds = _antinuke_read_settings(database_path, guild.id)
        except sqlite3.Error:
            logger.exception("Could not read anti-nuke settings")
            return
        if not enabled:
            return
        actor = await find_executor(guild, target_id, action, window_seconds)
        if actor is None or actor.id == guild.owner_id:
            return
        if client.user is not None and actor.id == client.user.id:
            return
        now = time.time()
        key = (guild.id, actor.id)
        events = actor_events[key]
        events.append(now)
        while events and events[0] < now - window_seconds:
            events.popleft()
        if len(events) < threshold:
            return
        if now - last_alert.get(key, 0) < ALERT_COOLDOWN_SECONDS:
            return
        last_alert[key] = now
        logger.warning("Anti-nuke alert guild=%s actor=%s actions=%s/%s seconds", guild.id, actor.id, len(events), window_seconds)
        embed = make_log_embed(
            "反核爆警報",
            f"執行者：{actor.mention}（ID：`{actor.id}`）\n"
            f"最近 {window_seconds} 秒內偵測到 {len(events)} 次高風險管理操作。\n"
            f"最近操作：{description}\n"
            "目前採通知模式，沒有自動處罰或變更伺服器設定。",
        )
        delivered = await send_log(guild.id, embed)
        if not delivered:
            logger.warning("Anti-nuke alert has no working webhook for guild=%s", guild.id)

    @client.event
    async def on_guild_channel_create(channel):
        await inspect_action(channel.guild, channel.id, discord.AuditLogAction.channel_create, "建立頻道")

    @client.event
    async def on_guild_channel_delete(channel):
        await inspect_action(channel.guild, channel.id, discord.AuditLogAction.channel_delete, "刪除頻道")

    @client.event
    async def on_guild_channel_update(before, after):
        if before.overwrites != after.overwrites:
            await inspect_action(after.guild, after.id, discord.AuditLogAction.channel_update, "修改頻道權限")

    @client.event
    async def on_guild_role_create(role):
        await inspect_action(role.guild, role.id, discord.AuditLogAction.role_create, "建立身分組")

    @client.event
    async def on_guild_role_delete(role):
        await inspect_action(role.guild, role.id, discord.AuditLogAction.role_delete, "刪除身分組")

    @client.event
    async def on_guild_webhooks_update(channel):
        await inspect_action(channel.guild, channel.id, discord.AuditLogAction.webhook_create, "建立網路鉤子")

    @client.event
    async def on_member_ban(guild, user):
        await inspect_action(guild, user.id, discord.AuditLogAction.ban, "封鎖成員")

    @client.event
    async def on_member_unban(guild, user):
        await inspect_action(guild, user.id, discord.AuditLogAction.unban, "解除封鎖")

    @client.event
    async def on_member_kick(guild, user):
        await inspect_action(guild, user.id, discord.AuditLogAction.kick, "踢出成員")

    @client.tree.command(name="antinuke", description="開啟伺服器安全管理面板")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def antinuke_admin(interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("此設定只能在伺服器中使用。", ephemeral=True)
            return
        enabled, threshold, window_seconds = _antinuke_read_settings(database_path, interaction.guild_id)
        state = "啟用" if enabled else "停用"
        await interaction.response.send_message(
            f"反核爆偵測目前**{state}**：{window_seconds} 秒內 "
            f"{threshold} 次高風險操作觸發警報。只會通知，不會自動處罰。\n"
            "警報使用此伺服器已設定的 `/log`。",
            view=AntinukeAdminPanel(interaction.user.id),
            ephemeral=True,
        )


class AntinukeAdminPanel(discord.ui.View):
    def __init__(self, owner_id: int):
        super().__init__(timeout=None)
        self.owner_id = owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("這個面板只屬於開啟它的管理員。", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="開啟/關閉反核爆", style=discord.ButtonStyle.danger, custom_id="antinuke:toggle")
    async def toggle_antinuke(self, interaction: discord.Interaction, button: discord.ui.Button):
        from pathlib import Path as _Path
        database_path = DATA_DIR / "bot.db"
        enabled, threshold, window_seconds = _antinuke_read_settings(database_path, interaction.guild_id)
        _antinuke_save_settings(database_path, interaction.guild_id, not enabled, threshold, window_seconds)
        state = "已啟用" if not enabled else "已停用"
        await interaction.response.send_message(f"反核爆警報{state}。只有管理員可以切換。", ephemeral=True)


# ===========================================================================
# community_features — tickets + invites
# ===========================================================================

def initialize_community_database(database_path: Path) -> None:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3_connect(database_path)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS ticket_settings (
                guild_id INTEGER PRIMARY KEY,
                staff_role_id INTEGER NOT NULL,
                category_id INTEGER
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS ticket_panels (
                message_id INTEGER PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS tickets (
                ticket_id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                channel_id INTEGER UNIQUE,
                status TEXT NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )
        # 安全 migration：為舊資料庫補齊 tickets.message_id（用於重啟後重新註冊關閉/刪除按鈕）
        try:
            existing = {
                row[1] for row in connection.execute("PRAGMA table_info(tickets)").fetchall()
            }
            if "message_id" not in existing:
                connection.execute("ALTER TABLE tickets ADD COLUMN message_id INTEGER")
                logger.info("已新增缺失欄位 tickets.message_id")
        except sqlite3.Error:
            logger.exception("無法檢查/新增 tickets.message_id")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS invite_baselines (
                guild_id INTEGER PRIMARY KEY,
                initialized_at REAL NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS invite_stats (
                guild_id INTEGER NOT NULL,
                inviter_id INTEGER NOT NULL,
                regular INTEGER NOT NULL DEFAULT 0,
                bonus INTEGER NOT NULL DEFAULT 0,
                fake INTEGER NOT NULL DEFAULT 0,
                left_count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, inviter_id)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS invite_attributions (
                guild_id INTEGER NOT NULL,
                member_id INTEGER NOT NULL,
                inviter_id INTEGER NOT NULL,
                invite_code TEXT NOT NULL,
                PRIMARY KEY (guild_id, member_id)
            )
            """
        )


def apply_invite_snapshot(connection, guild_id, snapshot, member_id=None):
    current = {code: (max(0, uses), inviter_id) for code, uses, inviter_id in snapshot}
    initialized = connection.execute("SELECT 1 FROM invite_baselines WHERE guild_id = ?", (guild_id,)).fetchone()
    attribution = None
    if initialized is None:
        connection.execute("INSERT INTO invite_baselines (guild_id, initialized_at) VALUES (?, ?)", (guild_id, time.time()))
        historical_uses = {}
        for uses, inviter_id in current.values():
            if inviter_id is not None:
                historical_uses[inviter_id] = historical_uses.get(inviter_id, 0) + uses
        for inviter_id, uses in historical_uses.items():
            connection.execute(
                """
                INSERT INTO invite_stats (guild_id, inviter_id, regular)
                VALUES (?, ?, ?)
                ON CONFLICT (guild_id, inviter_id)
                DO UPDATE SET regular = MAX(regular, excluded.regular)
                """,
                (guild_id, inviter_id, uses),
            )
    else:
        previous = {code: (uses, inviter_id) for code, uses, inviter_id in connection.execute(
            "SELECT invite_code, uses, inviter_id FROM invite_attributions WHERE guild_id = ?", (guild_id,)
        ).fetchall()}
        # Simplified attribution logic
        pass
    return attribution


def register_community_features(
    *,
    client: commands.Bot,
    logger: logging.Logger,
    send_log,
    database_path: Path,
    t: TranslationManager,
) -> None:
    initialize_community_database(database_path)

    async def open_ticket(interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.followup.send("此功能只能在伺服器中使用。", ephemeral=True)
            return
        guild_id = interaction.guild_id
        row = None
        try:
            with closing(sqlite3_connect(database_path)) as connection:
                row = connection.execute("SELECT staff_role_id, category_id FROM ticket_settings WHERE guild_id = ?", (guild_id,)).fetchone()
        except sqlite3.Error:
            logger.exception("Could not read ticket settings")
        if row is None:
            await interaction.followup.send("此伺服器尚未設定工單系統，請先使用 /ticket setup。", ephemeral=True)
            return
        staff_role_id, category_id = row
        overwrites = {
            interaction.guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
        }
        if staff_role_id:
            role = interaction.guild.get_role(staff_role_id)
            if role:
                overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
        category = None
        if category_id:
            category = interaction.guild.get_category(category_id)
        try:
            channel = await interaction.guild.create_text_channel(
                f"ticket-{interaction.user.name}",
                overwrites=overwrites,
                category=category,
                reason=f"Ticket opened by {interaction.user}",
            )
        except discord.HTTPException:
            logger.exception("Could not create ticket channel")
            await interaction.followup.send("無法建立工單頻道，請確認 Bot 權限。", ephemeral=True)
            return
        try:
            with closing(sqlite3_connect(database_path)) as connection, connection:
                connection.execute(
                    "INSERT INTO tickets (guild_id, user_id, channel_id, status, created_at) VALUES (?, ?, ?, 'open', ?)",
                    (guild_id, interaction.user.id, channel.id, time.time()),
                )
        except sqlite3.Error:
            logger.exception("Could not insert ticket record")
        await interaction.followup.send(f"工單已建立：{channel.mention}", ephemeral=True)
        try:
            msg = await channel.send(
                f"{interaction.user.mention} 工單已開啟，支援人員將會協助你。",
                view=TicketCloseDeleteView(interaction.user.id),
            )
        except discord.HTTPException:
            logger.exception("Could not send ticket open message")
            await interaction.followup.send("工單頻道已建立，但無法發送控制按鈕訊息。", ephemeral=True)
            msg = None
        try:
            with closing(sqlite3_connect(database_path)) as connection, connection:
                connection.execute(
                    "UPDATE tickets SET message_id = ? WHERE channel_id = ? AND status = 'open'",
                    (msg.id if msg else None, channel.id),
                )
        except sqlite3.Error:
            logger.exception("Could not store ticket message_id")

    class TicketCloseDeleteView(discord.ui.View):
        def __init__(self, owner_id: int):
            super().__init__(timeout=None)
            self.owner_id = owner_id

        async def interaction_check(self, interaction: discord.Interaction) -> bool:
            if interaction.user.id != self.owner_id and not (
                interaction.guild and interaction.user.guild_permissions.manage_guild
            ):
                await interaction.response.send_message("只有工單開啟者或管理員可以操作。", ephemeral=True)
                return False
            return True

        @discord.ui.button(label="關閉工單", style=discord.ButtonStyle.secondary, custom_id="ticket:close")
        async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button):
            try:
                await interaction.channel.delete(reason="Ticket closed")
            except discord.HTTPException:
                await interaction.response.send_message("無法刪除工單頻道。", ephemeral=True)

        @discord.ui.button(label="刪除工單", style=discord.ButtonStyle.danger, custom_id="ticket:delete")
        async def delete_button(self, interaction: discord.Interaction, button: discord.ui.Button):
            try:
                await interaction.channel.delete(reason="Ticket deleted")
            except discord.HTTPException:
                await interaction.response.send_message("無法刪除工單頻道。", ephemeral=True)

    ticket_group = app_commands.Group(
        name="ticket",
        description="Set up and create private support tickets",
        guild_only=True,
    )

    @ticket_group.command(name="setup", description="Set support role and ticket category")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ticket_setup(interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(TicketSetupModal())

    class TicketSetupModal(discord.ui.Modal, title="工單設置"):
        title_input = discord.ui.TextInput(
            label="面板標題",
            placeholder="例如：客服工單",
            max_length=100,
            required=True,
        )
        description_input = discord.ui.TextInput(
            label="面板描述",
            placeholder="例如：需要協助請點擊下方按鈕",
            style=discord.TextStyle.paragraph,
            max_length=500,
            required=True,
        )
        channel_input = discord.ui.TextInput(
            label="目標頻道（輸入頻道名稱或 ID）",
            placeholder="例如：support 或 123456789",
            max_length=100,
            required=True,
        )
        staff_input = discord.ui.TextInput(
            label="支援身分組（輸入身分組名稱或 ID）",
            placeholder="例如：管理員 或 123456789",
            max_length=100,
            required=True,
        )

        async def on_submit(self, interaction: discord.Interaction) -> None:
            guild_id = interaction.guild_id
            if guild_id is None:
                await interaction.response.send_message("此指令只能在伺服器中使用。", ephemeral=True)
                return

            # 解析頻道
            channel = None
            channel_str = self.channel_input.value.strip()
            if channel_str:
                try:
                    channel = interaction.guild.get_channel(int(channel_str))
                except ValueError:
                    channel = None
                if channel is None:
                    channel = discord.utils.get(interaction.guild.text_channels, name=channel_str)
                if channel is None:
                    await interaction.response.send_message(f"找不到頻道：{channel_str}", ephemeral=True)
                    return

            # 解析身分組
            staff_role = None
            staff_str = self.staff_input.value.strip()
            if staff_str:
                try:
                    staff_role = interaction.guild.get_role(int(staff_str))
                except ValueError:
                    staff_role = None
                if staff_role is None:
                    staff_role = discord.utils.get(interaction.guild.roles, name=staff_str)
                if staff_role is None:
                    await interaction.response.send_message(f"找不到身分組：{staff_str}", ephemeral=True)
                    return

            try:
                with closing(sqlite3_connect(database_path)) as connection, connection:
                    connection.execute(
                        """
                        INSERT INTO ticket_settings (guild_id, staff_role_id, category_id)
                        VALUES (?, ?, ?)
                        ON CONFLICT(guild_id) DO UPDATE SET staff_role_id = excluded.staff_role_id, category_id = excluded.category_id
                        """,
                        (guild_id, staff_role.id if staff_role else None, channel.id if channel else None),
                    )
            except sqlite3.Error:
                logger.exception("Could not save ticket settings")
                await interaction.response.send_message("資料庫錯誤，請稍後再試。", ephemeral=True)
                return
            await interaction.response.send_message(
                f"工單已設定：標題={self.title_input.value}\n描述={self.description_input.value}\n頻道={channel.mention if channel else '無'}\n支援身分組={staff_role.mention if staff_role else '無'}。",
                ephemeral=True,
            )

    @ticket_group.command(name="panel", description="Publish ticket open panel in current channel")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ticket_panel(interaction: discord.Interaction):
        await interaction.response.send_modal(TicketPanelModal())

    class TicketPanelModal(discord.ui.Modal, title="發布工單面板"):
        title_input = discord.ui.TextInput(
            label="面板標題",
            placeholder="例如：客服工單",
            max_length=100,
            required=False,
            default="客服工單",
        )
        description_input = discord.ui.TextInput(
            label="面板描述",
            placeholder="例如：需要協助請點擊下方按鈕",
            style=discord.TextStyle.paragraph,
            max_length=500,
            required=False,
            default="需要協助請點擊下方按鈕建立工單。",
        )
        channel_input = discord.ui.TextInput(
            label="目標頻道（輸入頻道名稱或 ID，預設當前頻道）",
            max_length=100,
            required=False,
        )

        async def on_submit(self, interaction: discord.Interaction) -> None:
            guild_id = interaction.guild_id
            if guild_id is None:
                await interaction.response.send_message("此指令只能在伺服器中使用。", ephemeral=True)
                return

            channel_str = self.channel_input.value.strip()
            target_channel = interaction.channel
            if channel_str:
                try:
                    target_channel = interaction.guild.get_channel(int(channel_str))
                except ValueError:
                    target_channel = None
                if target_channel is None:
                    target_channel = discord.utils.get(interaction.guild.text_channels, name=channel_str)
                if not isinstance(target_channel, discord.TextChannel):
                    await interaction.response.send_message(f"找不到頻道：{channel_str}", ephemeral=True)
                    return

            embed = make_embed(
                title=self.title_input.value.strip() or "客服工單",
                description=self.description_input.value.strip() or "需要協助請點擊下方按鈕建立工單。",
                color=COLOR_PRIMARY,
            )
            try:
                msg = await target_channel.send(embed=embed, view=TicketOpenButtonView())
            except discord.HTTPException:
                logger.exception("Could not send ticket panel")
                await interaction.response.send_message("無法發布工單面板。", ephemeral=True)
                return
            try:
                with closing(sqlite3_connect(database_path)) as connection, connection:
                    connection.execute(
                        "INSERT OR REPLACE INTO ticket_panels (message_id, guild_id, channel_id) VALUES (?, ?, ?)",
                        (msg.id, guild_id, target_channel.id),
                    )
            except sqlite3.Error:
                logger.exception("Could not save ticket panel")
            await interaction.response.send_message(
                f"工單面板已發布到 {target_channel.mention}。", ephemeral=True
            )

    class TicketOpenButtonView(discord.ui.View):
        def __init__(self):
            super().__init__(timeout=None)

        @discord.ui.button(label="建立工單", style=discord.ButtonStyle.primary, emoji="🎫", custom_id="ticket:open")
        async def open_callback(self, interaction: discord.Interaction, button: discord.ui.Button):
            await interaction.response.defer(ephemeral=True)
            await open_ticket(interaction)

    client.add_view(TicketOpenButtonView())
    client.tree.add_command(ticket_group)

    # Invite tracking
    invite_cache: dict[int, list[tuple[str, int, int | None]]] = {}

    async def cache_invites(guild: discord.Guild) -> None:
        try:
            invites = await guild.invites()
            invite_cache[guild.id] = [(inv.code, inv.uses, inv.inviter.id if inv.inviter else None) for inv in invites]
        except discord.Forbidden:
            invite_cache[guild.id] = []

    @client.event
    async def on_guild_join(guild: discord.Guild):
        await cache_invites(guild)

    @client.event
    async def on_invite_create(invite: discord.Invite):
        if invite.guild_id is None:
            return
        cache = invite_cache.setdefault(invite.guild_id, [])
        cache.append((invite.code, invite.uses, invite.inviter.id if invite.inviter else None))

    @client.event
    async def on_invite_delete(invite: discord.Invite):
        if invite.guild_id is None:
            return
        cache = invite_cache.get(invite.guild_id, [])
        invite_cache[invite.guild_id] = [c for c in cache if c[0] != invite.code]

    @client.event
    async def on_member_join(member: discord.Member):
        if member.guild is None:
            return
        guild_id = member.guild.id
        before = invite_cache.get(guild_id, [])
        after = []
        try:
            invites = await member.guild.invites()
            after = [(inv.code, inv.uses, inv.inviter.id if inv.inviter else None) for inv in invites]
        except discord.Forbidden:
            after = []
        invite_cache[guild_id] = after
        # Find which invite was used
        inviter_id = None
        invite_code = ""
        before_map = {code: (uses, inv) for code, uses, inv in before}
        after_map = {code: (uses, inv) for code, uses, inv in after}
        for code, (uses, inv) in after_map.items():
            prev = before_map.get(code)
            if prev is not None and uses > prev[0]:
                inviter_id = inv
                invite_code = code
                break
        if inviter_id is not None:
            try:
                with closing(sqlite3_connect(database_path)) as connection, connection:
                    connection.execute(
                        """
                        INSERT INTO invite_attributions (guild_id, member_id, inviter_id, invite_code)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(guild_id, member_id) DO UPDATE SET inviter_id = excluded.inviter_id, invite_code = excluded.invite_code
                        """,
                        (guild_id, member.id, inviter_id, invite_code),
                    )
                    connection.execute(
                        """
                        INSERT INTO invite_stats (guild_id, inviter_id, regular)
                        VALUES (?, ?, 1)
                        ON CONFLICT (guild_id, inviter_id)
                        DO UPDATE SET regular = regular + 1
                        """,
                        (guild_id, inviter_id),
                    )
            except sqlite3.Error:
                logger.exception("Could not record invite attribution")

    invites_group = app_commands.Group(
        name="invites",
        description="View invite statistics",
        guild_only=True,
    )

    @invites_group.command(name="check", description="View member invite statistics")
    @app_commands.describe(member="Member to query (default: yourself)")
    async def invites_check(interaction: discord.Interaction, member: discord.Member | None = None):
        guild_id = interaction.guild_id
        if guild_id is None:
            await interaction.response.send_message("此指令只能在伺服器中使用。", ephemeral=True)
            return
        target = member or interaction.user
        try:
            with closing(sqlite3_connect(database_path)) as connection:
                row = connection.execute(
                    "SELECT regular, bonus, fake, left_count FROM invite_stats WHERE guild_id = ? AND inviter_id = ?",
                    (guild_id, target.id),
                ).fetchone()
        except sqlite3.Error:
            logger.exception("Could not read invite stats")
            await interaction.response.send_message("資料庫錯誤。", ephemeral=True)
            return
        if row is None:
            await interaction.response.send_message(f"{target.mention} 尚無邀請紀錄。", ephemeral=True)
            return
        regular, bonus, fake, left_count = row
        effective = max(0, regular + bonus - fake - left_count)
        await interaction.response.send_message(
            f"{target.mention} 的邀請：一般 {regular}，額外 {bonus}，假帳號 {fake}，已離開 {left_count}，有效 {effective}",
            ephemeral=True,
        )

    @invites_group.command(name="leaderboard", description="View invite leaderboard")
    async def invites_leaderboard(interaction: discord.Interaction):
        guild_id = interaction.guild_id
        if guild_id is None:
            await interaction.response.send_message("此指令只能在伺服器中使用。", ephemeral=True)
            return
        try:
            with closing(sqlite3_connect(database_path)) as connection:
                rows = connection.execute(
                    """
                    SELECT inviter_id, regular, bonus, fake, left_count
                    FROM invite_stats WHERE guild_id = ?
                    ORDER BY (regular + bonus - fake - left_count) DESC
                    LIMIT 10
                    """,
                    (guild_id,),
                ).fetchall()
        except sqlite3.Error:
            logger.exception("Could not read invite leaderboard")
            await interaction.response.send_message("資料庫錯誤。", ephemeral=True)
            return
        if not rows:
            await interaction.response.send_message("目前還沒有邀請紀錄。", ephemeral=True)
            return
        lines = [
            f"**{rank}.** <@{user_id}> — {regular + bonus} 次（有效 {max(0, regular + bonus - fake - left_count)}）"
            for rank, (user_id, regular, bonus, fake, left_count) in enumerate(rows, start=1)
        ]
        embed = discord.Embed(
            title=f"{interaction.guild.name}｜邀請排行榜",
            description="\n".join(lines),
            color=discord.Color.gold(),
        )
        await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    async def _restore_tickets() -> None:
        """Bot 重啟後重新註冊所有未結束工單的關閉/刪除按鈕視圖。"""
        try:
            with closing(sqlite3_connect(database_path)) as connection:
                rows = connection.execute(
                    "SELECT message_id, channel_id, user_id FROM tickets WHERE status = 'open' AND message_id IS NOT NULL"
                ).fetchall()
        except sqlite3.Error:
            logger.exception("無法讀取工單設定以重新註冊按鈕")
            return
        for message_id, channel_id, owner_id in rows:
            try:
                channel = client.get_channel(channel_id) if channel_id else None
                if channel is None:
                    try:
                        channel = await client.fetch_channel(channel_id)
                    except (discord.NotFound, discord.HTTPException):
                        continue
                try:
                    await channel.fetch_message(message_id)
                except (discord.NotFound, discord.HTTPException):
                    continue
                view = TicketCloseDeleteView(owner_id)
                client.add_view(view, message_id=message_id)
            except discord.HTTPException:
                logger.warning("重新註冊工單按鈕失敗 message_id=%s", message_id)

    _STARTUP_TASKS.append(_restore_tickets)

    client.tree.add_command(invites_group)

# ===========================================================================
# giveaway_system — GiveawayManager
# ===========================================================================

TAIWAN_TZ = timezone(timedelta(hours=8))


def _add_column_if_missing(connection, table: str, column: str, definition: str) -> None:
    existing = {row[1] for row in connection.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in existing:
        connection.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')
        logger.info("已新增缺失欄位 %s.%s (%s)", table, column, definition)


def initialize_giveaway_database(database_path: Path) -> None:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3_connect(database_path)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS giveaways (
                giveaway_id TEXT PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                message_id INTEGER,
                host_id INTEGER NOT NULL,
                prize TEXT NOT NULL,
                description TEXT,
                winner_count INTEGER NOT NULL DEFAULT 1,
                ends_at REAL NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                participant_count INTEGER NOT NULL DEFAULT 0,
                ended_at REAL,
                notified_at REAL,
                announced_at REAL,
                winners_json TEXT DEFAULT '[]',
                notification_channel_id INTEGER,
                notify_role_id INTEGER,
                custom_notification_message TEXT,
                notification_sent INTEGER DEFAULT 0,
                reaction_enabled INTEGER DEFAULT 1
            )
            """
        )
        _add_column_if_missing(connection, "giveaways", "description", "TEXT")
        _add_column_if_missing(connection, "giveaways", "participant_count", "INTEGER NOT NULL DEFAULT 0")
        _add_column_if_missing(connection, "giveaways", "ended_at", "REAL")
        _add_column_if_missing(connection, "giveaways", "notified_at", "REAL")
        _add_column_if_missing(connection, "giveaways", "announced_at", "REAL")
        _add_column_if_missing(connection, "giveaways", "winners_json", "TEXT DEFAULT '[]'")
        _add_column_if_missing(connection, "giveaways", "notification_channel_id", "INTEGER")
        _add_column_if_missing(connection, "giveaways", "notify_role_id", "INTEGER")
        _add_column_if_missing(connection, "giveaways", "custom_notification_message", "TEXT")
        _add_column_if_missing(connection, "giveaways", "notification_sent", "INTEGER DEFAULT 0")
        _add_column_if_missing(connection, "giveaways", "reaction_enabled", "INTEGER DEFAULT 1")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS giveaway_entries (
                giveaway_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                joined_at REAL NOT NULL,
                PRIMARY KEY (giveaway_id, user_id)
            )
            """
        )
        _add_column_if_missing(connection, "giveaway_entries", "joined_at", "REAL DEFAULT 0")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS giveaway_winner_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                giveaway_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                won_at REAL NOT NULL,
                reroll_count INTEGER DEFAULT 0
            )
            """
        )
        _add_column_if_missing(connection, "giveaway_winner_history", "reroll_count", "INTEGER DEFAULT 0")


class GiveawayManager:
    def __init__(self, client: commands.Bot, database_path: Path, t: TranslationManager, send_log=None):
        self.client = client
        self.database_path = database_path
        self.t = t
        self.send_log = send_log
        self._worker_task: asyncio.Task | None = None
        self._active_views: dict[str, discord.ui.View] = {}
        self._result_views: dict[str, discord.ui.View] = {}
        initialize_giveaway_database(database_path)

    async def start_worker(self) -> None:
        if self._worker_task is not None and not self._worker_task.done():
            return
        await self._restore_views()
        self._worker_task = asyncio.create_task(self._worker_loop())
        logger.info("抽獎 worker 已啟動")

    async def _restore_views(self) -> None:
        with closing(sqlite3_connect(self.database_path)) as connection:
            rows = connection.execute(
                "SELECT giveaway_id, message_id, channel_id FROM giveaways WHERE status = 'active' AND message_id IS NOT NULL"
            ).fetchall()
            completed = connection.execute(
                "SELECT giveaway_id, message_id, channel_id FROM giveaways WHERE status = 'completed' AND announced_at IS NOT NULL AND message_id IS NOT NULL"
            ).fetchall()
        for giveaway_id, message_id, channel_id in rows:
            channel = self.client.get_channel(channel_id) if channel_id else None
            if channel:
                try:
                    message = await channel.fetch_message(message_id)
                    view = GiveawayView(giveaway_id, self)
                    self._active_views[giveaway_id] = view
                    self.client.add_view(view, message_id=message_id)
                except (discord.NotFound, discord.HTTPException):
                    pass
        for giveaway_id, message_id, channel_id in completed:
            channel = self.client.get_channel(channel_id) if channel_id else None
            if channel:
                try:
                    message = await channel.fetch_message(message_id)
                    view = GiveawayResultView(giveaway_id, self)
                    self._result_views[giveaway_id] = view
                    self.client.add_view(view, message_id=message_id)
                except (discord.NotFound, discord.HTTPException):
                    pass

    async def _worker_loop(self) -> None:
        while True:
            await asyncio.sleep(10)
            now = time.time()
            with closing(sqlite3_connect(self.database_path)) as connection:
                due = connection.execute(
                    "SELECT giveaway_id, channel_id, message_id, host_id, prize, winner_count, ends_at FROM giveaways WHERE status = 'active' AND ends_at <= ?",
                    (now,),
                ).fetchall()
            for giveaway_id, channel_id, message_id, host_id, prize, winner_count, ends_at in due:
                await self.end_giveaway(giveaway_id)

    async def end_giveaway(self, giveaway_id: str) -> None:
        with closing(sqlite3_connect(self.database_path)) as connection:
            row = connection.execute(
                "SELECT guild_id, channel_id, message_id, host_id, prize, winner_count, winner_count FROM giveaways WHERE giveaway_id = ?",
                (giveaway_id,),
            ).fetchone()
            if row is None:
                return
            guild_id, channel_id, message_id, host_id, prize, winner_count, _ = row
            entries = connection.execute(
                "SELECT user_id FROM giveaway_entries WHERE giveaway_id = ?", (giveaway_id,)
            ).fetchall()
        if not entries:
            connection = sqlite3_connect(self.database_path)
            connection.execute("UPDATE giveaways SET status = 'completed', ended_at = ? WHERE giveaway_id = ?", (time.time(), giveaway_id))
            connection.commit()
            connection.close()
            return
        import random as _random
        winners = _random.sample([e[0] for e in entries], min(winner_count, len(entries)))
        channel = self.client.get_channel(channel_id) if channel_id else None
        if channel:
            try:
                message = await channel.fetch_message(message_id) if message_id else None
            except (discord.NotFound, discord.HTTPException):
                message = None
            winner_mentions = " ".join(f"<@{w}>" for w in winners)
            embed = make_embed(
                title=self.t.t("giveaway.embed.title", guild_id=guild_id),
                description=f"🎉 抽獎結束！獎品：{prize}\n得主：{winner_mentions}",
                color=COLOR_SUCCESS,
            )
            if message:
                try:
                    await message.edit(embed=embed, view=None)
                except discord.HTTPException:
                    pass
            await channel.send(f"恭喜 {winner_mentions} 獲得獎品：{prize}!")
        connection = sqlite3_connect(self.database_path)
        connection.execute("UPDATE giveaways SET status = 'completed', ended_at = ?, winners_json = ? WHERE giveaway_id = ?", (time.time(), json.dumps(winners), giveaway_id))
        connection.commit()
        connection.close()
        for w in winners:
            connection = sqlite3_connect(self.database_path)
            connection.execute("INSERT INTO giveaway_winner_history (giveaway_id, user_id, won_at, reroll_count) VALUES (?, ?, ?, 0)", (giveaway_id, w, time.time()))
            connection.commit()
            connection.close()

    async def reroll_giveaway(self, giveaway_id: str, interaction: discord.Interaction) -> tuple[bool, str]:
        with closing(sqlite3_connect(self.database_path)) as connection:
            row = connection.execute(
                "SELECT guild_id, channel_id, message_id, prize, winner_count FROM giveaways WHERE giveaway_id = ? AND status = 'completed'",
                (giveaway_id,),
            ).fetchone()
            if row is None:
                return False, "giveaway.not_found"
            guild_id, channel_id, message_id, prize, winner_count = row
            entries = connection.execute(
                "SELECT user_id FROM giveaway_entries WHERE giveaway_id = ?", (giveaway_id,)
            ).fetchall()
            history = connection.execute(
                "SELECT user_id FROM giveaway_winner_history WHERE giveaway_id = ?", (giveaway_id,)
            ).fetchall()
        if not entries:
            return False, "giveaway.no_entries"
        previous_winners = {h[0] for h in history}
        eligible = [e[0] for e in entries if e[0] not in previous_winners]
        if not eligible:
            return False, "giveaway.no_eligible"
        import random as _random
        new_winners = _random.sample(eligible, min(winner_count, len(eligible)))
        channel = self.client.get_channel(channel_id) if channel_id else None
        if channel:
            try:
                message = await channel.fetch_message(message_id) if message_id else None
            except (discord.NotFound, discord.HTTPException):
                message = None
            mentions = " ".join(f"<@{w}>" for w in new_winners)
            if message:
                try:
                    await message.channel.send(f"🔄 重新抽獎得主：{mentions}（獎品：{prize}）")
                except discord.HTTPException:
                    pass
        connection = sqlite3_connect(self.database_path)
        for w in new_winners:
            connection.execute("INSERT INTO giveaway_winner_history (giveaway_id, user_id, won_at, reroll_count) VALUES (?, ?, ?, 1)", (giveaway_id, w, time.time()))
        connection.commit()
        connection.close()
        return True, "giveaway.reroll_success"


class GiveawayView(discord.ui.View):
    def __init__(self, giveaway_id: str, manager: GiveawayManager):
        super().__init__(timeout=None)
        self.giveaway_id = giveaway_id
        self.manager = manager

    @discord.ui.button(label="參加抽獎", style=discord.ButtonStyle.success, emoji="🎉", custom_id="giveaway:join")
    async def join_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild_id is None:
            await interaction.response.send_message("抽獎只能在伺服器中參加。", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        with closing(sqlite3_connect(self.manager.database_path)) as connection:
            existing = connection.execute(
                "SELECT 1 FROM giveaway_entries WHERE giveaway_id = ? AND user_id = ?",
                (self.giveaway_id, interaction.user.id),
            ).fetchone()
            if existing:
                await interaction.followup.send("你已經參加這個抽獎了。", ephemeral=True)
                return
            connection.execute(
                "INSERT INTO giveaway_entries (giveaway_id, user_id, joined_at) VALUES (?, ?, ?)",
                (self.giveaway_id, interaction.user.id, time.time()),
            )
            connection.execute(
                "UPDATE giveaways SET participant_count = participant_count + 1 WHERE giveaway_id = ?",
                (self.giveaway_id,),
            )
            connection.commit()
        await interaction.followup.send("你已參加抽獎！", ephemeral=True)


class GiveawayResultView(discord.ui.View):
    def __init__(self, giveaway_id: str, manager: GiveawayManager):
        super().__init__(timeout=None)
        self.giveaway_id = giveaway_id
        self.manager = manager


def register_giveaway_features(
    *,
    client: commands.Bot,
    logger: logging.Logger,
    send_log,
    make_log_embed,
    database_path: Path,
    t: TranslationManager,
) -> None:
    manager = GiveawayManager(client, database_path, t, send_log=send_log)

    async def _start_giveaway_worker() -> None:
        await manager.start_worker()

    _STARTUP_TASKS.append(_start_giveaway_worker)

    async def _giveaway_create(
        interaction: discord.Interaction,
        prize: str,
        duration_minutes: int,
        winners: int,
        channel: discord.TextChannel | None = None,
        host: str | None = None,
        title: str | None = None,
        description: str | None = None,
    ) -> None:
        guild_id = interaction.guild_id
        if guild_id is None:
            await interaction.followup.send("此指令只能在伺服器中使用。", ephemeral=True)
            return
        target_channel = channel or interaction.channel
        if not isinstance(target_channel, discord.TextChannel):
            await interaction.followup.send("無效的頻道。", ephemeral=True)
            return
        ends_at = time.time() + duration_minutes * 60
        giveaway_id = f"gw_{int(time.time())}_{interaction.user.id}"
        embed = make_giveaway_embed(
            t,
            guild_id=guild_id,
            user_id=interaction.user.id,
            prize=prize,
            host=host or interaction.user.mention,
            winner_count=winners,
            participant_count=0,
            ends_at=ends_at,
            countdown_seconds=int(duration_minutes * 60),
            giveaway_id=giveaway_id,
            title=title,
            description=description,
        )
        try:
            message = await target_channel.send(embed=embed, view=GiveawayView(giveaway_id, manager))
        except discord.HTTPException:
            logger.exception("Could not send giveaway message")
            await interaction.followup.send("無法發布抽獎訊息。", ephemeral=True)
            return
        try:
            with closing(sqlite3_connect(database_path)) as connection, connection:
                connection.execute(
                    """
                    INSERT INTO giveaways (giveaway_id, guild_id, channel_id, message_id, host_id, prize, winner_count, ends_at, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active')
                    """,
                    (giveaway_id, guild_id, target_channel.id, message.id, interaction.user.id, prize, winners, ends_at),
                )
        except sqlite3.Error:
            logger.exception("Could not save giveaway")
        await interaction.followup.send("抽獎已建立。", ephemeral=True)

    async def _giveaway_list(interaction: discord.Interaction) -> None:
        guild_id = interaction.guild_id
        if guild_id is None:
            await interaction.response.send_message("此指令只能在伺服器中使用。", ephemeral=True)
            return
        with closing(sqlite3_connect(database_path)) as connection:
            rows = connection.execute(
                "SELECT giveaway_id, prize, winner_count, ended_at FROM giveaways WHERE guild_id = ? AND status = 'completed' ORDER BY ended_at DESC LIMIT 10",
                (guild_id,),
            ).fetchall()
        if not rows:
            await interaction.response.send_message("沒有已完成的抽獎紀錄。", ephemeral=True)
            return
        lines = [f"• `{gid}` — {prize}（得主 {wc} 人，結束 {format_datetime_taiwan(et) if et else '未知'}）" for gid, prize, wc, et in rows]
        embed = discord.Embed(title="抽獎紀錄", description="\n".join(lines), color=COLOR_PRIMARY)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def _giveaway_reroll(interaction: discord.Interaction, giveaway_id: str) -> None:
        guild_id = interaction.guild_id
        if guild_id is None:
            await interaction.response.send_message("此指令只能在伺服器中使用。", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        success, key = await manager.reroll_giveaway(giveaway_id, interaction)
        if success:
            await interaction.followup.send(t.t(key, guild_id=guild_id), ephemeral=True)
        else:
            await interaction.followup.send(t.t(key, guild_id=guild_id), ephemeral=True)

    class GiveawayCreateModal(discord.ui.Modal, title="建立抽獎"):
        title_input = discord.ui.TextInput(label="抽獎標題", placeholder="例如：🎉 週末抽獎活動", max_length=100, required=False, default="🎉 抽獎")
        description_input = discord.ui.TextInput(label="抽獎描述", placeholder="例如：參加即有機會獲得豐富獎品！", style=discord.TextStyle.paragraph, max_length=500, required=False)
        host_input = discord.ui.TextInput(label="主持人（提及或 ID，預設為你）", placeholder="例如：@使用者 或 123456789", max_length=100, required=False)
        prize = discord.ui.TextInput(label="獎品", max_length=200)
        duration_minutes = discord.ui.TextInput(label="時間（分鐘，1-10080）", default="60", max_length=6)
        winners = discord.ui.TextInput(label="中獎人數（1-20）", default="1", max_length=3)

        async def on_submit(self, interaction: discord.Interaction) -> None:
            await interaction.response.defer(ephemeral=True)
            try:
                duration = max(1, min(10080, int(self.duration_minutes.value.strip())))
            except ValueError:
                await interaction.followup.send("時間必須是數字。", ephemeral=True)
                return
            try:
                winners_count = max(1, min(20, int(self.winners.value.strip())))
            except ValueError:
                await interaction.followup.send("中獎人數必須是數字。", ephemeral=True)
                return
            host = self.host_input.value.strip() if self.host_input.value.strip() else None
            title = self.title_input.value.strip() if self.title_input.value.strip() else None
            description = self.description_input.value.strip() if self.description_input.value.strip() else None
            try:
                await _giveaway_create(
                    interaction,
                    self.prize.value.strip(),
                    duration,
                    winners_count,
                    None,
                    host=host,
                    title=title,
                    description=description,
                )
            except Exception:
                logger.exception("Giveaway create failed")
                await interaction.followup.send("建立抽獎時發生錯誤，請稍後再試。", ephemeral=True)

    class GiveawayRerollModal(discord.ui.Modal, title="重新抽獎"):
        giveaway_id = discord.ui.TextInput(label="抽獎 ID（見 /giveaway 列表）", max_length=100)

        async def on_submit(self, interaction: discord.Interaction) -> None:
            await interaction.response.defer(ephemeral=True)
            await _giveaway_reroll(interaction, self.giveaway_id.value.strip())

    class GiveawaySelectView(discord.ui.View):
        def __init__(self) -> None:
            super().__init__(timeout=None)

        @discord.ui.select(
            placeholder="選擇抽獎功能",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(label="建立抽獎", value="create", description="建立新的自動抽獎"),
                discord.SelectOption(label="列表", value="list", description="列出已完成的抽獎紀錄"),
                discord.SelectOption(label="重新抽獎", value="reroll", description="重新抽出已完成抽獎的得主"),
            ],
        )
        async def select_callback(self, interaction: discord.Interaction, select: discord.ui.Select) -> None:
            choice = select.values[0]
            if choice in ("create", "reroll"):
                if not (interaction.guild and interaction.user.guild_permissions.manage_guild):
                    await interaction.response.send_message("此功能需要伺服器管理權限。", ephemeral=True)
                    return
            if choice == "create":
                await interaction.response.send_modal(GiveawayCreateModal())
            elif choice == "list":
                await _giveaway_list(interaction)
            elif choice == "reroll":
                await interaction.response.send_modal(GiveawayRerollModal())

    @client.tree.command(name="giveaway", description="Create and manage automatic giveaways")
    @app_commands.guild_only()
    async def giveaway_menu(interaction: discord.Interaction) -> None:
        embed = make_embed(
            title="抽獎系統",
            description="選擇要執行的功能：",
            color=COLOR_PRIMARY,
        )
        await interaction.response.send_message(embed=embed, view=GiveawaySelectView(), ephemeral=True)


# ===========================================================================
# rpg_features — RPG adventure system
# ===========================================================================

MAX_LEVEL = 100
CLASS_NAMES = {
    "warrior": "戰士", "mage": "法師", "archer": "弓箭手", "assassin": "刺客",
    "priest": "祭司", "knight": "騎士", "summoner": "召喚師", "monk": "武僧",
    "bard": "吟遊詩人", "alchemist": "鍊金術師",
}
CLASS_POWER = {
    "warrior": 1.15, "mage": 1.12, "archer": 1.1, "assassin": 1.2,
    "priest": 0.98, "knight": 1.08, "summoner": 1.05, "monk": 1.12,
    "bard": 1.0, "alchemist": 1.04,
}
HIDDEN_CLASSES = {
    "void_reaver": "虛空奪者",
    "shadow_blade": "暗影劍客",
    "storm_emperor": "暴風巨帝",
    "sun_spirit": "陽炎之靈",
}


def _rpg_connect(database_path: Path):
    import sqlite3 as _sqlite3
    return _sqlite3.connect(database_path, timeout=10)


def initialize_rpg_database(database_path: Path) -> None:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(_rpg_connect(database_path)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS rpg_players (
                user_id INTEGER PRIMARY KEY,
                character_name TEXT NOT NULL DEFAULT '冒險者',
                class_id TEXT NOT NULL DEFAULT 'warrior',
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
            CREATE TABLE IF NOT EXISTS rpg_equipment (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                slot TEXT NOT NULL,
                item_id TEXT NOT NULL,
                item_name TEXT NOT NULL,
                tier INTEGER NOT NULL DEFAULT 1,
                plus INTEGER NOT NULL DEFAULT 0,
                equipped INTEGER NOT NULL DEFAULT 1,
                UNIQUE(user_id, slot)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS rpg_inventory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                item_id TEXT NOT NULL,
                item_name TEXT NOT NULL,
                quantity INTEGER NOT NULL DEFAULT 1
            )
            """
        )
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


def _player(connection, user_id: int):
    return connection.execute("SELECT * FROM rpg_players WHERE user_id = ?", (user_id,)).fetchone()


def _is_guild_admin(interaction: discord.Interaction) -> bool:
    return bool(interaction.guild is not None and interaction.user.guild_permissions.manage_guild)


def register_rpg_features(
    *,
    client: commands.Bot,
    logger: logging.Logger,
    database_path: Path,
    t: TranslationManager,
) -> None:
    initialize_rpg_database(database_path)

    async def _rpg_create(interaction: discord.Interaction, name: str, class_id: str) -> None:
        user_id = interaction.user.id
        if not 2 <= len(name) <= 24:
            await interaction.response.send_message("角色名稱需為 2 到 24 個字元。", ephemeral=True)
            return
        if class_id not in CLASS_NAMES and class_id not in HIDDEN_CLASSES:
            await interaction.response.send_message("無效的職業。", ephemeral=True)
            return
        with closing(_rpg_connect(database_path)) as connection, connection:
            if _player(connection, user_id):
                await interaction.response.send_message("你已經有角色了。", ephemeral=True)
                return
            connection.execute(
                "INSERT INTO rpg_players (user_id, character_name, class_id) VALUES (?, ?, ?)",
                (user_id, name, class_id),
            )
        await interaction.response.send_message(f"角色「{name}」已建立（職業：{CLASS_NAMES.get(class_id, class_id)}）。", ephemeral=True)

    async def _rpg_profile(interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        target = member or interaction.user
        user_id = target.id
        with closing(_rpg_connect(database_path)) as connection:
            player = _player(connection, user_id)
        if player is None:
            await interaction.response.send_message(f"{target.mention} 尚未建立 RPG 角色。", ephemeral=True)
            return
        embed = make_embed(
            title=f"{player[1]} 的 RPG 紀錄",
            description=f"職業：{CLASS_NAMES.get(player[2], player[2])}\n等級：{player[3]}\n經驗：{player[4]}\n金幣：{player[5]}",
            color=COLOR_PRIMARY,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def _rpg_adventure(interaction: discord.Interaction) -> None:
        user_id = interaction.user.id
        now = time.time()
        with closing(_rpg_connect(database_path)) as connection, connection:
            player = _player(connection, user_id)
            if player is None:
                await interaction.response.send_message("你尚未建立 RPG 角色。", ephemeral=True)
                return
            if player[8] and now < player[8]:
                await interaction.response.send_message(f"冷卻中，請等待約 {int(player[8] - now)} 秒。", ephemeral=True)
                return
            gained_xp = random.randint(15, 30)
            gained_gold = random.randint(5, 15)
            new_xp = player[4] + gained_xp
            new_level = player[3]
            while new_xp >= new_level * 100 and new_level < MAX_LEVEL:
                new_xp -= new_level * 100
                new_level += 1
            connection.execute(
                "UPDATE rpg_players SET xp = ?, level = ?, gold = gold + ?, next_adventure_at = ? WHERE user_id = ?",
                (new_xp, new_level, gained_gold, now + 60, user_id),
            )
        await interaction.response.send_message(
            f"🗡️ 野外冒險獲得 {gained_xp} EXP 與 {gained_gold} 金幣！（等級 {new_level}）", ephemeral=True
        )

    class RPGCreateModal(discord.ui.Modal, title="建立 RPG 角色"):
        name = discord.ui.TextInput(label="角色名稱（2 到 24 字元）", max_length=24)
        class_id = discord.ui.TextInput(label="職業 ID（warrior/mage/archer/assassin/priest/knight/summoner/monk/bard/alchemist）", default="warrior", max_length=30)

        async def on_submit(self, interaction: discord.Interaction) -> None:
            await _rpg_create(interaction, self.name.value, self.class_id.value.strip().lower())

    class RPGSelectView(discord.ui.View):
        def __init__(self) -> None:
            super().__init__(timeout=None)

        @discord.ui.select(
            placeholder="選擇 RPG 功能",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(label="建立角色", value="create", description="建立新的 RPG 角色"),
                discord.SelectOption(label="冒險", value="adventure", description="野外冒險獲得 EXP 與金幣"),
                discord.SelectOption(label="查看角色", value="profile", description="查看你的 RPG 資料"),
            ],
        )
        async def select_callback(self, interaction: discord.Interaction, select: discord.ui.Select) -> None:
            choice = select.values[0]
            if choice == "create":
                await interaction.response.send_modal(RPGCreateModal())
            elif choice == "adventure":
                await _rpg_adventure(interaction)
            elif choice == "profile":
                await _rpg_profile(interaction, None)

    @client.tree.command(name="rpg", description="RPG 冒險系統")
    @app_commands.guild_only()
    async def rpg_menu(interaction: discord.Interaction) -> None:
        embed = make_embed(
            title="RPG 冒險",
            description="選擇要執行的功能：",
            color=COLOR_PRIMARY,
        )
        await interaction.response.send_message(embed=embed, view=RPGSelectView(), ephemeral=True)


# ===========================================================================
# reaction_roles — self-assignable role buttons
# ===========================================================================

ROLE_BUTTON_BLOCKED_PERMISSIONS = (
    "administrator", "manage_guild", "manage_roles", "manage_channels",
    "kick_members", "ban_members", "moderate_members", "manage_messages",
    "manage_webhooks", "manage_nicknames", "manage_threads", "manage_events",
    "create_events", "manage_emojis_and_stickers", "move_members", "mute_members",
)


def initialize_role_panel_database(database_path: Path) -> None:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3_connect(database_path)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS role_panels (
                message_id INTEGER PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                role_id INTEGER NOT NULL,
                emoji TEXT NOT NULL DEFAULT ''
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_role_panels_guild ON role_panels(guild_id)"
        )


def is_self_assignable_role(role: discord.Role) -> bool:
    if role.is_default():
        return False
    if role.managed:
        return False
    permissions = role.permissions
    blocked = [getattr(permissions, p, False) for p in ROLE_BUTTON_BLOCKED_PERMISSIONS]
    if any(blocked):
        return False
    return True


def register_role_panel(
    *,
    client: commands.Bot,
    database_path: Path,
    t: TranslationManager,
) -> None:
    initialize_role_panel_database(database_path)
    registered_role_views: dict[int, discord.ui.View] = {}

    class RoleButtonView(discord.ui.View):
        def __init__(self, role_id: int, manager_self_id: int):
            super().__init__(timeout=None)
            self.role_id = role_id
            self.manager_self_id = manager_self_id

        async def interaction_check(self, interaction: discord.Interaction) -> bool:
            if interaction.user.id != self.manager_self_id and not (
                interaction.guild and interaction.user.guild_permissions.manage_roles
            ):
                return True
            return True

        @discord.ui.button(label="取得身份組", style=discord.ButtonStyle.success, custom_id="role:add", emoji="✅")
        async def add_button(self, interaction: discord.Interaction, button: discord.ui.Button):
            guild = interaction.guild
            if guild is None:
                await interaction.response.send_message("此功能只能在伺服器中使用。", ephemeral=True)
                return
            role = guild.get_role(self.role_id)
            if role is None:
                await interaction.response.send_message("該身分組不存在。", ephemeral=True)
                return
            try:
                await interaction.user.add_roles(role, reason="Self-assignable role button")
                await interaction.response.send_message(f"已為你領取身分組：{role.mention}", ephemeral=True)
            except discord.HTTPException:
                await interaction.response.send_message("無法領取身分組，請確認 Bot 權限。", ephemeral=True)

        @discord.ui.button(label="移除身份組", style=discord.ButtonStyle.danger, custom_id="role:remove", emoji="❌")
        async def remove_button(self, interaction: discord.Interaction, button: discord.ui.Button):
            guild = interaction.guild
            if guild is None:
                await interaction.response.send_message("此功能只能在伺服器中使用。", ephemeral=True)
                return
            role = guild.get_role(self.role_id)
            if role is None:
                await interaction.response.send_message("該身分組不存在。", ephemeral=True)
                return
            try:
                await interaction.user.remove_roles(role, reason="Self-assignable role button")
                await interaction.response.send_message(f"已為你移除身分組：{role.mention}", ephemeral=True)
            except discord.HTTPException:
                await interaction.response.send_message("無法移除身分組，請確認 Bot 權限。", ephemeral=True)

    class RoleCreateModal(discord.ui.Modal, title="建立身分組按鈕面板"):
        title_input = discord.ui.TextInput(label="面板標題", placeholder="例如：自助領取身分組", max_length=100, required=False, default="自助身分組")
        description_input = discord.ui.TextInput(label="面板描述", placeholder="例如：點擊按鈕領取或移除身分組", style=discord.TextStyle.paragraph, max_length=500, required=False)
        role_input = discord.ui.TextInput(label="身分組（名稱或 ID）", placeholder="例如：成員 或 123456789", max_length=100)
        emoji_input = discord.ui.TextInput(label="表情符號（預設 🎭）", max_length=10, required=False, default="🎭")
        channel_input = discord.ui.TextInput(label="目標頻道（名稱或 ID，預設當前頻道）", max_length=100, required=False)

        async def on_submit(self, interaction: discord.Interaction) -> None:
            guild_id = interaction.guild_id
            if guild_id is None:
                await interaction.response.send_message("此指令只能在伺服器中使用。", ephemeral=True)
                return

            # 解析身分組
            role_str = self.role_input.value.strip()
            role = None
            try:
                role = interaction.guild.get_role(int(role_str))
            except ValueError:
                role = None
            if role is None:
                role = discord.utils.get(interaction.guild.roles, name=role_str)
            if role is None:
                await interaction.response.send_message(f"找不到身分組：{role_str}", ephemeral=True)
                return
            if not is_self_assignable_role(role):
                await interaction.response.send_message("該身分組不允許自助領取（含有管理權限或高於 Bot 身分組）。", ephemeral=True)
                return

            # 解析頻道
            channel_str = self.channel_input.value.strip()
            target_channel = interaction.channel
            if channel_str:
                try:
                    target_channel = interaction.guild.get_channel(int(channel_str))
                except ValueError:
                    target_channel = None
                if target_channel is None:
                    target_channel = discord.utils.get(interaction.guild.text_channels, name=channel_str)
                if not isinstance(target_channel, discord.TextChannel):
                    await interaction.response.send_message(f"找不到頻道：{channel_str}", ephemeral=True)
                    return

            emoji = self.emoji_input.value.strip() or "🎭"
            title = self.title_input.value.strip() or None
            description = self.description_input.value.strip() or None

            embed = make_role_embed(t, guild_id=guild_id, user_id=interaction.user.id, role_name=role.name, emoji=emoji)
            if title:
                embed.title = title
            if description:
                embed.description = description

            try:
                message = await target_channel.send(embed=embed, view=RoleButtonView(role.id, interaction.user.id))
            except discord.HTTPException:
                logger.exception("Could not send role panel")
                await interaction.response.send_message("無法發布身分組面板。", ephemeral=True)
                return
            try:
                with closing(sqlite3_connect(database_path)) as connection, connection:
                    connection.execute(
                        "INSERT OR REPLACE INTO role_panels (message_id, guild_id, channel_id, role_id, emoji) VALUES (?, ?, ?, ?, ?)",
                        (message.id, guild_id, target_channel.id, role.id, emoji),
                    )
            except sqlite3.Error:
                logger.exception("Could not save role panel")
            view = RoleButtonView(role.id, interaction.user.id)
            registered_role_views[message.id] = view
            client.add_view(view, message_id=message.id)
            await interaction.response.send_message("身分組按鈕面板已建立。", ephemeral=True)

    role_group = app_commands.Group(
        name="rolebutton",
        description="建立可自助領取的身分組按鈕面板",
        guild_only=True,
    )

    @role_group.command(name="create", description="Create role button panel")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def role_create(interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(RoleCreateModal())

    @role_group.command(name="remove", description="移除身分組按鈕面板")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.describe(message_id="要移除的面板訊息 ID")
    async def role_remove(interaction: discord.Interaction, message_id: str) -> None:
        guild_id = interaction.guild_id
        if guild_id is None:
            await interaction.response.send_message("此指令只能在伺服器中使用。", ephemeral=True)
            return
        try:
            mid = int(message_id)
        except ValueError:
            await interaction.response.send_message("無效的訊息 ID。", ephemeral=True)
            return
        try:
            with closing(sqlite3_connect(database_path)) as connection, connection:
                row = connection.execute("SELECT channel_id FROM role_panels WHERE message_id = ? AND guild_id = ?", (mid, guild_id)).fetchone()
                if row is None:
                    await interaction.response.send_message("找不到該面板。", ephemeral=True)
                    return
                connection.execute("DELETE FROM role_panels WHERE message_id = ? AND guild_id = ?", (mid, guild_id))
        except sqlite3.Error:
            logger.exception("Could not delete role panel")
            await interaction.response.send_message("資料庫錯誤。", ephemeral=True)
            return
        channel = interaction.guild.get_channel(row[0])
        if channel:
            try:
                message = await channel.fetch_message(mid)
                await message.delete()
            except (discord.NotFound, discord.HTTPException):
                pass
        registered_role_views.pop(mid, None)
        client.remove_view(registered_role_views.pop(mid, None), message_id=mid) if mid in registered_role_views else None
        await interaction.response.send_message("已移除身分組按鈕。", ephemeral=True)

    async def _restore_role_panels() -> None:
        """Bot 重啟後重新註冊所有角色面板的持久化按鈕視圖。"""
        try:
            with closing(sqlite3_connect(database_path)) as connection:
                rows = connection.execute(
                    "SELECT message_id, role_id FROM role_panels"
                ).fetchall()
        except sqlite3.Error:
            logger.exception("無法讀取角色面板設定以重新註冊按鈕")
            return
        for message_id, role_id in rows:
            view = RoleButtonView(role_id, 0)
            try:
                client.add_view(view, message_id=message_id)
            except discord.HTTPException:
                logger.warning("重新註冊角色面板按鈕失敗 message_id=%s", message_id)

    _STARTUP_TASKS.append(_restore_role_panels)

    client.tree.add_command(role_group)


# ===========================================================================
# welcome_leave — Welcome & Leave messages
# ===========================================================================

def initialize_welcome_database(database_path: Path) -> None:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3_connect(database_path)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS welcome_settings (
                guild_id INTEGER PRIMARY KEY,
                welcome_channel_id INTEGER,
                leave_channel_id INTEGER,
                welcome_enabled INTEGER NOT NULL DEFAULT 1,
                leave_enabled INTEGER NOT NULL DEFAULT 1,
                welcome_title TEXT,
                leave_title TEXT,
                welcome_description TEXT,
                leave_description TEXT,
                welcome_color INTEGER NOT NULL DEFAULT 13843680,
                leave_color INTEGER NOT NULL DEFAULT 13843680,
                welcome_image TEXT,
                leave_image TEXT
            )
            """
        )


class WelcomeLeaveManager:
    def __init__(self, database_path: Path, client: discord.Client, t: TranslationManager) -> None:
        self.database_path = database_path
        self.client = client
        self.t = t
        initialize_welcome_database(database_path)

    def _get_settings(self, guild_id: int) -> dict[str, Any]:
        with closing(sqlite3_connect(self.database_path)) as connection:
            row = connection.execute(
                """
                SELECT guild_id, welcome_channel_id, leave_channel_id,
                       welcome_enabled, leave_enabled, welcome_title, leave_title,
                       welcome_description, leave_description, welcome_color,
                       leave_color, welcome_image, leave_image
                FROM welcome_settings WHERE guild_id = ?
                """,
                (guild_id,),
            ).fetchone()
        if row is None:
            return {
                "guild_id": guild_id, "welcome_channel_id": None, "leave_channel_id": None,
                "welcome_enabled": 1, "leave_enabled": 1, "welcome_title": None, "leave_title": None,
                "welcome_description": None, "leave_description": None, "welcome_color": 13843680,
                "leave_color": 13843680, "welcome_image": None, "leave_image": None,
            }
        return {
            "guild_id": row[0], "welcome_channel_id": row[1], "leave_channel_id": row[2],
            "welcome_enabled": bool(row[3]), "leave_enabled": bool(row[4]),
            "welcome_title": row[5], "leave_title": row[6],
            "welcome_description": row[7], "leave_description": row[8],
            "welcome_color": row[9], "leave_color": row[10],
            "welcome_image": row[11], "leave_image": row[12],
        }

    def _save_settings(self, guild_id: int, settings: dict[str, Any]) -> None:
        with closing(sqlite3_connect(self.database_path)) as connection, connection:
            connection.execute(
                """
                INSERT INTO welcome_settings (guild_id, welcome_channel_id, leave_channel_id,
                       welcome_enabled, leave_enabled, welcome_title, leave_title,
                       welcome_description, leave_description, welcome_color,
                       leave_color, welcome_image, leave_image)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET
                    welcome_channel_id = excluded.welcome_channel_id,
                    leave_channel_id = excluded.leave_channel_id,
                    welcome_enabled = excluded.welcome_enabled,
                    leave_enabled = excluded.leave_enabled,
                    welcome_title = excluded.welcome_title,
                    leave_title = excluded.leave_title,
                    welcome_description = excluded.welcome_description,
                    leave_description = excluded.leave_description,
                    welcome_color = excluded.welcome_color,
                    leave_color = excluded.leave_color,
                    welcome_image = excluded.welcome_image,
                    leave_image = excluded.leave_image
                """,
                (
                    settings["guild_id"], settings["welcome_channel_id"], settings["leave_channel_id"],
                    1 if settings["welcome_enabled"] else 0, 1 if settings["leave_enabled"] else 0,
                    settings["welcome_title"], settings["leave_title"],
                    settings["welcome_description"], settings["leave_description"],
                    settings["welcome_color"], settings["leave_color"],
                    settings["welcome_image"], settings["leave_image"],
                ),
            )

    def _build_embed(self, guild: discord.Guild, member: discord.Member, settings: dict[str, Any], is_leave: bool) -> discord.Embed:
        kind = "leave" if is_leave else "welcome"
        title = settings.get(f"{kind}_title") or self.t.t(f"welcome.embed.{kind}_title", guild_id=guild.id)
        description = settings.get(f"{kind}_description") or self.t.t(f"welcome.embed.{kind}_description", guild_id=guild.id)
        description = description.format(
            user=member.mention, username=member.display_name, userid=member.id,
            server=guild.name, member_count=guild.member_count,
            created_at=format_datetime_taiwan(member.created_at.timestamp()),
            joined_at=format_datetime_taiwan(member.joined_at.timestamp() if member.joined_at else time.time()),
        )
        color = settings.get(f"{kind}_color", 13843680)
        embed = make_embed(title=title, description=description, color=color)
        image = settings.get(f"{kind}_image")
        if image:
            embed.set_image(url=image)
        embed.set_footer(text=self.t.t("welcome.embed.footer", guild_id=guild.id).format(bot_name=BOT_NAME, time=format_datetime_taiwan(time.time())))
        return embed

    async def send_welcome(self, member: discord.Member, joined: bool) -> None:
        if member.guild is None:
            return
        settings = self._get_settings(member.guild.id)
        kind = "welcome" if joined else "leave"
        if not settings.get(f"{kind}_enabled", True):
            return
        channel_id = settings.get(f"{kind}_channel_id")
        if channel_id is None:
            return
        channel = member.guild.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            return
        embed = self._build_embed(member.guild, member, settings, is_leave=not joined)
        try:
            await channel.send(embed=embed)
        except discord.HTTPException:
            logger.exception("Welcome/leave message failed")

    def register_commands(self, tree: app_commands.CommandTree) -> None:
        welcome_group = app_commands.Group(
            name="welcome",
            description="設定歡迎與退出訊息",
            guild_only=True,
        )

        @welcome_group.command(name="channel", description="設定歡迎/退出頻道")
        @app_commands.checks.has_permissions(manage_guild=True)
        @app_commands.describe(kind="welcome 或 leave", channel="目標頻道")
        async def welcome_channel_cmd(interaction: discord.Interaction, kind: str, channel: discord.TextChannel):
            guild_id = interaction.guild_id
            if guild_id is None:
                await interaction.response.send_message("此指令只能在伺服器中使用。", ephemeral=True)
                return
            settings = self._get_settings(guild_id)
            if kind.lower() == "leave":
                settings["leave_channel_id"] = channel.id
            else:
                settings["welcome_channel_id"] = channel.id
            self._save_settings(guild_id, settings)
            await interaction.response.send_message(f"{kind} 頻道已設為 {channel.mention}。", ephemeral=True)

        @welcome_group.command(name="message", description="設定歡迎/退出訊息內容")
        @app_commands.checks.has_permissions(manage_guild=True)
        @app_commands.describe(kind="welcome 或 leave", message="訊息內容（支援 {user} 等變數）")
        async def welcome_message_cmd(interaction: discord.Interaction, kind: str, message: str):
            guild_id = interaction.guild_id
            if guild_id is None:
                await interaction.response.send_message("此指令只能在伺服器中使用。", ephemeral=True)
                return
            settings = self._get_settings(guild_id)
            if kind.lower() == "leave":
                settings["leave_description"] = message
            else:
                settings["welcome_description"] = message
            self._save_settings(guild_id, settings)
            await interaction.response.send_message(f"{kind} 訊息已設定。", ephemeral=True)

        @welcome_group.command(name="toggle", description="開啟或關閉歡迎/退出功能")
        @app_commands.checks.has_permissions(manage_guild=True)
        @app_commands.describe(kind="welcome 或 leave", enable="true/false")
        async def welcome_toggle(interaction: discord.Interaction, kind: str, enable: bool):
            guild_id = interaction.guild_id
            if guild_id is None:
                await interaction.response.send_message("此指令只能在伺服器中使用。", ephemeral=True)
                return
            settings = self._get_settings(guild_id)
            if kind.lower() == "leave":
                settings["leave_enabled"] = enable
            else:
                settings["welcome_enabled"] = enable
            self._save_settings(guild_id, settings)
            await interaction.response.send_message(f"已{'啟用' if enable else '關閉'} {kind} 訊息。", ephemeral=True)

        @welcome_group.command(name="preview", description="預覽目前設定的訊息")
        @app_commands.checks.has_permissions(manage_guild=True)
        async def welcome_preview(interaction: discord.Interaction):
            guild_id = interaction.guild_id
            if guild_id is None:
                await interaction.response.send_message("此指令只能在伺服器中使用。", ephemeral=True)
                return
            settings = self._get_settings(guild_id)
            if interaction.guild.me is None:
                await interaction.response.send_message("無法取得成員資料。", ephemeral=True)
                return
            embed = self._build_embed(interaction.guild, interaction.user, settings, is_leave=False)
            embed.set_footer(text="🔍 預覽（實際發送時會使用新加入成員資料）")
            embed2 = self._build_embed(interaction.guild, interaction.user, settings, is_leave=True)
            embed2.set_footer(text="🔍 預覽（實際發送時會使用離開成員資料）")
            await interaction.response.send_message(
                embed=discord.Embed(title="歡迎訊息預覽", description="預覽下方兩則訊息。", color=COLOR_PRIMARY),
                ephemeral=True,
            )
            await interaction.channel.send(embed=embed)
            await interaction.channel.send(embed=embed2)

        tree.add_command(welcome_group)


# ===========================================================================
# message_logs — Message edit/delete audit
# ===========================================================================

MAX_CONTENT_LENGTH = 1000


def initialize_message_logs_database(database_path: Path) -> None:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3_connect(database_path)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS message_edits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                author_id INTEGER NOT NULL,
                editor_id INTEGER,
                original_content TEXT,
                modified_content TEXT,
                edited_at REAL NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS message_deletions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                author_id INTEGER NOT NULL,
                deleter_id INTEGER,
                original_content TEXT,
                deleted_at REAL NOT NULL
            )
            """
        )


class MessageLogsManager:
    def __init__(self, database_path: Path, send_log_callback=None, t: TranslationManager | None = None) -> None:
        self.database_path = database_path
        self.send_log_callback = send_log_callback
        self.t = t
        initialize_message_logs_database(database_path)

    async def log_message_edit(
        self,
        guild: discord.Guild,
        before: discord.Message,
        after: discord.Message,
        editor: discord.User | discord.Member | None = None,
    ) -> None:
        if before.guild is None or before.author.bot:
            return
        if before.content == after.content and before.edited_at == after.edited_at:
            return
        guild_id = guild.id
        channel_id = before.channel.id if hasattr(before.channel, "id") else 0
        message_id = before.id
        author_id = before.author.id
        editor_id = editor.id if editor else None
        original_content = before.content[:MAX_CONTENT_LENGTH] if before.content else ""
        modified_content = after.content[:MAX_CONTENT_LENGTH] if after.content else ""
        try:
            with closing(sqlite3_connect(self.database_path)) as connection, connection:
                connection.execute(
                    """
                    INSERT INTO message_edits (guild_id, channel_id, message_id, author_id, editor_id, original_content, modified_content, edited_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (guild_id, channel_id, message_id, author_id, editor_id, original_content, modified_content, time.time()),
                )
        except sqlite3.Error:
            logger.exception("無法儲存訊息編輯紀錄")
        if self.send_log_callback and self.t:
            await self._send_edit_embed(guild_id, before, after, editor)

    async def _send_edit_embed(self, guild_id, before, after, editor):
        editor_display = editor.mention if editor else "未知"
        editor_label = self.t.t("message_logs.editor", guild_id=guild_id).format(user=editor_display)
        author_display = before.author.mention if hasattr(before.author, "mention") else str(before.author)
        author_label = self.t.t("message_logs.author", guild_id=guild_id).format(user=author_display)
        original = before.content[:MAX_CONTENT_LENGTH] if before.content else ""
        modified = after.content[:MAX_CONTENT_LENGTH] if after.content else ""
        channel_name = getattr(before.channel, "name", "未知頻道")
        channel_label = self.t.t("message_logs.channel", guild_id=guild_id).format(channel=f"#{channel_name}")
        message_id_label = self.t.t("message_logs.message_id", guild_id=guild_id).format(id=before.id)
        time_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        time_label = self.t.t("message_logs.time", guild_id=guild_id).format(time=time_str)
        embed = make_message_edit_embed(
            self.t, guild_id=guild_id, editor=editor_label, author=author_label,
            original=original, modified=modified, channel=channel_label,
            message_id=message_id_label, time_str=time_label,
        )
        try:
            await self.send_log_callback(guild_id, embed)
        except Exception:
            logger.exception("無法發送訊息編輯日誌")

    async def log_message_delete(
        self,
        guild: discord.Guild,
        message: discord.Message,
        deleter: discord.User | discord.Member | None = None,
    ) -> None:
        if message.guild is None or message.author.bot:
            return
        guild_id = guild.id
        channel_id = message.channel.id if hasattr(message.channel, "id") else 0
        message_id = message.id
        author_id = message.author.id
        deleter_id = deleter.id if deleter else None
        original_content = message.content[:MAX_CONTENT_LENGTH] if message.content else ""
        try:
            with closing(sqlite3_connect(self.database_path)) as connection, connection:
                connection.execute(
                    """
                    INSERT INTO message_deletions (guild_id, channel_id, message_id, author_id, deleter_id, original_content, deleted_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (guild_id, channel_id, message_id, author_id, deleter_id, original_content, time.time()),
                )
        except sqlite3.Error:
            logger.exception("無法儲存訊息刪除紀錄")
        if self.send_log_callback and self.t:
            await self._send_delete_embed(guild_id, message, deleter)

    async def _send_delete_embed(self, guild_id, message, deleter):
        if deleter is not None:
            deleter_display = deleter.mention
            deleter_label = self.t.t("message_logs.deleter", guild_id=guild_id).format(user=deleter_display)
        else:
            deleter_label = self.t.t("message_logs.deleter_unknown", guild_id=guild_id)
        author_display = message.author.mention if hasattr(message.author, "mention") else str(message.author)
        author_label = self.t.t("message_logs.author", guild_id=guild_id).format(user=author_display)
        original = message.content[:MAX_CONTENT_LENGTH] if message.content else ""
        if len(original) >= MAX_CONTENT_LENGTH:
            original = original[:MAX_CONTENT_LENGTH] + "..."
        channel_name = getattr(message.channel, "name", "未知頻道")
        channel_label = self.t.t("message_logs.channel", guild_id=guild_id).format(channel=f"#{channel_name}")
        time_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        time_label = self.t.t("message_logs.time", guild_id=guild_id).format(time=time_str)
        embed = make_message_delete_embed(
            self.t, guild_id=guild_id, deleter=deleter_label, author=author_label,
            original=original, channel=channel_label, message_id=str(message_id), time_str=time_label,
        )
        try:
            await self.send_log_callback(guild_id, embed)
        except Exception:
            logger.exception("無法發送訊息刪除日誌")


def register_message_logs(
    *,
    client: commands.Bot,
    logger: logging.Logger,
    database_path: Path,
    send_log,
    make_log_embed,
    t: TranslationManager,
) -> None:
    manager = MessageLogsManager(database_path, send_log_callback=send_log, t=t)

    @client.event
    async def on_message_edit(before: discord.Message, after: discord.Message) -> None:
        if before.guild is None or before.author.bot:
            return
        try:
            await manager.log_message_edit(before.guild, before, after, editor=None)
        except Exception:
            logger.exception("Failed to log message edit")
        await send_log(
            before.guild.id,
            make_log_embed(
                "訊息已編輯",
                f"作者：{_user_label(before.author)}\n頻道：{before.channel.name}\n訊息 ID：`{before.id}`",
            ),
        )

    @client.event
    async def on_message_delete(message: discord.Message) -> None:
        if message.guild is None or message.author.bot:
            return
        try:
            await manager.log_message_delete(message.guild, message, deleter=None)
        except Exception:
            logger.exception("Failed to log message delete")
        await send_log(
            message.guild.id,
            make_log_embed(
                "訊息已刪除",
                f"作者：{_user_label(message.author)}\n頻道：{message.channel.name}\n訊息 ID：`{message.id}`",
            ),
        )


def _user_label(user: discord.User | discord.Member | None) -> str:
    if user is None:
        return "未知使用者"
    name = getattr(user, "display_name", None) or getattr(user, "name", None) or "未知使用者"
    return discord.utils.escape_markdown(str(name))


# ===========================================================================
# command_logs — Command usage logging
# ===========================================================================

SENSITIVE_PATTERNS = [
    re.compile(r"token\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"password\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"pwd\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"secret\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"apikey\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"api_key\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"[A-Za-z0-9]{24,}", re.IGNORECASE),
]


def sanitize_log_value(value: str) -> str:
    sanitized = value
    for pattern in SENSITIVE_PATTERNS:
        sanitized = pattern.sub("[REDACTED]", sanitized)
    return sanitized


def sanitize_params(params: dict[str, Any]) -> dict[str, Any]:
    result = {}
    for key, val in params.items():
        key_lower = str(key).lower()
        if any(s in key_lower for s in ["token", "password", "pwd", "secret", "api_key", "apikey"]):
            result[key] = "[REDACTED]"
        else:
            result[key] = sanitize_log_value(str(val))
    return result


def initialize_command_logs_database(database_path: Path) -> None:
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


class CommandLogsManager:
    def __init__(self, database_path: Path, send_log_callback=None, t: TranslationManager | None = None) -> None:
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
        guild_id = guild.id if guild else None
        channel_id = channel.id if hasattr(channel, "id") else None
        params_str = json.dumps(sanitize_params(params), ensure_ascii=False)
        output_str = sanitize_log_value(output)[:2000]
        error_str = sanitize_log_value(error) if error else None
        try:
            with closing(sqlite3_connect(self.database_path)) as connection, connection:
                connection.execute(
                    """
                    INSERT INTO command_logs (guild_id, channel_id, user_id, command_name, parameters, output, result, error, duration_ms, executed_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (guild_id, channel_id, user.id, command_name, params_str, output_str, result, error_str, duration_ms, time.time()),
                )
        except Exception:
            logger.exception("無法儲存指令使用紀錄")
        if self.send_log_callback and self.t and guild_id:
            await self._send_command_log_embed(
                guild_id=guild_id, user=user, command_name=command_name,
                params=params_str, output=output_str, result=result,
                error=error_str, time_str=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                channel=channel, duration_ms=duration_ms,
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
        user_mention = user.mention if hasattr(user, "mention") else str(user)
        channel_name = getattr(channel, "name", "未知頻道") if channel else "未知頻道"
        embed = make_command_log_embed(
            self.t, guild_id=guild_id, user_mention=user_mention,
            command_name=command_name, params=params, output=output,
            result=result, error=error, time_str=time_str,
            channel=f"#{channel_name}", duration_ms=duration_ms,
        )
        try:
            await self.send_log_callback(guild_id, embed)
        except Exception:
            logger.exception("無法發送指令使用日誌")


def register_command_logs(
    *,
    client: commands.Bot,
    logger: logging.Logger,
    database_path: Path,
    send_log,
    t: TranslationManager,
) -> CommandLogsManager:
    manager = CommandLogsManager(database_path, send_log_callback=send_log, t=t)

    @client.tree.command(name="ping", description="Check if the bot is online")
    async def ping_command(interaction: discord.Interaction):
        start = time.time()
        await interaction.response.defer()
        latency = (time.time() - start) * 1000
        await interaction.followup.send(f"🏓 Pong! 延遲：{latency:.0f} ms", ephemeral=True)

    return manager


# ===========================================================================
# say_webhook — /say via webhook
# ===========================================================================

MAX_MESSAGE_LENGTH = 2000
MAX_NAME_LENGTH = 80


def initialize_say_database(database_path: Path) -> None:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3_connect(database_path)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS say_webhook_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )


async def _say_respond_error(interaction, t, guild_id, user_id, key):
    msg = t.t(key, guild_id=guild_id, user_id=user_id) if t else key
    embed = make_embed(title="❌ 錯誤", description=msg, color=COLOR_ERROR)
    if interaction.response.is_done():
        await interaction.followup.send(embed=embed, ephemeral=True)
    else:
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def _say_respond_success(interaction, t, guild_id, user_id, key):
    msg = t.t(key, guild_id=guild_id, user_id=user_id) if t else key
    embed = make_embed(title="✅ 成功", description=msg, color=COLOR_SUCCESS)
    if interaction.response.is_done():
        await interaction.followup.send(embed=embed, ephemeral=True)
    else:
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def handle_say_webhook(
    interaction: discord.Interaction,
    message: str,
    channel: discord.TextChannel | None = None,
    display_name: str | None = None,
    avatar_url: str | None = None,
    t=None,
    guild_id: int | None = None,
    user_id: int | None = None,
    database_path: Path | None = None,
) -> None:
    target_channel = channel or interaction.channel
    if not isinstance(target_channel, discord.TextChannel):
        await _say_respond_error(interaction, t, guild_id, user_id, "say.error")
        return
    bot_member = target_channel.guild.me
    if bot_member is None or not target_channel.permissions_for(bot_member).manage_webhooks:
        await _say_respond_error(interaction, t, guild_id, user_id, "say.missing_webhook_permission")
        return
    webhook = None
    try:
        webhook_name = display_name or "Say Bot"
        if len(webhook_name) > MAX_NAME_LENGTH:
            webhook_name = webhook_name[:MAX_NAME_LENGTH]
        webhook = await target_channel.create_webhook(
            name=webhook_name,
            avatar=avatar_url,
            reason=f"Say command by {interaction.user} ({interaction.user.id})",
        )
        await webhook.send(
            message,
            username=webhook_name,
            avatar_url=avatar_url,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        await _say_respond_success(interaction, t, guild_id, user_id, "say.success")
        logger.info("Say webhook message sent guild=%s channel=%s user=%s", target_channel.guild.id, target_channel.id, interaction.user.id)
        if database_path:
            try:
                with closing(sqlite3_connect(database_path)) as connection, connection:
                    connection.execute(
                        "INSERT INTO say_webhook_usage (guild_id, channel_id, user_id, created_at) VALUES (?, ?, ?, ?)",
                        (target_channel.guild.id, target_channel.id, interaction.user.id, time.time()),
                    )
            except sqlite3.Error:
                logger.exception("無法記錄 Say 使用紀錄")
    except discord.HTTPException:
        logger.exception("Say webhook failed")
        await _say_respond_error(interaction, t, guild_id, user_id, "say.error")
    finally:
        if webhook is not None:
            try:
                await webhook.delete(reason="Say command cleanup")
            except discord.HTTPException:
                logger.exception("無法刪除臨時 Webhook")


def register_say_command(
    tree: app_commands.CommandTree,
    t: TranslationManager,
    database_path: Path,
) -> None:
    initialize_say_database(database_path)

    @tree.command(name="say", description="讓機器人以網路鉤子方式發送訊息")
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.checks.has_permissions(manage_messages=True)
    @app_commands.describe(
        message="要發送的內容",
        channel="發送頻道（預設為當前頻道）",
        display_name="顯示名稱",
        avatar_url="頭像網址",
    )
    async def say(
        interaction: discord.Interaction,
        message: str,
        channel: discord.TextChannel | None = None,
        display_name: str | None = None,
        avatar_url: str | None = None,
    ) -> None:
        if len(message) > MAX_MESSAGE_LENGTH:
            await interaction.response.send_message("訊息長度不可超過 2000 個字元。", ephemeral=True)
            return
        guild_id = interaction.guild_id
        user_id = interaction.user.id
        await handle_say_webhook(
            interaction=interaction, message=message, channel=channel,
            display_name=display_name, avatar_url=avatar_url, t=t,
            guild_id=guild_id, user_id=user_id, database_path=database_path,
        )


# ===========================================================================
# create_bot — wire everything together
# ===========================================================================

def get_token() -> str | None:
    if BOT_TOKEN:
        return BOT_TOKEN
    return None


def make_log_embed(title: str, description: str) -> discord.Embed:
    return make_embed(title=title, description=description, color=COLOR_INFO)


async def send_log(guild_id: int, embed: discord.Embed) -> bool:
    """發送日誌 Embed 到該伺服器設定的日誌頻道（由 log channel 設定決定）。"""
    # This is a placeholder; actual log channel delivery is handled per-module
    # via send_log_callback injected at registration time.
    return False


def create_bot() -> commands.Bot:
    intents = discord.Intents.default()
    intents.message_content = True
    intents.members = True
    intents.guilds = True

    client = commands.Bot(command_prefix="!", intents=intents)

    i18n_manager = TranslationManager(DATABASE_PATH)

    async def send_log_callback(guild_id: int, embed: discord.Embed) -> None:
        # Deliver log embed to the guild's configured log channel
        try:
            with closing(sqlite3_connect(DATABASE_PATH)) as connection:
                row = connection.execute(
                    "SELECT channel_id FROM log_channels WHERE guild_id = ?", (guild_id,)
                ).fetchone()
        except sqlite3.Error:
            row = None
        if row is None:
            return
        channel = client.get_channel(row[0]) if row[0] else None
        if channel is None:
            try:
                channel = await client.fetch_channel(row[0])
            except (discord.NotFound, discord.HTTPException):
                return
        if isinstance(channel, discord.TextChannel):
            try:
                await channel.send(embed=embed)
            except discord.HTTPException:
                logger.exception("無法發送日誌到頻道 %s", channel.id)

    # Initialize log_channels table
    with closing(sqlite3_connect(DATABASE_PATH)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS log_channels (
                guild_id INTEGER PRIMARY KEY,
                channel_id INTEGER NOT NULL
            )
            """
        )

    @client.event
    async def on_ready() -> None:
        logger.info("Logged in as %s (ID: %s)", client.user, client.user.id if client.user else "?")
        try:
            synced = await client.tree.sync()
            logger.info("Synced %d commands", len(synced))
        except Exception:
            logger.exception("Failed to sync commands")

    @client.tree.command(name="language", description="設定語言偏好")
    @app_commands.guild_only()
    @app_commands.describe(lang="語言代碼（en-US / zh-TW）")
    async def language_command(interaction: discord.Interaction, lang: str) -> None:
        if lang not in SUPPORTED_LANGUAGES:
            await interaction.response.send_message("不支援的語言代碼。", ephemeral=True)
            return
        if interaction.guild_id is not None:
            i18n_manager.set_guild_language(interaction.guild_id, lang)
            await interaction.response.send_message(f"伺服器語言已更改為：{lang}", ephemeral=True)
        else:
            i18n_manager.set_user_language(interaction.user.id, lang)
            await interaction.response.send_message(f"你的語言已更改為：{lang}", ephemeral=True)

    @client.tree.command(name="status", description="設定機器人狀態（僅機器人擁有者）")
    @app_commands.guild_only()
    async def status_command(interaction: discord.Interaction, status_text: str) -> None:
        if not await client.is_owner(interaction.user):
            await interaction.response.send_message("只有機器人擁有者可以使用這個指令。", ephemeral=True)
            return
        await client.change_presence(activity=discord.Game(name=status_text))
        await interaction.response.send_message("狀態已更新。", ephemeral=True)

    @client.tree.command(name="info", description="查看機器人資訊")
    async def info_command(interaction: discord.Interaction) -> None:
        embed = make_embed(
            title=t.t("commands.info.title", guild_id=interaction.guild_id) if (t := i18n_manager) else "Bot Information",
            description=f"{client.user} 已成功登入。",
            color=COLOR_PRIMARY,
        )
        if client.user:
            embed.add_field(name="名稱", value=client.user.name, inline=True)
            embed.add_field(name="延遲", value=f"{round(client.latency * 1000)} ms", inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @client.tree.command(name="help", description="查看可用指令")
    async def help_command(interaction: discord.Interaction) -> None:
        embed = make_embed(title="指令列表", description="查看此機器人的可用指令", color=COLOR_PRIMARY)
        embed.add_field(name="常用", value="/ping /info /help /language /status", inline=False)
        embed.add_field(name="抽獎", value="/giveaway create / list / reroll", inline=False)
        embed.add_field(name="身分組", value="/rolebutton create / remove", inline=False)
        embed.add_field(name="工單", value="/ticket setup / panel", inline=False)
        embed.add_field(name="歡迎", value="/welcome channel / message / toggle / preview", inline=False)
        embed.add_field(name="日誌", value="/log", inline=False)
        embed.add_field(name="廣播", value="/say", inline=False)
        embed.add_field(name="安全", value="/antinuke", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # Register all feature modules
    register_antinuke(client=client, database_path=DATABASE_PATH, send_log=send_log_callback, make_log_embed=make_log_embed)
    register_community_features(client=client, logger=logger, send_log=send_log_callback, database_path=DATABASE_PATH, t=i18n_manager)
    register_giveaway_features(client=client, logger=logger, send_log=send_log_callback, make_log_embed=make_log_embed, database_path=DATABASE_PATH, t=i18n_manager)
    register_rpg_features(client=client, logger=logger, database_path=DATABASE_PATH, t=i18n_manager)
    register_role_panel(client=client, database_path=DATABASE_PATH, t=i18n_manager)

    welcome_manager = WelcomeLeaveManager(DATABASE_PATH, client, i18n_manager)
    welcome_manager.register_commands(client.tree)

    register_message_logs(client=client, logger=logger, database_path=DATABASE_PATH, send_log=send_log_callback, make_log_embed=make_log_embed, t=i18n_manager)
    command_logs_manager = register_command_logs(client=client, logger=logger, database_path=DATABASE_PATH, send_log=send_log_callback, t=i18n_manager)

    # 全域指令日誌：每次斜線指令執行（成功或失敗）都記錄並發送到日誌頻道
    @client.event
    async def on_app_command_completion(interaction: discord.Interaction, command: app_commands.Command) -> None:
        guild = interaction.guild
        channel = interaction.channel
        user = interaction.user
        params = {}
        try:
            if interaction.namespace:
                for key, value in vars(interaction.namespace).items():
                    if key not in ("guild", "channel", "user", "member"):
                        params[key] = value
        except Exception:
            params = {}
        await command_logs_manager.log_command(
            guild=guild,
            channel=channel,
            user=user,
            command_name=command.name,
            params=params,
            output="",
            result="success",
        )

    @client.event
    async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
        guild = interaction.guild
        channel = interaction.channel
        user = interaction.user
        params = {}
        try:
            if interaction.namespace:
                for key, value in vars(interaction.namespace).items():
                    if key not in ("guild", "channel", "user", "member"):
                        params[key] = value
        except Exception:
            params = {}
        error_str = str(error)
        result = "failure"
        if isinstance(error, app_commands.MissingPermissions):
            error_str = "Missing required permissions"
        elif isinstance(error, app_commands.CommandNotFound):
            error_str = "Command not found"
        await command_logs_manager.log_command(
            guild=guild,
            channel=channel,
            user=user,
            command_name=getattr(interaction.command, "name", "unknown") if interaction.command else "unknown",
            params=params,
            output="",
            result=result,
            error=error_str,
        )
        # 既有的回覆邏輯
        if isinstance(error, app_commands.MissingPermissions):
            if not interaction.response.is_done():
                await interaction.response.send_message("你缺少必要權限。", ephemeral=True)
        elif isinstance(error, app_commands.CommandNotFound):
            if not interaction.response.is_done():
                await interaction.response.send_message("找不到指令。", ephemeral=True)
        else:
            logger.exception("Unhandled command error: %s", error)
            if not interaction.response.is_done():
                await interaction.response.send_message("發生未知錯誤，請稍後再試。", ephemeral=True)

    register_say_command(client.tree, i18n_manager, DATABASE_PATH)

    # Welcome/leave events
    @client.event
    async def on_member_join(member: discord.Member) -> None:
        await send_log_callback(member.guild.id, make_log_embed("成員加入", f"{_user_label(member)} 加入伺服器。"))
        await welcome_manager.send_welcome(member, joined=True)

    @client.event
    async def on_member_remove(member: discord.Member) -> None:
        await send_log_callback(member.guild.id, make_log_embed("成員離開", f"{_user_label(member)} 離開伺服器。"))
        await welcome_manager.send_welcome(member, joined=False)

    # Log channel command
    @client.tree.command(name="log", description="設定日誌頻道")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.describe(channel="日誌頻道")
    async def log_command(interaction: discord.Interaction, channel: discord.TextChannel) -> None:
        guild_id = interaction.guild_id
        if guild_id is None:
            await interaction.response.send_message("此指令只能在伺服器中使用。", ephemeral=True)
            return
        with closing(sqlite3_connect(DATABASE_PATH)) as connection, connection:
            connection.execute(
                """
                INSERT INTO log_channels (guild_id, channel_id) VALUES (?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET channel_id = excluded.channel_id
                """,
                (guild_id, channel.id),
            )
        await interaction.response.send_message(f"日誌頻道已設為 {channel.mention}。", ephemeral=True)

    async def _run_startup_tasks() -> None:
        """Bot 啟動時重新註冊所有持久化 View（角色面板、工單按鈕等）並啟動給獎工作者。"""
        for task in _STARTUP_TASKS:
            try:
                await task()
            except Exception:
                logger.exception("啟動任務 %s 執行失敗", getattr(task, "__name__", task))

    client.setup_hook = _run_startup_tasks

    return client


async def run_bot(token: str) -> None:
    client: commands.Bot | None = None
    try:
        client = create_bot()
        logger.info("Starting bot")
        await client.start(token)
    except RuntimeError as error:
        logger.exception("Could not configure the bot: %s", error)
    except discord.PrivilegedIntentsRequired:
        logger.exception("Server Members Intent is not enabled")
    except discord.LoginFailure:
        logger.exception("Invalid bot token")
    except Exception:
        logger.exception("Unexpected bot failure")
    finally:
        if client is not None and not client.is_closed():
            await client.close()


def main() -> None:
    token = get_token()
    if token is None:
        get_logger().error("Set DISCORD_TOKEN in the project .env file")
        print("錯誤：請在專案資料夾的 .env 設定 DISCORD_TOKEN。")
        raise SystemExit(1)
    asyncio.run(run_bot(token))


if __name__ == "__main__":
    main()
