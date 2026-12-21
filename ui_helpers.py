"""Discord Embed 與 UI 共用輔助模組

提供統一的 Embed 建立、按鈕樣式、顏色定義及視覺輔助函式，
確保整個 Bot 的視覺風格一致（紫色系主題、簡潔排版、手機版優化）。
"""

import discord
from i18n import TranslationManager

# 統一顏色主題（紫色系）
COLOR_PRIMARY = discord.Color.from_rgb(138, 43, 226)      # 藍紫色
COLOR_SUCCESS = discord.Color.from_rgb(46, 204, 113)      # 綠色
COLOR_ERROR = discord.Color.from_rgb(231, 76, 60)         # 紅色
COLOR_WARNING = discord.Color.from_rgb(241, 196, 15)      # 黃色
COLOR_INFO = discord.Color.from_rgb(52, 152, 219)         # 藍色
COLOR_SECONDARY = discord.Color.from_rgb(149, 165, 166)   # 灰色

# Embed 預設顏色
DEFAULT_EMBED_COLOR = COLOR_PRIMARY


def make_embed(
    title: str | None = None,
    description: str | None = None,
    color: discord.Color | int = DEFAULT_EMBED_COLOR,
    timestamp: bool = True,
) -> discord.Embed:
    """建立統一風格的 Embed。

    Args:
        title: 標題
        description: 描述文字
        color: Embed 顏色
        timestamp: 是否加入時間戳
    """
    embed = discord.Embed(
        title=title,
        description=description,
        color=color,
    )
    if timestamp:
        embed.timestamp = discord.utils.utcnow()
    return embed


def make_success_embed(
    title: str, description: str | None = None, **kwargs
) -> discord.Embed:
    """建立成功訊息 Embed（綠色）。"""
    return make_embed(
        title=f"✅ {title}",
        description=description,
        color=COLOR_SUCCESS,
        **kwargs,
    )


def make_error_embed(
    title: str, description: str | None = None, **kwargs
) -> discord.Embed:
    """建立錯誤訊息 Embed（紅色）。"""
    return make_embed(
        title=f"❌ {title}",
        description=description,
        color=COLOR_ERROR,
        **kwargs,
    )


def make_warning_embed(
    title: str, description: str | None = None, **kwargs
) -> discord.Embed:
    """建立警告訊息 Embed（黃色）。"""
    return make_embed(
        title=f"⚠️ {title}",
        description=description,
        color=COLOR_WARNING,
        **kwargs,
    )


def make_info_embed(
    title: str, description: str | None = None, **kwargs
) -> discord.Embed:
    """建立資訊訊息 Embed（藍色）。"""
    return make_embed(
        title=f"ℹ️ {title}",
        description=description,
        color=COLOR_INFO,
        **kwargs,
    )


def add_field_safe(
    embed: discord.Embed,
    name: str,
    value: str,
    inline: bool = False,
) -> None:
    """安全地向 Embed 新增欄位，自動處理 Discord 長度限制。

    Discord 單個 Embed 欄位名稱上限 256 字元，值上限 1024 字元。
    """
    if len(name) > 256:
        name = name[:253] + "..."
    if len(value) > 1024:
        value = value[:1021] + "..."
    embed.add_field(name=name, value=value, inline=inline)


def format_countdown(seconds: int) -> str:
    """將秒數格式化為易讀的倒數時間字串。

    例如：3665 → "1 小時 1 分 5 秒"
    """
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
    """將 Unix 時間戳格式化為台灣時區的完整日期時間字串。

    格式：2024 年 1 月 15 日，星期一，下午 03:30
    """
    import datetime

    dt = datetime.datetime.fromtimestamp(timestamp, tz=datetime.timezone(datetime.timedelta(hours=8)))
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
    """建立身分組面板 Embed（紫色系，簡潔風格）。"""
    embed = make_embed(
        title=t.t("reaction_roles.embed.title", guild_id=guild_id, user_id=user_id),
        description=t.t(
            "reaction_roles.embed.description",
            guild_id=guild_id,
            user_id=user_id,
        ),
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
) -> discord.Embed:
    """建立統一的抽獎 Embed，資訊分區排列，適合手機閱讀。"""
    embed = make_embed(
        title=t.t("giveaway.embed.title", guild_id=guild_id, user_id=user_id),
        description=(
            t.t("giveaway.embed.description", guild_id=guild_id, user_id=user_id).format(
                description=description
            )
            if description
            else None
        ),
        color=COLOR_PRIMARY,
    )

    # 相關資訊區塊
    info_lines = []
    if host:
        info_lines.append(
            t.t("giveaway.embed.host", guild_id=guild_id, user_id=user_id).format(host=host)
        )
    if prize:
        info_lines.append(
            t.t("giveaway.embed.prize", guild_id=guild_id, user_id=user_id).format(prize=prize)
        )
    info_lines.append(
        t.t("giveaway.embed.winners", guild_id=guild_id, user_id=user_id).format(count=winner_count)
    )
    info_lines.append(
        t.t("giveaway.embed.participants", guild_id=guild_id, user_id=user_id).format(count=participant_count)
    )
    if ends_at:
        info_lines.append(
            t.t("giveaway.embed.ends_at", guild_id=guild_id, user_id=user_id).format(
                time=format_datetime_taiwan(ends_at)
            )
        )
    if countdown_seconds is not None:
        info_lines.append(
            t.t("giveaway.embed.countdown", guild_id=guild_id, user_id=user_id).format(
                time=format_countdown(countdown_seconds)
            )
        )

    if info_lines:
        add_field_safe(
            embed,
            t.t("giveaway.embed.info_title", guild_id=guild_id, user_id=user_id),
            "\n".join(info_lines),
            inline=False,
        )

    if giveaway_id:
        embed.set_footer(
            text=t.t("giveaway.embed.footer", guild_id=guild_id, user_id=user_id).format(id=giveaway_id)
        )

    return embed


def make_welcome_embed(
    t: TranslationManager,
    guild_id: int | None = None,
    user_id: int | None = None,
    member_name: str = "",
    member_mention: str = "",
    server_name: str = "",
    is_leave: bool = False,
    inviter_name: str | None = None,
    inviter_code: str | None = None,
    bot_name: str = "Bot",
) -> discord.Embed:
    """建立歡迎/退出 Embed，視覺風格一致。"""
    if is_leave:
        title_key = "welcome.embed.leave_title"
        desc_key = "welcome.embed.leave_description"
        desc_kwargs = {"user": member_mention or member_name, "server": server_name}
    else:
        title_key = "welcome.embed.welcome_title"
        desc_key = "welcome.embed.welcome_description"
        desc_kwargs = {"user": member_mention or member_name, "server": server_name}

    embed = make_embed(
        title=t.t(title_key, guild_id=guild_id, user_id=user_id),
        description=t.t(desc_key, guild_id=guild_id, user_id=user_id, **desc_kwargs),
        color=COLOR_PRIMARY,
    )

    if inviter_name and inviter_code:
        add_field_safe(
            embed,
            "🔗 邀請來源",
            t.t("welcome.embed.inviter", guild_id=guild_id, user_id=user_id).format(
                inviter=inviter_name, code=inviter_code
            ),
            inline=False,
        )

    embed.set_footer(
        text=t.t(
            "welcome.embed.footer",
            guild_id=guild_id,
            user_id=user_id,
            bot_name=bot_name,
            time=discord.utils.utcnow().strftime("%Y-%m-%d %H:%M"),
        )
    )
    return embed


def make_ticket_confirm_embed(
    t: TranslationManager,
    guild_id: int | None = None,
    user_id: int | None = None,
    action: str = "close",
) -> discord.Embed:
    """建立工單關閉/刪除確認 Embed。"""
    if action == "delete":
        title_key = "ticket.delete.title"
        desc_key = "ticket.delete.description"
        color = COLOR_ERROR
    else:
        title_key = "ticket.close.title"
        desc_key = "ticket.close.description"
        color = COLOR_WARNING

    return make_embed(
        title=t.t(title_key, guild_id=guild_id, user_id=user_id),
        description=t.t(desc_key, guild_id=guild_id, user_id=user_id),
        color=color,
    )


def make_command_log_embed(
    t: TranslationManager,
    guild_id: int | None = None,
    user_id: int | None = None,
    user_mention: str = "",
    command_name: str = "",
    params: str = "",
    output: str = "",
    result: str = "success",
    error: str | None = None,
    time_str: str = "",
    channel: str = "",
    duration_ms: float | None = None,
) -> discord.Embed:
    """建立指令使用紀錄 Embed。"""
    result_text = t.t("command_logs.success", guild_id=guild_id, user_id=user_id) if result == "success" else t.t("command_logs.failure", guild_id=guild_id, user_id=user_id)
    color = COLOR_SUCCESS if result == "success" else COLOR_ERROR

    embed = make_embed(
        title=t.t("command_logs.title", guild_id=guild_id, user_id=user_id),
        color=color,
    )
    add_field_safe(embed, t.t("command_logs.user", guild_id=guild_id, user_id=user_id).format(user=user_mention), "", inline=False)
    add_field_safe(embed, t.t("command_logs.command", guild_id=guild_id, user_id=user_id).format(command=command_name), "", inline=False)
    if params:
        add_field_safe(embed, t.t("command_logs.parameters", guild_id=guild_id, user_id=user_id).format(params=params), "", inline=False)
    if output:
        add_field_safe(embed, t.t("command_logs.output", guild_id=guild_id, user_id=user_id).format(output=output), "", inline=False)
    add_field_safe(embed, t.t("command_logs.result", guild_id=guild_id, user_id=user_id).format(result=result_text), "", inline=False)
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
    """建立訊息編輯紀錄 Embed。"""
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
    """建立訊息刪除紀錄 Embed。"""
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
