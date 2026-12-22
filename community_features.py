import asyncio
import logging
import sqlite3
import time
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands


def _user_label(user: discord.User | discord.Member | None) -> str:
    """以 escaped 顯示名稱記錄使用者，避免在日誌中暴露原始 ID 與提及。"""
    if user is None:
        return "未知使用者"
    name = getattr(user, "display_name", None) or getattr(
        user, "name", None
    ) or "未知使用者"
    return discord.utils.escape_markdown(str(name))


def initialize_community_database(database_path: Path) -> None:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database_path)) as connection, connection:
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
        connection.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_tickets_one_open_per_member
            ON tickets (guild_id, user_id)
            WHERE status IN ('creating', 'open', 'closing')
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
            CREATE TABLE IF NOT EXISTS invite_baselines (
                guild_id INTEGER PRIMARY KEY,
                initialized_at REAL NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS invite_snapshots (
                guild_id INTEGER NOT NULL,
                code TEXT NOT NULL,
                inviter_id INTEGER,
                uses INTEGER NOT NULL,
                PRIMARY KEY (guild_id, code)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS invited_members (
                guild_id INTEGER NOT NULL,
                member_id INTEGER NOT NULL,
                inviter_id INTEGER NOT NULL,
                invite_code TEXT NOT NULL,
                PRIMARY KEY (guild_id, member_id)
            )
            """
        )


def apply_invite_snapshot(
    connection: sqlite3.Connection,
    guild_id: int,
    snapshot: Iterable[tuple[str, int, int | None]],
    member_id: int | None = None,
) -> tuple[int, str] | None:
    current = {
        code: (max(0, uses), inviter_id)
        for code, uses, inviter_id in snapshot
    }
    initialized = connection.execute(
        "SELECT 1 FROM invite_baselines WHERE guild_id = ?",
        (guild_id,),
    ).fetchone()
    attribution: tuple[int, str] | None = None

    if initialized is None:
        connection.execute(
            "INSERT INTO invite_baselines (guild_id, initialized_at) VALUES (?, ?)",
            (guild_id, time.time()),
        )
        historical_uses: dict[int, int] = {}
        for uses, inviter_id in current.values():
            if inviter_id is not None:
                historical_uses[inviter_id] = (
                    historical_uses.get(inviter_id, 0) + uses
                )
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
        previous = {
            code: (uses, inviter_id)
            for code, uses, inviter_id in connection.execute(
                """
                SELECT code, uses, inviter_id
                FROM invite_snapshots
                WHERE guild_id = ?
                """,
                (guild_id,),
            ).fetchall()
        }
        increases: list[tuple[int, str, int]] = []
        for code, (uses, inviter_id) in current.items():
            previous_uses = previous.get(code, (0, inviter_id))[0]
            increase = max(0, uses - previous_uses)
            if increase and inviter_id is not None:
                connection.execute(
                    """
                    INSERT INTO invite_stats (guild_id, inviter_id, regular)
                    VALUES (?, ?, ?)
                    ON CONFLICT (guild_id, inviter_id)
                    DO UPDATE SET regular = regular + excluded.regular
                    """,
                    (guild_id, inviter_id, increase),
                )
                increases.append((inviter_id, code, increase))
        if len(increases) == 1 and increases[0][2] == 1:
            attribution = (increases[0][0], increases[0][1])

        removed_codes = previous.keys() - current.keys()
        connection.executemany(
            "DELETE FROM invite_snapshots WHERE guild_id = ? AND code = ?",
            [(guild_id, code) for code in removed_codes],
        )

    connection.executemany(
        """
        INSERT INTO invite_snapshots (guild_id, code, inviter_id, uses)
        VALUES (?, ?, ?, ?)
        ON CONFLICT (guild_id, code)
        DO UPDATE SET inviter_id = excluded.inviter_id, uses = excluded.uses
        """,
        [
            (guild_id, code, inviter_id, uses)
            for code, (uses, inviter_id) in current.items()
        ],
    )
    if member_id is not None and attribution is not None:
        inviter_id, code = attribution
        connection.execute(
            """
            INSERT OR REPLACE INTO invited_members (
                guild_id, member_id, inviter_id, invite_code
            ) VALUES (?, ?, ?, ?)
            """,
            (guild_id, member_id, inviter_id, code),
        )
    return attribution


def register_community_features(
    client: commands.Bot,
    database_path: Path,
    logger: logging.Logger,
    send_log=None,
    make_log_embed=None,
) -> None:
    initialize_community_database(database_path)
    invite_locks: dict[int, asyncio.Lock] = {}

    async def log_ticket(
        guild_id: int,
        title: str,
        description: str,
    ) -> None:
        if send_log is None or make_log_embed is None:
            return
        try:
            await send_log(
                guild_id,
                make_log_embed(title, description),
            )
        except Exception:
            logger.exception("Could not send ticket log")

    async def open_ticket(interaction: discord.Interaction) -> None:
        guild = interaction.guild
        member = interaction.user
        message = interaction.message
        if (
            guild is None
            or not isinstance(member, discord.Member)
            or message is None
        ):
            await interaction.response.send_message(
                "請在伺服器的工單面板中開單。",
                ephemeral=True,
            )
            return
        bot_member = guild.me
        if bot_member is None or not bot_member.guild_permissions.manage_channels:
            await interaction.response.send_message(
                "Bot 需要「管理頻道」權限才能建立及刪除工單。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            with closing(
                sqlite3.connect(database_path, timeout=5)
            ) as connection, connection:
                panel = connection.execute(
                    """
                    SELECT 1 FROM ticket_panels
                    WHERE message_id = ? AND guild_id = ?
                    """,
                    (message.id, guild.id),
                ).fetchone()
                settings = connection.execute(
                    """
                    SELECT staff_role_id, category_id
                    FROM ticket_settings
                    WHERE guild_id = ?
                    """,
                    (guild.id,),
                ).fetchone()
        except sqlite3.Error:
            logger.exception("Could not load ticket settings")
            await interaction.followup.send(
                "讀取開單設定失敗，請稍後再試。",
                ephemeral=True,
            )
            return
        if panel is None or settings is None:
            await interaction.followup.send(
                "這個面板尚未設定或已停用，請聯絡管理員。",
                ephemeral=True,
            )
            return
        staff_role = guild.get_role(settings[0])
        category = (
            guild.get_channel(settings[1])
            if settings[1] is not None
            else None
        )
        if staff_role is None or (
            settings[1] is not None
            and not isinstance(category, discord.CategoryChannel)
        ):
            await interaction.followup.send(
                "支援身分組或工單分類已不存在，請管理員重新設定。",
                ephemeral=True,
            )
            return

        try:
            with closing(
                sqlite3.connect(database_path, timeout=5)
            ) as connection, connection:
                existing = connection.execute(
                    """
                    SELECT ticket_id, channel_id, status, created_at
                    FROM tickets
                    WHERE guild_id = ? AND user_id = ?
                      AND status IN ('creating', 'open', 'closing')
                    """,
                    (guild.id, member.id),
                ).fetchone()
                if (
                    existing is not None
                    and existing[2] in {"open", "closing"}
                    and existing[1] is not None
                    and guild.get_channel(existing[1]) is None
                ):
                    connection.execute(
                        "DELETE FROM tickets WHERE ticket_id = ?",
                        (existing[0],),
                    )
                    existing = None
                if (
                    existing is not None
                    and existing[2] == "creating"
                    and time.time() - existing[3] > 300
                ):
                    connection.execute(
                        "DELETE FROM tickets WHERE ticket_id = ?",
                        (existing[0],),
                    )
                    existing = None
                if existing is None:
                    cursor = connection.execute(
                        """
                        INSERT INTO tickets (
                            guild_id, user_id, status, created_at
                        ) VALUES (?, ?, 'creating', ?)
                        """,
                        (guild.id, member.id, time.time()),
                    )
                    ticket_id = cursor.lastrowid
                else:
                    ticket_id = None
        except sqlite3.IntegrityError:
            existing = None
            try:
                with closing(
                    sqlite3.connect(database_path, timeout=5)
                ) as connection:
                    existing = connection.execute(
                        """
                        SELECT channel_id, status
                        FROM tickets
                        WHERE guild_id = ? AND user_id = ?
                          AND status IN ('creating', 'open', 'closing')
                        """,
                        (guild.id, member.id),
                    ).fetchone()
            except sqlite3.Error:
                logger.exception("Could not inspect existing ticket")
            if existing is not None and existing[0] is not None:
                existing_channel = guild.get_channel(existing[0])
                if existing_channel is not None:
                    await interaction.followup.send(
                        f"你已有開啟中的工單：{existing_channel.mention}",
                        ephemeral=True,
                    )
                    return
            await interaction.followup.send(
                "你的工單正在建立中，請稍後再試。",
                ephemeral=True,
            )
            return
        except sqlite3.Error:
            logger.exception("Could not reserve ticket")
            await interaction.followup.send(
                "建立工單失敗，請稍後再試。",
                ephemeral=True,
            )
            return

        if ticket_id is None:
            existing_channel = guild.get_channel(existing[1]) if existing[1] else None
            if existing_channel is not None:
                await interaction.followup.send(
                    f"你已有開啟中的工單：{existing_channel.mention}",
                    ephemeral=True,
                )
            else:
                await interaction.followup.send(
                    "你的工單正在建立中，請稍後再試。",
                    ephemeral=True,
                )
            return

        bot_member = guild.me
        if bot_member is None:
            _remove_ticket_record(database_path, ticket_id, logger)
            await interaction.followup.send(
                "目前無法取得 Bot 的伺服器成員資料。",
                ephemeral=True,
            )
            return
        safe_name = "".join(
            character if character.isascii() and character.isalnum() else "-"
            for character in member.name.lower()
        ).strip("-")
        channel_name = f"ticket-{(safe_name or str(member.id))[:85]}"
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            bot_member: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_channels=True,
            ),
            member: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
            ),
            staff_role: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
            ),
        }
        try:
            channel = await guild.create_text_channel(
                channel_name,
                category=category,
                overwrites=overwrites,
                reason=f"Ticket opened by {member} ({member.id})",
            )
        except discord.HTTPException as error:
            logger.error("Could not create ticket channel (HTTP %s)", error.status)
            _remove_ticket_record(database_path, ticket_id, logger)
            await interaction.followup.send(
                "開單失敗，請確認 Bot 有管理頻道及檢視頻道的權限。",
                ephemeral=True,
            )
            return

        try:
            with closing(
                sqlite3.connect(database_path, timeout=5)
            ) as connection, connection:
                connection.execute(
                    """
                    UPDATE tickets SET channel_id = ?, status = 'open'
                    WHERE ticket_id = ? AND status = 'creating'
                    """,
                    (channel.id, ticket_id),
                )
        except sqlite3.Error:
            logger.exception("Could not save created ticket channel")
            await _delete_ticket_channel(channel, logger)
            _remove_ticket_record(database_path, ticket_id, logger)
            await interaction.followup.send(
                "工單頻道建立後無法儲存資料，已嘗試清理頻道；請聯絡管理員。",
                ephemeral=True,
            )
            return

        await log_ticket(
            guild.id,
            "工單開啟",
            f"用戶：{_user_label(member)}\n"
            f"工單頻道：{channel.name}\n"
            f"工單 ID：{ticket_id}\n"
            f"支援人員：{staff_role.name}",
        )

        try:
            await channel.send(
                f"{member.mention}，請在此描述你需要的協助。\n"
                f"支援人員：{staff_role.mention}",
                view=TicketCloseView(),
                allowed_mentions=discord.AllowedMentions(
                    users=[member],
                    roles=[staff_role],
                    everyone=False,
                ),
            )
        except discord.HTTPException as error:
            logger.error("Could not send ticket welcome message (HTTP %s)", error.status)
            await _delete_ticket_channel(channel, logger)
            _remove_ticket_record(database_path, ticket_id, logger)
            await interaction.followup.send(
                "工單訊息傳送失敗，已嘗試刪除工單頻道。",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            embed=discord.Embed(
                title="🎫 工單已建立",
                description=f"頻道：{channel.mention}\n"
                f"請在此描述你需要的協助。",
                color=discord.Color.green(),
            ),
            ephemeral=True,
        )

    async def close_ticket(interaction: discord.Interaction) -> None:
        guild = interaction.guild
        member = interaction.user
        channel = interaction.channel
        if (
            guild is None
            or not isinstance(member, discord.Member)
            or not isinstance(channel, discord.TextChannel)
        ):
            await interaction.response.send_message(
                "此按鈕只能用於伺服器的工單頻道。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            with closing(
                sqlite3.connect(database_path, timeout=5)
            ) as connection, connection:
                ticket = connection.execute(
                    """
                    SELECT ticket_id, user_id, status
                    FROM tickets
                    WHERE guild_id = ? AND channel_id = ?
                    """,
                    (guild.id, channel.id),
                ).fetchone()
        except sqlite3.Error:
            logger.exception("Could not load ticket for closing")
            await interaction.followup.send(
                "關閉工單失敗，請稍後再試。",
                ephemeral=True,
            )
            return

        if ticket is None or ticket[2] not in {"open", "closing"}:
            await interaction.followup.send(
                "這不是有效的開啟中工單。",
                ephemeral=True,
            )
            return

        # 第一階段：顯示確認介面
        confirm_view = TicketCloseConfirmView(ticket[0], guild.id, channel.id)
        embed = discord.Embed(
            title="🔒 確定要關閉這張工單嗎？",
            description=(
                "關閉後將停止一般使用者在此工單內發言。"
                "\n\n"
                "✅ 確認關閉 執行關閉流程"
                "\n❌ 取消操作 保留原本工單"
                "\n\n"
                "確認介面將在 2 分鐘後失效"
            ),
            color=discord.Color.orange(),
        )
        await interaction.followup.send(
            embed=embed,
            view=confirm_view,
            ephemeral=True,
        )

    async def confirm_close_ticket(
        interaction: discord.Interaction,
        ticket_id: int,
        guild_id: int,
        channel_id: int,
    ) -> None:
        """執行工單關閉（確認後）。"""
        guild = interaction.guild
        member = interaction.user
        if guild is None:
            return
        channel = guild.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            await interaction.followup.send(
                "工單頻道已不存在。",
                ephemeral=True,
            )
            return

        try:
            with closing(
                sqlite3.connect(database_path, timeout=5)
            ) as connection, connection:
                ticket = connection.execute(
                    """
                    SELECT ticket_id, user_id, status
                    FROM tickets
                    WHERE ticket_id = ? AND guild_id = ?
                    """,
                    (ticket_id, guild_id),
                ).fetchone()
        except sqlite3.Error:
            logger.exception("Could not load ticket for confirmed closing")
            await interaction.followup.send(
                "關閉工單失敗，請稍後再試。",
                ephemeral=True,
            )
            return

        if ticket is None or ticket[2] not in {"open", "closing"}:
            await interaction.followup.send(
                "這不是有效的開啟中工單。",
                ephemeral=True,
            )
            return

        # 檢查權限
        try:
            with closing(
                sqlite3.connect(database_path, timeout=5)
            ) as connection:
                row = connection.execute(
                    "SELECT staff_role_id FROM ticket_settings WHERE guild_id = ?",
                    (guild_id,),
                ).fetchone()
                staff_role_id = row[0] if row else None
        except sqlite3.Error:
            logger.exception("Could not read ticket staff role")
            await interaction.followup.send(
                "無法確認支援人員權限，工單未關閉。",
                ephemeral=True,
            )
            return

        staff_role = guild.get_role(staff_role_id) if staff_role_id else None
        is_staff = (
            staff_role is not None
            and staff_role in member.roles
        )
        if member.id != ticket[1] and not is_staff and not member.guild_permissions.manage_guild:
            await interaction.followup.send(
                "只有開單者、支援人員或管理員可以關閉工單。",
                ephemeral=True,
            )
            return

        # 執行關閉
        try:
            with closing(
                sqlite3.connect(database_path, timeout=5)
            ) as connection, connection:
                connection.execute(
                    "UPDATE tickets SET status = 'closing' WHERE ticket_id = ?",
                    (ticket[0],),
                )
        except sqlite3.Error:
            logger.exception("Could not mark ticket as closing")
            await interaction.followup.send(
                "儲存關單狀態失敗，工單未關閉。",
                ephemeral=True,
            )
            return

        # 工單關閉時，將頻道名稱從 ticket- 開頭改為 close- 開頭，
        # 方便一眼區分已結束的工單。
        if channel.name.startswith("ticket-"):
            try:
                await channel.edit(name="close-" + channel.name[len("ticket-"):])
            except discord.HTTPException:
                logger.exception("Could not rename ticket channel to close- prefix")

        await log_ticket(
            guild.id,
            "工單關閉",
            f"關閉者：{_user_label(member)}\n"
            f"原工單用戶：{_user_label(guild.get_member(ticket[1])) if guild else '未知使用者'}（{ticket[1]}）\n"
            f"工單頻道：{channel.name}\n"
            f"工單 ID：{ticket[0]}\n"
            "狀態：已關閉（未刪除頻道）",
        )
        await interaction.followup.send(
            embed=discord.Embed(
                title="🎫 工單已關閉",
                description="工單已關閉；管理員可刪除此工單頻道。",
                color=discord.Color.orange(),
            ),
            ephemeral=True,
        )

    async def delete_ticket(interaction: discord.Interaction) -> None:
        guild = interaction.guild
        member = interaction.user
        channel = interaction.channel
        if (
            guild is None
            or not isinstance(member, discord.Member)
            or not isinstance(channel, discord.TextChannel)
        ):
            await interaction.response.send_message(
                "此按鈕只能用於伺服器的工單頻道。",
                ephemeral=True,
            )
            return

        if not member.guild_permissions.manage_guild:
            await interaction.response.send_message(
                "刪除工單只有具備「管理伺服器」權限的成員可以執行。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            with closing(
                sqlite3.connect(database_path, timeout=5)
            ) as connection, connection:
                ticket = connection.execute(
                    """
                    SELECT ticket_id, user_id, status
                    FROM tickets
                    WHERE guild_id = ? AND channel_id = ?
                    """,
                    (guild.id, channel.id),
                ).fetchone()
        except sqlite3.Error:
            logger.exception("Could not load ticket for deletion")
            await interaction.followup.send(
                "刪除工單失敗，請稍後再試。",
                ephemeral=True,
            )
            return

        if ticket is None or ticket[2] not in {"open", "closing"}:
            await interaction.followup.send(
                "這不是有效的開啟中工單。",
                ephemeral=True,
            )
            return

        # 第一階段：顯示刪除確認介面
        confirm_view = TicketDeleteConfirmView(ticket[0], guild.id, channel.id)
        embed = discord.Embed(
            title="⚠️ 確定要永久刪除這張工單嗎？",
            description=(
                "此操作可能無法復原，請確認是否繼續。"
                "\n\n"
                "✅ 確認刪除 執行頻道刪除"
                "\n❌ 取消操作 保留原本工單"
                "\n\n"
                "確認介面將在 2 分鐘後失效"
            ),
            color=discord.Color.red(),
        )
        await interaction.followup.send(
            embed=embed,
            view=confirm_view,
            ephemeral=True,
        )

    async def confirm_delete_ticket(
        interaction: discord.Interaction,
        ticket_id: int,
        guild_id: int,
        channel_id: int,
    ) -> None:
        """執行工單刪除（確認後）。"""
        guild = interaction.guild
        member = interaction.user
        if guild is None:
            return
        channel = guild.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            await interaction.followup.send(
                "工單頻道已不存在。",
                ephemeral=True,
            )
            return

        # 再次檢查管理權限
        if not member.guild_permissions.manage_guild:
            await interaction.followup.send(
                "刪除工單只有具備「管理伺服器」權限的成員可以執行。",
                ephemeral=True,
            )
            return

        # 再次確認工單狀態
        try:
            with closing(
                sqlite3.connect(database_path, timeout=5)
            ) as connection:
                ticket = connection.execute(
                    """
                    SELECT ticket_id, user_id, status
                    FROM tickets
                    WHERE ticket_id = ? AND guild_id = ?
                    """,
                    (ticket_id, guild_id),
                ).fetchone()
        except sqlite3.Error:
            logger.exception("Could not load ticket for confirmed deletion")
            await interaction.followup.send(
                "刪除工單失敗，請稍後再試。",
                ephemeral=True,
            )
            return

        if ticket is None or ticket[2] not in {"open", "closing"}:
            await interaction.followup.send(
                "這不是有效的開啟中工單。",
                ephemeral=True,
            )
            return

        try:
            with closing(
                sqlite3.connect(database_path, timeout=5)
            ) as connection, connection:
                connection.execute(
                    "UPDATE tickets SET status = 'closing' WHERE ticket_id = ?",
                    (ticket[0],),
                )
        except sqlite3.Error:
            logger.exception("Could not mark ticket as closing for deletion")
            await interaction.followup.send(
                "儲存刪除狀態失敗，工單未刪除。",
                ephemeral=True,
            )
            return

        try:
            await channel.delete(reason=f"Ticket deleted by {member} ({member.id})")
        except discord.HTTPException as error:
            logger.error("Could not delete ticket channel (HTTP %s)", error.status)
            try:
                with closing(
                    sqlite3.connect(database_path, timeout=5)
                ) as connection, connection:
                    connection.execute(
                        "UPDATE tickets SET status = 'open' WHERE ticket_id = ?",
                        (ticket[0],),
                    )
            except sqlite3.Error:
                logger.exception("Could not restore ticket after delete failure")
            await interaction.followup.send(
                "刪除工單頻道失敗，請確認 Bot 的管理頻道權限。",
                ephemeral=True,
            )
            return

        try:
            with closing(
                sqlite3.connect(database_path, timeout=5)
            ) as connection, connection:
                connection.execute(
                    "DELETE FROM tickets WHERE ticket_id = ?",
                    (ticket[0],),
                )
        except sqlite3.Error:
            logger.exception("Could not remove deleted ticket record")
            await interaction.followup.send(
                "工單頻道已刪除；下次開單時會清除殘留紀錄。",
                ephemeral=True,
            )
            return

        await log_ticket(
            guild.id,
            "工單刪除",
            f"刪除者：{_user_label(member)}\n"
            f"原工單用戶：{_user_label(guild.get_member(ticket[1])) if guild else '未知使用者'}（{ticket[1]}）\n"
            f"工單頻道：{channel.name}\n"
            f"工單 ID：{ticket[0]}\n"
            "狀態：已刪除",
        )
        await interaction.followup.send(
            embed=discord.Embed(
                title="🗑️ 工單已刪除",
                description="工單頻道已刪除。",
                color=discord.Color.red(),
            ),
            ephemeral=True,
        )

    class TicketOpenButton(discord.ui.Button):
        def __init__(self) -> None:
            super().__init__(
                label="建立工單",
                style=discord.ButtonStyle.primary,
                emoji="🎫",
                custom_id="ticket:open",
            )

        async def callback(self, interaction: discord.Interaction) -> None:
            await open_ticket(interaction)

    
    class TicketCloseButton(discord.ui.Button):
        def __init__(self) -> None:
            super().__init__(
                label="關閉工單",
                style=discord.ButtonStyle.secondary,
                custom_id="ticket:close",
            )

        async def callback(self, interaction: discord.Interaction) -> None:
            await close_ticket(interaction)

    class TicketDeleteButton(discord.ui.Button):
        def __init__(self) -> None:
            super().__init__(
                label="刪除工單",
                style=discord.ButtonStyle.danger,
                custom_id="ticket:delete",
            )

        async def callback(self, interaction: discord.Interaction) -> None:
            await delete_ticket(interaction)

    class TicketCloseView(discord.ui.View):
        def __init__(self) -> None:
            super().__init__(timeout=None)
            self.add_item(TicketCloseButton())
            self.add_item(TicketDeleteButton())
    class TicketPanelView(discord.ui.View):
        def __init__(self) -> None:
            super().__init__(timeout=None)
            self.add_item(TicketOpenButton())

    class TicketCloseConfirmView(discord.ui.View):
        """工單關閉確認視圖 - 需要二次確認。"""
        def __init__(self, ticket_id: int, guild_id: int, channel_id: int) -> None:
            super().__init__(timeout=120)  # 2 分鐘過期
            self.ticket_id = ticket_id
            self.guild_id = guild_id
            self.channel_id = channel_id

        @discord.ui.button(
            label="✅ 確認關閉",
            style=discord.ButtonStyle.success,
            custom_id="ticket:close:confirm",
        )
        async def confirm_button(
            self, interaction: discord.Interaction, button: discord.ui.Button
        ) -> None:
            await interaction.response.defer()
            button.disabled = True
            for item in self.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True
            await interaction.message.edit(view=self)
            await confirm_close_ticket(
                interaction,
                ticket_id=self.ticket_id,
                guild_id=self.guild_id,
                channel_id=self.channel_id,
            )

        @discord.ui.button(
            label="❌ 取消操作",
            style=discord.ButtonStyle.secondary,
            custom_id="ticket:close:cancel",
        )
        async def cancel_button(
            self, interaction: discord.Interaction, button: discord.ui.Button
        ) -> None:
            for item in self.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True
            await interaction.message.edit(
                content="已取消關閉工單，工單未變更。",
                view=self,
            )
            await interaction.response.defer()

    class TicketDeleteConfirmView(discord.ui.View):
        """工單刪除確認視圖 - 需要二次確認。"""
        def __init__(self, ticket_id: int, guild_id: int, channel_id: int) -> None:
            super().__init__(timeout=120)  # 2 分鐘過期
            self.ticket_id = ticket_id
            self.guild_id = guild_id
            self.channel_id = channel_id

        @discord.ui.button(
            label="✅ 確認刪除",
            style=discord.ButtonStyle.danger,
            custom_id="ticket:delete:confirm",
        )
        async def confirm_button(
            self, interaction: discord.Interaction, button: discord.ui.Button
        ) -> None:
            await interaction.response.defer()
            button.disabled = True
            for item in self.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True
            await interaction.message.edit(view=self)
            await confirm_delete_ticket(
                interaction,
                ticket_id=self.ticket_id,
                guild_id=self.guild_id,
                channel_id=self.channel_id,
            )

        @discord.ui.button(
            label="❌ 取消操作",
            style=discord.ButtonStyle.secondary,
            custom_id="ticket:delete:cancel",
        )
        async def cancel_button(
            self, interaction: discord.Interaction, button: discord.ui.Button
        ) -> None:
            for item in self.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True
            await interaction.message.edit(
                content="已取消刪除工單，工單未變更。",
                view=self,
            )
            await interaction.response.defer()

    ticket_group = app_commands.Group(
        name="ticket",
        description="設定並建立私密客服工單",
        default_permissions=discord.Permissions(manage_guild=True),
    )

    @ticket_group.command(name="setup", description="設定支援身分組與工單分類")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.guild_only()
    @app_commands.describe(
        staff_role="可以查看及處理工單的支援身分組",
        category="工單頻道的分類；留空則不分類",
    )
    async def ticket_setup(
        interaction: discord.Interaction,
        staff_role: discord.Role,
        category: discord.CategoryChannel | None = None,
    ) -> None:
        guild = interaction.guild
        if guild is None or staff_role.guild.id != guild.id:
            await interaction.response.send_message(
                "請選擇目前伺服器的支援身分組。",
                ephemeral=True,
            )
            return
        if staff_role.is_default() or staff_role.managed:
            await interaction.response.send_message(
                "請選擇一般支援身分組，不能使用 @everyone 或整合身分組。",
                ephemeral=True,
            )
            return
        if category is not None and category.guild.id != guild.id:
            await interaction.response.send_message(
                "工單分類必須屬於目前伺服器。",
                ephemeral=True,
            )
            return
        bot_member = guild.me
        if bot_member is None or not bot_member.guild_permissions.manage_channels:
            await interaction.response.send_message(
                "Bot 需要「管理頻道」權限才能建立及刪除工單。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            with closing(
                sqlite3.connect(database_path, timeout=5)
            ) as connection, connection:
                connection.execute(
                    """
                    INSERT INTO ticket_settings (guild_id, staff_role_id, category_id)
                    VALUES (?, ?, ?)
                    ON CONFLICT (guild_id) DO UPDATE SET
                        staff_role_id = excluded.staff_role_id,
                        category_id = excluded.category_id
                    """,
                    (
                        guild.id,
                        staff_role.id,
                        category.id if category is not None else None,
                    ),
                )
        except sqlite3.Error:
            logger.exception("Could not save ticket settings")
            await interaction.followup.send(
                "儲存工單設定失敗，請稍後再試。",
                ephemeral=True,
            )
            return
        category_text = category.mention if category is not None else "不分類"
        await interaction.followup.send(
            f"工單已設定：支援身分組 {staff_role.mention}，分類 {category_text}。",
            ephemeral=True,
        )

    @ticket_group.command(name="panel", description="在目前頻道發布開單面板")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def ticket_panel(interaction: discord.Interaction) -> None:
        guild = interaction.guild
        channel = interaction.channel
        if guild is None or not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "請在伺服器的文字頻道中發布工單面板。",
                ephemeral=True,
            )
            return
        bot_member = guild.me
        if (
            bot_member is None
            or not channel.permissions_for(bot_member).view_channel
            or not channel.permissions_for(bot_member).send_messages
        ):
            await interaction.response.send_message(
                "Bot 需要目前頻道的「查看頻道」和「傳送訊息」權限。",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        try:
            with closing(
                sqlite3.connect(database_path, timeout=5)
            ) as connection:
                configured = connection.execute(
                    "SELECT 1 FROM ticket_settings WHERE guild_id = ?",
                    (guild.id,),
                ).fetchone()
        except sqlite3.Error:
            logger.exception("Could not verify ticket setup")
            await interaction.followup.send(
                "讀取工單設定失敗，請稍後再試。",
                ephemeral=True,
            )
            return
        if configured is None:
            await interaction.followup.send(
                "請先使用 `/ticket setup` 設定支援身分組。",
                ephemeral=True,
            )
            return
        embed = discord.Embed(
            title="需要協助嗎？",
            description="按下按鈕建立只有你與支援人員可見的工單。",
            color=discord.Color.blurple(),
        )
        try:
            panel_message = await channel.send(
                embed=embed,
                view=TicketPanelView(),
            )
            with closing(
                sqlite3.connect(database_path, timeout=5)
            ) as connection, connection:
                connection.execute(
                    """
                    INSERT OR REPLACE INTO ticket_panels (
                        message_id, guild_id, channel_id
                    ) VALUES (?, ?, ?)
                    """,
                    (panel_message.id, guild.id, channel.id),
                )
        except discord.HTTPException as error:
            logger.error("Could not publish ticket panel (HTTP %s)", error.status)
            await interaction.followup.send(
                "發布工單面板失敗，請確認 Bot 有頻道發言權限。",
                ephemeral=True,
            )
            return
        except sqlite3.Error:
            logger.exception("Could not save ticket panel")
            try:
                await panel_message.edit(view=None)
            except discord.HTTPException:
                logger.exception("Could not disable unrecorded ticket panel")
            await interaction.followup.send(
                "面板已發布但設定儲存失敗，已嘗試停用按鈕。",
                ephemeral=True,
            )
            return
        await interaction.followup.send(
            f"工單面板已發布：{panel_message.jump_url}",
            ephemeral=True,
        )

    client.tree.add_command(ticket_group)
    client.add_view(TicketPanelView())
    client.add_view(TicketCloseView())

    async def refresh_invites(
        guild: discord.Guild,
        joining_member_id: int | None = None,
    ) -> tuple[int, str] | None:
        lock = invite_locks.setdefault(guild.id, asyncio.Lock())
        async with lock:
            try:
                invites = await guild.invites()
            except discord.Forbidden as error:
                logger.warning(
                    "Invite tracking needs Manage Server in guild=%s (HTTP %s)",
                    guild.id,
                    error.status,
                )
                return None
            except discord.HTTPException as error:
                logger.warning(
                    "Could not read invites guild=%s (HTTP %s)",
                    guild.id,
                    error.status,
                )
                return None

            snapshot = [
                (
                    invite.code,
                    invite.uses or 0,
                    invite.inviter.id if invite.inviter is not None else None,
                )
                for invite in invites
            ]
            try:
                with closing(
                    sqlite3.connect(database_path, timeout=5)
                ) as connection, connection:
                    attribution = apply_invite_snapshot(
                        connection,
                        guild.id,
                        snapshot,
                        joining_member_id,
                    )
            except sqlite3.Error:
                logger.exception("Could not save invite snapshot guild=%s", guild.id)
                return None
            return attribution

    async def sync_all_invites() -> None:
        semaphore = asyncio.Semaphore(5)

        async def sync_guild(guild: discord.Guild) -> None:
            async with semaphore:
                await refresh_invites(guild)

        await asyncio.gather(*(sync_guild(guild) for guild in client.guilds))

    async def track_member_join(member: discord.Member) -> None:
        await refresh_invites(member.guild, member.id)

    async def track_member_leave(member: discord.Member) -> None:
        try:
            with closing(
                sqlite3.connect(database_path, timeout=5)
            ) as connection, connection:
                invite = connection.execute(
                    """
                    SELECT inviter_id FROM invited_members
                    WHERE guild_id = ? AND member_id = ?
                    """,
                    (member.guild.id, member.id),
                ).fetchone()
                if invite is None:
                    return
                connection.execute(
                    """
                    INSERT INTO invite_stats (guild_id, inviter_id, left_count)
                    VALUES (?, ?, 1)
                    ON CONFLICT (guild_id, inviter_id)
                    DO UPDATE SET left_count = left_count + 1
                    """,
                    (member.guild.id, invite[0]),
                )
                connection.execute(
                    "DELETE FROM invited_members WHERE guild_id = ? AND member_id = ?",
                    (member.guild.id, member.id),
                )
        except sqlite3.Error:
            logger.exception(
                "Could not update invite leave count guild=%s member=%s",
                member.guild.id,
                member.id,
            )

    client.add_listener(sync_all_invites, "on_ready")
    client.add_listener(track_member_join, "on_member_join")
    client.add_listener(track_member_leave, "on_member_remove")

    invites_group = app_commands.Group(
        name="invites",
        description="查看邀請統計與管理邀請數",
    )

    def format_stats(stats: tuple[int, int, int, int]) -> str:
        regular, bonus, fake, left_count = stats
        total = regular + bonus
        remaining = max(0, total - fake - left_count)
        return (
            f"邀請總數：**{total}**（一般 {regular}、額外 {bonus}）\n"
            f"假帳號：**{fake}**　已離開：**{left_count}**\n"
            f"目前有效：**{remaining}**"
        )

    def read_stats(guild_id: int, user_id: int) -> tuple[int, int, int, int]:
        with closing(sqlite3.connect(database_path, timeout=5)) as connection:
            row = connection.execute(
                """
                SELECT regular, bonus, fake, left_count
                FROM invite_stats WHERE guild_id = ? AND inviter_id = ?
                """,
                (guild_id, user_id),
            ).fetchone()
        return row or (0, 0, 0, 0)

    async def set_invite_stat(
        interaction: discord.Interaction,
        member: discord.Member,
        amount: int,
        column: str,
        label: str,
    ) -> None:
        if interaction.guild is None or member.guild.id != interaction.guild.id:
            await interaction.response.send_message(
                "請選擇目前伺服器的成員。",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        try:
            with closing(
                sqlite3.connect(database_path, timeout=5)
            ) as connection, connection:
                connection.execute(
                    f"""
                    INSERT INTO invite_stats (guild_id, inviter_id, {column})
                    VALUES (?, ?, ?)
                    ON CONFLICT (guild_id, inviter_id)
                    DO UPDATE SET {column} = excluded.{column}
                    """,
                    (interaction.guild.id, member.id, amount),
                )
                stats = connection.execute(
                    """
                    SELECT regular, bonus, fake, left_count
                    FROM invite_stats WHERE guild_id = ? AND inviter_id = ?
                    """,
                    (interaction.guild.id, member.id),
                ).fetchone()
        except sqlite3.Error:
            logger.exception("Could not update invite stat")
            await interaction.followup.send(
                "更新邀請統計失敗，請稍後再試。",
                ephemeral=True,
            )
            return
        await interaction.followup.send(
            f"已將 {member.mention} 的{label}設定為 **{amount}**。\n"
            f"{format_stats(stats)}",
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @invites_group.command(name="check", description="查看成員邀請統計")
    @app_commands.guild_only()
    @app_commands.describe(member="要查詢的成員；留空查詢自己")
    async def invites_check(
        interaction: discord.Interaction,
        member: discord.Member | None = None,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "此指令只能在伺服器中使用。",
                ephemeral=True,
            )
            return
        target = member or interaction.user
        await interaction.response.defer(ephemeral=True)
        try:
            stats = read_stats(interaction.guild.id, target.id)
        except sqlite3.Error:
            logger.exception("Could not read invite stats")
            await interaction.followup.send(
                "讀取邀請統計失敗，請稍後再試。",
                ephemeral=True,
            )
            return
        embed = discord.Embed(
            title=f"{target.display_name} 的邀請統計",
            description=format_stats(stats),
            color=discord.Color.blurple(),
        )
        await interaction.followup.send(
            embed=embed,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @invites_group.command(name="bonus", description="設定成員的額外邀請數")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.guild_only()
    @app_commands.describe(member="要調整的成員", amount="新的額外邀請數")
    async def invites_bonus(
        interaction: discord.Interaction,
        member: discord.Member,
        amount: app_commands.Range[int, 0, 1_000_000_000],
    ) -> None:
        await set_invite_stat(interaction, member, amount, "bonus", "額外邀請數")

    @invites_group.command(name="fake", description="設定成員的假帳號邀請數")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.guild_only()
    @app_commands.describe(member="要調整的成員", amount="新的假帳號數")
    async def invites_fake(
        interaction: discord.Interaction,
        member: discord.Member,
        amount: app_commands.Range[int, 0, 1_000_000_000],
    ) -> None:
        await set_invite_stat(interaction, member, amount, "fake", "假帳號數")

    @invites_group.command(name="left", description="設定成員的已離開邀請數")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.guild_only()
    @app_commands.describe(member="要調整的成員", amount="新的已離開人數")
    async def invites_left(
        interaction: discord.Interaction,
        member: discord.Member,
        amount: app_commands.Range[int, 0, 1_000_000_000],
    ) -> None:
        await set_invite_stat(interaction, member, amount, "left_count", "已離開人數")

    @invites_group.command(name="regular", description="設定成員的一般邀請總數")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.guild_only()
    @app_commands.describe(member="要調整的成員", amount="新的邀請總數")
    async def invites_regular(
        interaction: discord.Interaction,
        member: discord.Member,
        amount: app_commands.Range[int, 0, 1_000_000_000],
    ) -> None:
        await set_invite_stat(interaction, member, amount, "regular", "一般邀請數")

    @invites_group.command(name="leaderboard", description="查看邀請排行榜")
    @app_commands.guild_only()
    async def invites_leaderboard(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "此指令只能在伺服器中使用。",
                ephemeral=True,
            )
            return
        await interaction.response.defer()
        try:
            with closing(
                sqlite3.connect(database_path, timeout=5)
            ) as connection:
                rows = connection.execute(
                    """
                    SELECT inviter_id, regular, bonus, fake, left_count
                    FROM invite_stats
                    WHERE guild_id = ? AND regular + bonus > 0
                    ORDER BY regular + bonus DESC, inviter_id ASC
                    LIMIT 10
                    """,
                    (interaction.guild.id,),
                ).fetchall()
        except sqlite3.Error:
            logger.exception("Could not load invite leaderboard")
            await interaction.followup.send(
                "讀取邀請排行榜失敗，請稍後再試。"
            )
            return
        if not rows:
            await interaction.followup.send(
                "目前還沒有邀請紀錄。"
            )
            return
        lines = [
            f"**{rank}.** <@{user_id}> — {regular + bonus} 次"
            f"（有效 {max(0, regular + bonus - fake - left_count)}）"
            for rank, (user_id, regular, bonus, fake, left_count) in enumerate(
                rows,
                start=1,
            )
        ]
        embed = discord.Embed(
            title=f"{interaction.guild.name}｜邀請排行榜",
            description="\n".join(lines),
            color=discord.Color.gold(),
        )
        await interaction.followup.send(
            embed=embed,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    client.tree.add_command(invites_group)


def _remove_ticket_record(
    database_path: Path,
    ticket_id: int,
    logger: logging.Logger,
) -> None:
    try:
        with closing(
            sqlite3.connect(database_path, timeout=5)
        ) as connection, connection:
            connection.execute(
                "DELETE FROM tickets WHERE ticket_id = ?",
                (ticket_id,),
            )
    except sqlite3.Error:
        logger.exception("Could not remove ticket record id=%s", ticket_id)


async def _delete_ticket_channel(
    channel: discord.TextChannel,
    logger: logging.Logger,
) -> None:
    try:
        await channel.delete(reason="Ticket cleanup after setup failure")
    except discord.HTTPException as error:
        logger.error(
            "Could not delete ticket channel %s (HTTP %s)",
            channel.id,
            error.status,
        )
