"""翻譯資料（從 locales/en-US.json 與 locales/zh-TW.json 匯入）。"""

EN_TRANSLATIONS = {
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

ZH_TRANSLATIONS = {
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
