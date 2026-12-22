"""Say 指令重新設計（Webhook 方式）

Bot 在指定頻道建立臨時 Webhook，使用 Webhook 發送訊息，發送完成後立即刪除 Webhook。
不保留多餘的 Webhook，不顯示引用回覆效果。
"""

import logging
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import discord
from discord import app_commands

from ui_helpers import COLOR_ERROR, COLOR_SUCCESS, make_embed

logger = logging.getLogger("discord_bot.say_webhook")

MAX_MESSAGE_LENGTH = 2000
MAX_NAME_LENGTH = 80


def initialize_say_database(database_path: Path) -> None:
    """確保 Say 相關資料表存在（目前主要用於 Webhook 配置快取，可擴展）。"""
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


def sqlite3_connect(database_path: Path):
    import sqlite3
    return sqlite3.connect(database_path, timeout=10)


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
    """使用 Webhook 發送訊息，發送完成後立即刪除 Webhook。

    Args:
        interaction: Discord 互動物件
        message: 要發送的內容
        channel: 目標頻道（預設為當前頻道）
        display_name: Webhook 顯示名稱
        avatar_url: Webhook 頭像網址
        t: TranslationManager 實例
        guild_id: 伺服器 ID
        user_id: 使用者 ID
    """
    target_channel = channel or interaction.channel
    if not isinstance(target_channel, discord.TextChannel):
        await _respond_error(interaction, t, guild_id, user_id, "say.error")
        return

    bot_member = target_channel.guild.me
    if bot_member is None or not target_channel.permissions_for(bot_member).manage_webhooks:
        await _respond_error(interaction, t, guild_id, user_id, "say.missing_webhook_permission")
        return

    webhook = None
    try:
        # 建立臨時 Webhook
        webhook_name = display_name or "Say Bot"
        if len(webhook_name) > MAX_NAME_LENGTH:
            webhook_name = webhook_name[:MAX_NAME_LENGTH]

        webhook = await target_channel.create_webhook(
            name=webhook_name,
            avatar=avatar_url,
            reason=f"Say command by {interaction.user} ({interaction.user.id})",
        )

        # 使用 Webhook 發送訊息（不顯示引用回覆）
        await webhook.send(
            message,
            username=webhook_name,
            avatar_url=avatar_url,
            allowed_mentions=discord.AllowedMentions.none(),
        )

        # 發送成功確認（ephemeral）
        await _respond_success(interaction, t, guild_id, user_id, "say.success")

        logger.info(
            "Say webhook message sent guild=%s channel=%s user=%s",
            target_channel.guild.id,
            target_channel.id,
            interaction.user.id,
        )

        # 記錄使用紀錄（若提供 database_path）
        if database_path is not None:
            try:
                with closing(sqlite3_connect(database_path)) as connection, connection:
                    connection.execute(
                        """
                        INSERT INTO say_webhook_usage
                        (guild_id, channel_id, user_id, created_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (
                            target_channel.guild.id,
                            target_channel.id,
                            interaction.user.id,
                            time.time(),
                        ),
                    )
            except Exception:
                logger.exception("Could not record say webhook usage")

    except discord.HTTPException as error:
        logger.error("Say webhook send failed (HTTP %s): %s", error.status, error)
        await _respond_error(
            interaction, t, guild_id, user_id, "say.send_failed", error=str(error)
        )
    except Exception:
        logger.exception("Say webhook unexpected error")
        await _respond_error(interaction, t, guild_id, user_id, "say.error")
    finally:
        # 無論成功或失敗，都盡可能清理臨時 Webhook
        if webhook is not None:
            try:
                await webhook.delete(reason="Say command cleanup")
            except discord.HTTPException as delete_error:
                logger.warning(
                    "Say webhook cleanup failed (HTTP %s): %s",
                    delete_error.status,
                    delete_error,
                )
                await _respond_error(
                    interaction, t, guild_id, user_id, "say.cleanup_failed", error=str(delete_error)
                )


async def _respond_success(
    interaction: discord.Interaction,
    t,
    guild_id: int | None,
    user_id: int | None,
    key: str,
) -> None:
    """發送成功回覆（ephemeral）。"""
    msg = t.t(key, guild_id=guild_id, user_id=user_id) if t else key
    embed = make_embed(title="✅ 成功", description=msg, color=COLOR_SUCCESS)
    if interaction.response.is_done():
        await interaction.followup.send(embed=embed, ephemeral=True)
    else:
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def _respond_error(
    interaction: discord.Interaction,
    t,
    guild_id: int | None,
    user_id: int | None,
    key: str,
    **kwargs,
) -> None:
    """發送錯誤回覆（ephemeral）。"""
    msg = t.t(key, guild_id=guild_id, user_id=user_id, **kwargs) if t else key
    embed = make_embed(title="❌ 錯誤", description=msg, color=COLOR_ERROR)
    if interaction.response.is_done():
        await interaction.followup.send(embed=embed, ephemeral=True)
    else:
        await interaction.response.send_message(embed=embed, ephemeral=True)


def register_say_command(tree: app_commands.CommandTree, t, database_path: Path) -> None:
    """註冊 /say 指令至命令樹。

    此函式供 bot.py 呼叫，將 Say 指令以 Webhook 方式註冊。
    """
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
            await interaction.response.send_message(
                "訊息長度不可超過 2000 個字元。",
                ephemeral=True,
            )
            return

        guild_id = interaction.guild_id
        user_id = interaction.user.id

        await handle_say_webhook(
            interaction=interaction,
            message=message,
            channel=channel,
            display_name=display_name,
            avatar_url=avatar_url,
            t=t,
            guild_id=guild_id,
            user_id=user_id,
            database_path=database_path,
        )
