"""歡迎與退出系統模組 - Welcome & Leave

支援：
- 歡迎與退出 Embed（紫色系，一致視覺風格）
- 管理員自訂設定（頻道、標題、內容、顏色、圖片）
- 自訂變數：{user}、{username}、{userid}、{server}、{member_count}、{created_at}、{joined_at}
- 邀請追蹤整合
- 多語言支援
- 資料持久化
"""

import logging
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import discord
from discord import app_commands

from i18n import TranslationManager
from ui_helpers import (
    COLOR_ERROR,
    COLOR_PRIMARY,
    COLOR_SUCCESS,
    COLOR_WARNING,
    add_field_safe,
    format_datetime_taiwan,
    make_embed,
    make_error_embed,
    make_success_embed,
)

logger = logging.getLogger("discord_bot.welcome")


def sqlite3_connect(database_path: Path):
    import sqlite3
    return sqlite3.connect(database_path, timeout=10)


def initialize_welcome_database(database_path: Path) -> None:
    """確保歡迎/退出設定資料表存在。"""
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
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_welcome_settings_guild
            ON welcome_settings(guild_id)
            """
        )


class WelcomeLeaveManager:
    """歡迎與退出訊息管理器。"""

    def __init__(
        self,
        database_path: Path,
        client: discord.Client,
        t: TranslationManager,
    ) -> None:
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
                "guild_id": guild_id,
                "welcome_channel_id": None,
                "leave_channel_id": None,
                "welcome_enabled": 1,
                "leave_enabled": 1,
                "welcome_title": None,
                "leave_title": None,
                "welcome_description": None,
                "leave_description": None,
                "welcome_color": 13843680,
                "leave_color": 13843680,
                "welcome_image": None,
                "leave_image": None,
            }

        return {
            "guild_id": row[0],
            "welcome_channel_id": row[1],
            "leave_channel_id": row[2],
            "welcome_enabled": bool(row[3]),
            "leave_enabled": bool(row[4]),
            "welcome_title": row[5],
            "leave_title": row[6],
            "welcome_description": row[7],
            "leave_description": row[8],
            "welcome_color": row[9],
            "leave_color": row[10],
            "welcome_image": row[11],
            "leave_image": row[12],
        }

    def _save_settings(self, guild_id: int, settings: dict[str, Any]) -> None:
        with closing(sqlite3_connect(self.database_path)) as connection, connection:
            connection.execute(
                """
                INSERT INTO welcome_settings (
                    guild_id, welcome_channel_id, leave_channel_id,
                    welcome_enabled, leave_enabled, welcome_title, leave_title,
                    welcome_description, leave_description, welcome_color,
                    leave_color, welcome_image, leave_image
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    guild_id,
                    settings.get("welcome_channel_id"),
                    settings.get("leave_channel_id"),
                    1 if settings.get("welcome_enabled") else 0,
                    1 if settings.get("leave_enabled") else 0,
                    settings.get("welcome_title"),
                    settings.get("leave_title"),
                    settings.get("welcome_description"),
                    settings.get("leave_description"),
                    settings.get("welcome_color", 13843680),
                    settings.get("leave_color", 13843680),
                    settings.get("welcome_image"),
                    settings.get("leave_image"),
                ),
            )

    def _get_member(self, guild: discord.Guild, user_id: int) -> discord.Member | None:
        """取得成員資料（若無則回傳 None）。"""
        try:
            return guild.get_member(user_id)
        except Exception:
            return None

    def _get_inviter(self, guild_id: int, member_id: int) -> tuple[discord.User | None, str | None]:
        """取得邀請者與邀請代碼（若有）。"""
        try:
            with closing(sqlite3_connect(self.database_path)) as connection:
                row = connection.execute(
                    "SELECT inviter_id, invite_code FROM invited_members WHERE guild_id = ? AND member_id = ?",
                    (guild_id, member_id),
                ).fetchone()
            if row is None:
                return None, None
            return row[0], row[1]
        except Exception:
            logger.exception("無法讀取邀請來源")
            return None, None

    def _render_template(self, template: str, member: discord.Member, guild: discord.Guild, is_leave: bool) -> str:
        """渲染歡迎/退出訊息中的變數。"""
        guild_id = guild.id
        member_id = member.id
        joined_at = member.joined_at
        created_at = member.created_at

        # 嘗試從資料庫取得加入時間
        try:
            with closing(sqlite3_connect(self.database_path)) as connection:
                row = connection.execute(
                    "SELECT joined_at FROM welcome_settings WHERE guild_id = ?",
                    (guild_id,),
                ).fetchone()
        except Exception:
            row = None

        # 建議：joined_at 需由 Discord API 取得，若無則使用當前
        try:
            # 嘗試在頻道中查獲
            pass
        except Exception:
            pass

        replacements = {
            "{user}": member.mention,
            "{username}": member.display_name,
            "{userid}": str(member_id),
            "{server}": guild.name,
            "{member_count}": str(guild.member_count or 0),
            "{created_at}": format_datetime_taiwan(created_at.timestamp()) if created_at else "未知",
            "{joined_at}": format_datetime_taiwan(joined_at.timestamp()) if joined_at else "未知",
        }

        result = template
        for key, value in replacements.items():
            result = result.replace(key, value)

        return result

    def _build_embed(
        self,
        guild: discord.Guild,
        member: discord.Member,
        settings: dict[str, Any],
        is_leave: bool,
        inviter: discord.User | None = None,
        inviter_code: str | None = None,
    ) -> discord.Embed:
        """建立歡迎/退出 Embed。"""
        guild_id = guild.id
        user_id = member.id

        if is_leave:
            title = settings.get("leave_title") or self.t.t(
                "welcome.embed.leave_title", guild_id=guild_id, user_id=user_id
            )
            template = settings.get("leave_description") or self.t.t(
                "welcome.embed.leave_description",
                guild_id=guild_id,
                user_id=user_id,
            )
            color = settings.get("leave_color", 13843680)
            image = settings.get("leave_image")
        else:
            title = settings.get("welcome_title") or self.t.t(
                "welcome.embed.welcome_title", guild_id=guild_id, user_id=user_id
            )
            template = settings.get("welcome_description") or self.t.t(
                "welcome.embed.welcome_description",
                guild_id=guild_id,
                user_id=user_id,
            )
            color = settings.get("welcome_color", 13843680)
            image = settings.get("welcome_image")

        description = self._render_template(template, member, guild, is_leave)

        embed = make_embed(
            title=title,
            description=description,
            color=discord.Color(color) if color else COLOR_PRIMARY,
        )

        # 加入圖片
        if image:
            try:
                embed.set_image(url=image)
            except Exception:
                pass

        # 加入邀請來源
        if inviter is not None and inviter_code:
            add_field_safe(
                embed,
                "🔗 邀請來源",
                self.t.t("welcome.embed.inviter", guild_id=guild_id, user_id=user_id).format(
                    inviter=inviter.mention, code=inviter_code
                ),
                inline=False,
            )

        # 設定頁腳
        bot_name = self.client.user.name if self.client.user else "Bot"
        embed.set_footer(
            text=self.t.t(
                "welcome.embed.footer",
                guild_id=guild_id,
                user_id=user_id,
                bot_name=bot_name,
                time=discord.utils.utcnow().strftime("%Y-%m-%d %H:%M"),
            )
        )

        return embed

    async def send_welcome(self, member: discord.Member) -> None:
        """發送歡迎訊息。"""
        guild = member.guild
        if guild is None:
            return

        settings = self._get_settings(guild.id)
        if not settings.get("welcome_enabled"):
            return

        channel_id = settings.get("welcome_channel_id")
        if channel_id is None:
            return

        channel = guild.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            logger.error("歡迎頻道無效：%s", channel_id)
            return

        bot_member = guild.me
        if bot_member is None or not channel.permissions_for(bot_member).send_messages:
            logger.error("缺少歡迎頻道發送權限：%s", channel_id)
            return

        inviter_id, inviter_code = self._get_inviter(guild.id, member.id)
        inviter = guild.get_member(inviter_id) if inviter_id else None
        if inviter is None and inviter_id:
            try:
                inviter = self.client.get_user(inviter_id)
            except Exception:
                inviter = None

        embed = self._build_embed(guild, member, settings, is_leave=False, inviter=inviter, inviter_code=inviter_code)

        try:
            await channel.send(embed=embed)
        except discord.HTTPException:
            logger.exception("歡迎訊息發送失敗")

    async def send_leave(self, member: discord.Member) -> None:
        """發送退出訊息。"""
        guild = member.guild
        if guild is None:
            return

        settings = self._get_settings(guild.id)
        if not settings.get("leave_enabled"):
            return

        channel_id = settings.get("leave_channel_id")
        if channel_id is None:
            return

        channel = guild.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            logger.error("退出頻道無效：%s", channel_id)
            return

        bot_member = guild.me
        if bot_member is None or not channel.permissions_for(bot_member).send_messages:
            logger.error("缺少退出頻道發送權限：%s", channel_id)
            return

        # 離開時成員可能已從 guild 中移除，嘗試取得基本資料
        display_name = member.display_name
        member_id = member.id
        # 若成員已無法取得，則簡化訊息
        if member.joined_at is None:
            # 嘗試從缓存或 API 取得
            try:
                member = guild.get_member(member_id) or member
            except Exception:
                pass

        embed = self._build_embed(guild, member, settings, is_leave=True)

        try:
            await channel.send(embed=embed)
        except discord.HTTPException:
            logger.exception("退出訊息發送失敗")

    # ------------------------------------------------------------------
    # 指令
    # ------------------------------------------------------------------
    async def register_command(self, tree: app_commands.CommandTree) -> None:
        """註冊歡迎/退出設定指令。"""

        welcome_group = app_commands.Group(
            name="welcome",
            description="設定歡迎與退出訊息",
            default_permissions=discord.Permissions(manage_guild=True),
        )

        @welcome_group.command(
            name="set",
            description="設定歡迎訊息頻道",
        )
        @app_commands.checks.has_permissions(manage_guild=True)
        @app_commands.describe(channel="歡迎訊息發送頻道")
        async def welcome_set(
            interaction: discord.Interaction,
            channel: discord.TextChannel,
        ) -> None:
            guild_id = interaction.guild_id
            if guild_id is None:
                await interaction.response.send_message(
                    "此指令只能在伺服器中使用。",
                    ephemeral=True,
                )
                return

            settings = self._get_settings(guild_id)
            settings["welcome_channel_id"] = channel.id
            self._save_settings(guild_id, settings)

            await interaction.response.send_message(
                self.t.t(
                    "welcome.set.success",
                    guild_id=guild_id,
                ).format(channel=channel.mention),
                ephemeral=True,
            )

        @welcome_group.command(
            name="remove",
            description="移除歡迎訊息頻道設定",
        )
        @app_commands.checks.has_permissions(manage_guild=True)
        async def welcome_remove(interaction: discord.Interaction) -> None:
            guild_id = interaction.guild_id
            if guild_id is None:
                await interaction.response.send_message(
                    "此指令只能在伺服器中使用。",
                    ephemeral=True,
                )
                return

            settings = self._get_settings(guild_id)
            if settings.get("welcome_channel_id") is None:
                await interaction.response.send_message(
                    "此伺服器目前沒有設定歡迎頻道。",
                    ephemeral=True,
                )
                return

            settings["welcome_channel_id"] = None
            self._save_settings(guild_id, settings)

            await interaction.response.send_message(
                "已移除歡迎頻道設定。",
                ephemeral=True,
            )

        @welcome_group.command(
            name="leave",
            description="設定退出訊息頻道",
        )
        @app_commands.checks.has_permissions(manage_guild=True)
        @app_commands.describe(channel="退出訊息發送頻道")
        async def welcome_leave(
            interaction: discord.Interaction,
            channel: discord.TextChannel,
        ) -> None:
            guild_id = interaction.guild_id
            if guild_id is None:
                await interaction.response.send_message(
                    "此指令只能在伺服器中使用。",
                    ephemeral=True,
                )
                return

            settings = self._get_settings(guild_id)
            settings["leave_channel_id"] = channel.id
            self._save_settings(guild_id, settings)

            await interaction.response.send_message(
                f"退出頻道已設定為：{channel.mention}",
                ephemeral=True,
            )

        @welcome_group.command(
            name="set_title",
            description="自訂歡迎/退出標題",
        )
        @app_commands.checks.has_permissions(manage_guild=True)
        @app_commands.describe(
            kind="選擇歡迎(welcome)或退出(leave)",
            title="新標題"
        )
        async def welcome_set_title(
            interaction: discord.Interaction,
            kind: str,
            title: str,
        ) -> None:
            guild_id = interaction.guild_id
            if guild_id is None:
                await interaction.response.send_message(
                    "此指令只能在伺服器中使用。",
                    ephemeral=True,
                )
                return

            settings = self._get_settings(guild_id)
            if kind.lower() == "leave":
                settings["leave_title"] = title
            else:
                settings["welcome_title"] = title
            self._save_settings(guild_id, settings)

            await interaction.response.send_message(
                f"標題已更新為：{title}",
                ephemeral=True,
            )

        @welcome_group.command(
            name="set_description",
            description="自訂歡迎/退出內容",
        )
        @app_commands.checks.has_permissions(manage_guild=True)
        @app_commands.describe(
            kind="選擇歡迎(welcome)或退出(leave)",
            description="新內容（可使用變數：{user}, {username}, {userid}, {server}, {member_count}, {created_at}, {joined_at}）"
        )
        async def welcome_set_description(
            interaction: discord.Interaction,
            kind: str,
            description: str,
        ) -> None:
            guild_id = interaction.guild_id
            if guild_id is None:
                await interaction.response.send_message(
                    "此指令只能在伺服器中使用。",
                    ephemeral=True,
                )
                return

            settings = self._get_settings(guild_id)
            if kind.lower() == "leave":
                settings["leave_description"] = description
            else:
                settings["welcome_description"] = description
            self._save_settings(guild_id, settings)

            await interaction.response.send_message(
                "內容已更新。",
                ephemeral=True,
            )

        @welcome_group.command(
            name="set_color",
            description="自訂 Embed 顏色",
        )
        @app_commands.checks.has_permissions(manage_guild=True)
        @app_commands.describe(
            kind="選擇歡迎(welcome)或退出(leave)",
            color="顏色代碼（如 0x00BFFF）"
        )
        async def welcome_set_color(
            interaction: discord.Interaction,
            kind: str,
            color: str,
        ) -> None:
            guild_id = interaction.guild_id
            if guild_id is None:
                await interaction.response.send_message(
                    "此指令只能在伺服器中使用。",
                    ephemeral=True,
                )
                return

            try:
                color_value = int(color.replace("0x", "").replace("#", ""), 16)
            except ValueError:
                await interaction.response.send_message(
                    "無效的顏色代碼。",
                    ephemeral=True,
                )
                return

            settings = self._get_settings(guild_id)
            if kind.lower() == "leave":
                settings["leave_color"] = color_value
            else:
                settings["welcome_color"] = color_value
            self._save_settings(guild_id, settings)

            await interaction.response.send_message(
                f"顏色已設定為：{color}",
                ephemeral=True,
            )

        @welcome_group.command(
            name="set_image",
            description="自訂 Embed 圖片",
        )
        @app_commands.checks.has_permissions(manage_guild=True)
        @app_commands.describe(
            kind="選擇歡迎(welcome)或退出(leave)",
            image_url="圖片網址"
        )
        async def welcome_set_image(
            interaction: discord.Interaction,
            kind: str,
            image_url: str,
        ) -> None:
            guild_id = interaction.guild_id
            if guild_id is None:
                await interaction.response.send_message(
                    "此指令只能在伺服器中使用。",
                    ephemeral=True,
                )
                return

            settings = self._get_settings(guild_id)
            if kind.lower() == "leave":
                settings["leave_image"] = image_url
            else:
                settings["welcome_image"] = image_url
            self._save_settings(guild_id, settings)

            await interaction.response.send_message(
                "圖片已設定。",
                ephemeral=True,
            )

        @welcome_group.command(
            name="toggle",
            description="開啟或關閉歡迎/退出功能",
        )
        @app_commands.checks.has_permissions(manage_guild=True)
        @app_commands.describe(
            kind="選擇歡迎(welcome)或退出(leave)",
            enable="true/false"
        )
        async def welcome_toggle(
            interaction: discord.Interaction,
            kind: str,
            enable: bool,
        ) -> None:
            guild_id = interaction.guild_id
            if guild_id is None:
                await interaction.response.send_message(
                    "此指令只能在伺服器中使用。",
                    ephemeral=True,
                )
                return

            settings = self._get_settings(guild_id)
            if kind.lower() == "leave":
                settings["leave_enabled"] = enable
            else:
                settings["welcome_enabled"] = enable
            self._save_settings(guild_id, settings)

            await interaction.response.send_message(
                f"已{'啟用' if enable else '關閉'} {kind} 訊息。",
                ephemeral=True,
            )

        @welcome_group.command(
            name="preview",
            description="預覽目前設定的訊息",
        )
        @app_commands.checks.has_permissions(manage_guild=True)
        async def welcome_preview(interaction: discord.Interaction) -> None:
            guild_id = interaction.guild_id
            if guild_id is None:
                await interaction.response.send_message(
                    "此指令只能在伺服器中使用。",
                    ephemeral=True,
                )
                return

            settings = self._get_settings(guild_id)

            # 製作預覽用成員（若無則使用 self）
            if interaction.guild.me is None:
                await interaction.response.send_message(
                    "無法取得成員資料。",
                    ephemeral=True,
                )
                return

            # 將 self 當預覽成員（實際使用時會換成新成員）
            embed = self._build_embed(
                interaction.guild,
                interaction.user,  # 預覽用者
                settings,
                is_leave=False,
            )

            embed.set_footer(
                text="🔍 預覽（實際發送時會使用新加入成員資料）"
            )

            embed2 = self._build_embed(
                interaction.guild,
                interaction.user,  # 預覽用者
                settings,
                is_leave=True,
            )
            embed2.set_footer(
                text="🔍 預覽（實際發送時會使用離開成員資料）"
            )

            embed = discord.Embed(
                title="歡迎訊息預覽",
                description="預覽下方兩則訊息。",
                color=COLOR_PRIMARY,
            )
            embed.set_thumbnail(url="https://example.com/preview.png")

            # 直接發送兩則 Embed
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="歡迎訊息預覽",
                    description="預覽下方兩則訊息（可能需編輯頻道權限）",
                    color=COLOR_PRIMARY,
                ),
                ephemeral=True,
            )
            await interaction.channel.send(embed=embed, ephemeral=False)
            await interaction.channel.send(embed=embed2, ephemeral=False)

        tree.add_command(welcome_group)
