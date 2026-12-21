# Discord 全功能整合機器人 / Discord All-in-One Bot

一套以 Python 開發、採用單一入口 (`main.py` / `bot.py`) 架構的 Discord 多功能整合機器人。
整合伺服器管理、反核爆監控、RPG 冒險系統、成員歡迎／離開通知、抽獎活動、自助身分組、工單系統、邀請統計及 Say Webhook 等功能。

A multi-functional Discord bot written in Python with a single entry point (`main.py` / `bot.py`).
Integrates server management, anti-nuke monitoring, RPG adventure system, welcome/leave notifications,
giveaways, self-assignable roles, ticket system, invite statistics, and Say webhook.

專案採模組化設計，各功能模組獨立維護，並由 `bot.py` 統一初始化、註冊指令與事件，資料皆以 SQLite 持久化儲存，重啟後不會遺失。

The project uses a modular design. Each feature module is maintained independently, and `bot.py` uniformly
initializes modules, registers commands and events. All data is persisted with SQLite and survives restarts.

---

## 01｜專案介紹 / Project Introduction

### 專案特色 / Features

- 單一入口：僅需執行 `main.py` 即可啟動所有功能。
- 模組化：每個功能以獨立模組實作，由 `bot.py` 統一整合。
- 資料集中：所有設定與資料統一存放於 `data/bot/`，日誌存放於 `logs/`。
- 持久化儲存：使用 SQLite 儲存重要資料，Bot 重啟後資料仍然存在。
- 安全監控：透過 Discord Audit Log 偵測伺服器高風險管理操作（反核爆）。
- 多語言：支援繁體中文 (`zh-TW`) 與英文 (`en-US`)，每伺服器及每使用者可獨立設定語言。
- 部署彈性：支援 Windows、Linux 及 Pterodactyl 環境。

- Single entry: run `main.py` to start all features.
- Modular: each feature is an independent module, unified by `bot.py`.
- Centralized data: settings and data under `data/bot/`, logs under `logs/`.
- Persistent storage: SQLite stores important data; data survives Bot restarts.
- Security monitoring: detects high-risk management operations via Discord Audit Log (Anti-Nuke).
- Multilingual: supports Traditional Chinese (`zh-TW`) and English (`en-US`), per-guild and per-user language.
- Deployment flexibility: supports Windows, Linux and Pterodactyl.

---

## 02｜完整功能列表 / Full Feature List

| 模組 / Module | 指令 / Commands | 說明 / Description |
|---|---|---|
| 管理 / Management | `/mod kick`、`/mod ban`、`/mod timeout`、`/mod purge` | 踢出、封鎖、暫時限制、清除訊息 |
| 日誌 / Log | `/log set`、`/log test`、`/log remove` | 設定／測試／移除日誌 Webhook |
| Say Webhook | `/say` | 以臨時 Webhook 身分發送訊息 |
| 狀態／資訊 | `/status`、`/info`、`/ping`、`/help`、`/language` | 設定 Bot 狀態、資訊、延遲、指令選單、語言 |
| 反核爆 / Anti-Nuke | `/admin` | 偵測高風險操作並發送警報（僅通知，不自動處罰） |
| RPG 冒險 | `/rpg`、`/rpg-admin` | 建立角色、探索、地城、PvP、裝備、轉職分支；伺服器規則設定 |
| 歡迎／離開 / Welcome | `/welcome set`、`/welcome remove`、`/welcome set_color`、`/welcome set_image` | 成員加入／離開通知設定 |
| 工單 / Ticket | `/ticket setup`、`/ticket panel` | 私密工單及支援人員管理 |
| 邀請 / Invites | `/invites check`、`/invites bonus`、`/invites fake`、`/invites left`、`/invites regular`、`/invites leaderboard` | 邀請統計及排行榜 |
| 抽獎 / Giveaway | `/giveaway create`、`/giveaway list`、`/giveaway reroll`、`/giveaway end` | 按鈕參加抽獎、列出、重新抽獎、提前結束 |
| 自助身分組 / Role Button | `/rolebutton create`、`/rolebutton remove` | 自行領取／移除身分組按鈕面板 |

---

## 03｜專案架構及資料夾說明 / Project Structure & Folders

```
<專案根目錄>/
├── main.py              # 進入點：呼叫 bot.main()
├── bot.py               # Bot 核心：建立 Client、初始化模組、註冊指令與事件
├── i18n.py              # 多語言翻譯管理 (zh-TW / en-US)
├── ui_helpers.py        # 統一 Embed 與 UI 輔助函式
├── antinuke.py          # 反核爆監控模組
├── community_features.py# 工單、邀請統計模組
├── rpg_features.py      # RPG 冒險系統模組
├── giveaway_system.py   # 抽獎系統模組
├── reaction_roles.py    # 自助身分組模組
├── welcome_leave.py     # 歡迎／離開通知模組
├── message_logs.py      # 訊息編輯與刪除日誌模組
├── command_logs.py      # 指令使用紀錄模組
├── say_webhook.py       # Say 指令 Webhook 實作
├── requirements.txt     # Python 相依套件
├── .env.example         # 環境變數範例（不含真實 Token）
├── .gitignore           # Git 忽略設定
├── README.md            # 本說明文件
├── locales/             # 翻譯檔 (en-US.json, zh-TW.json)
├── tests/               # 單元測試
├── data/bot/            # 執行時產生：SQLite 資料庫與設定檔
└── logs/                # 執行時產生：執行日誌
```

`main.py` 僅呼叫 `bot.main()`；`bot.py` 負責讀取 `.env`、建立 `commands.Bot`、初始化所有模組資料庫、註冊斜線指令、按鈕、選單與事件監聽器，並處理啟動與關閉。

`main.py` only calls `bot.main()`; `bot.py` reads `.env`, creates the `commands.Bot`, initializes all module databases,
registers slash commands, buttons, selects, views and event listeners, and handles startup/shutdown.

---

## 04｜安裝與啟動教學 / Installation & Startup

### 1. 安裝相依套件 / Install dependencies

需要 Python 3.10+。

Python 3.10+ is required.

```bash
pip install -r requirements.txt
```

`requirements.txt` 內容：

```text
discord.py>=2.4,<3
python-dotenv>=1.0,<2
```

### 2. 設定環境變數 / Configure environment variables

在專案根目錄建立 `.env`，參考 `.env.example`，填入 Discord Bot Token：

Create `.env` at the project root, referencing `.env.example`, and fill in the Discord Bot Token:

```env
DISCORD_TOKEN=你的_Discord_Bot_Token
```

> ⚠️ 重要：Token 屬於最高敏感憑證，請勿公開或提交至 GitHub。若外洩，請立即至 Discord Developer Portal 重設。
>
> ⚠️ Important: The Token is a high-sensitivity credential. Do not publish or commit it to GitHub. If leaked, reset it immediately in the Discord Developer Portal.

### 3. 啟動 Bot / Start the Bot

```bash
python main.py
```

Bot 會自動同步全域斜線指令（首次同步最長可能需約一小時才完全顯示），並初始化 `data/bot/` 與 `logs/` 資料夾。

The Bot automatically syncs global slash commands (first sync may take up to an hour to fully appear) and initializes
`data/bot/` and `logs/` folders.

---

## 05｜環境變數設定 / Environment Variables

| 變數 / Variable | 必選 / Required | 說明 / Description | 範例 / Example |
|---|---|---|---|
| `DISCORD_TOKEN` | 是 | Discord Bot 憑證 | `DISCORD_TOKEN=MTI...` |

只有 `DISCORD_TOKEN` 為必選。其餘行為透過程式碼預設值與 Discord 權限控制，不需額外環境變數。

Only `DISCORD_TOKEN` is required. Other behaviors are controlled by code defaults and Discord permissions; no additional environment variables are needed.

---

## 06｜Discord 權限及 Intent / Discord Permissions & Intent

### 需要啟用的 Intent / Required Intents

在 Discord Developer Portal → Bot → Privileged Gateway Intents 中啟用：

- **Server Members Intent** (`members`)：用於成員加入／離開通知。
- **Message Content Intent** (`message_content`)：用於訊息編輯與刪除日誌（讀取訊息內容）。

In Discord Developer Portal → Bot → Privileged Gateway Intents, enable:

- **Server Members Intent** (`members`): used for welcome/leave notifications.
- **Message Content Intent** (`message_content`): used for message edit/delete logs (read message content).

### 建議授予的 Bot 權限 / Suggested Bot Permissions

透過 OAuth2 → URL Generator，勾選 `bot` 與 `applications.commands` scopes，並授予以下權限：

| 權限 / Permission | 用途 / Purpose |
|---|---|
| View Channels | 查看頻道 |
| Send Messages | 傳送訊息 |
| Read Message History | 讀取訊息紀錄 |
| Embed Links | 發送嵌入式訊息 |
| Manage Server | 管理伺服器設定 |
| View Audit Log | 反核爆需讀取稽核日誌 |
| Manage Channels | 建立及管理工單頻道 |
| Manage Roles | 管理身分組（自助身分組） |
| Manage Webhooks | 設定日誌 Webhook 與 Say 訊息 |
| Manage Messages | 管理訊息及清除訊息 |
| Kick Members / Ban Members / Moderate Members | 管理成員（踢出／封鎖／限制） |
| Manage Emojis and Stickers | 管理表情符號與貼圖 |

重要說明：

- 反核爆監控必須具備 **View Audit Log**，才能取得操作者資訊。
- Bot 身分組順位必須高於需要管理的對象。
- 工單、自助身分組及管理功能須具備相應權限。

Important notes:

- Anti-Nuke monitoring requires **View Audit Log** to obtain operator information.
- The Bot's role position must be higher than the targets it manages.
- Tickets, self-assignable roles and management features require the corresponding permissions.

### 斜線指令同步 / Slash Command Sync

採用 Discord 全域 Application Commands 同步機制。首次啟動或更新指令後，可能需要等待一段時間才會完全顯示，最長約需一小時。

Uses Discord global Application Commands sync. After first start or command updates, it may take up to an hour for commands to fully appear.

---

## 07｜資料庫架構 / Database Schema

所有資料庫為 SQLite，儲存於 `data/bot/`。啟動時自動建立缺失的資料表與欄位（安全 Migration），不會清空既有資料。

All databases are SQLite, stored under `data/bot/`. Missing tables and columns are created automatically on startup (safe Migration); existing data is never cleared.

### 資料表一覽 / Table Overview

| 資料庫檔 / DB file | 資料表 / Tables | 用途 / Purpose |
|---|---|---|
| `features.sqlite3` | `giveaways`, `giveaway_entries`, `giveaway_winner_history`, `role_panels` | 抽獎、參與者、得主歷史、自助身分組面板（含開獎時間、通知設定、表情參加） |
| `rpg.sqlite3` | `rpg_players`, `rpg_player_gear`, `rpg_activities`, ... | RPG 角色、裝備、活動、對戰 |
| `antinuke.sqlite3` | `antinuke_settings` | 反核爆設定 |
| `community.sqlite3` | `ticket_settings`, `ticket_panels`, `tickets`, `invite_stats`, ... | 工單、邀請統計 |
| `welcome.sqlite3`? (見 welcome_leave) | `welcome_settings` | 歡迎／離開通知設定 |
| `message_logs.sqlite3` | `message_edits`, `message_deletions` | 訊息編輯與刪除紀錄 |
| `command_logs.sqlite3` | `command_logs` | 指令使用紀錄 |
| `say.sqlite3` | `say_webhook_usage` | Say Webhook 使用紀錄 |

### Migration 安全性 / Migration Safety

- 所有資料表使用 `CREATE TABLE IF NOT EXISTS`，避免重複建立。
- 缺欄位透過 `ALTER TABLE ADD COLUMN` 僅在不存在時補齊（`_add_column_if_missing`）。
- `giveaways` 資料表經過版本追蹤（`PRAGMA user_version`），完成遷移後設為 `1`，並將既有已完成抽獎的得主寫入 `giveaway_winner_history`。
- 適當新增索引（如 `idx_giveaways_due`, `idx_giveaways_unannounced`, `idx_giveaways_guild_status` 等）以提升讀取效能。
- 所有 Migration 僅新增結構，不會刪除或重建既有資料。

- All tables use `CREATE TABLE IF NOT EXISTS` to avoid duplicate creation.
- Missing columns are added only when absent via `ALTER TABLE ADD COLUMN` (`_add_column_if_missing`).
- The `giveaways` table is version-tracked (`PRAGMA user_version`); after migration it is set to `1`, and winners of existing completed giveaways are written to `giveaway_winner_history`.
- Appropriate indexes are added (e.g. `idx_giveaways_due`, `idx_giveaways_unannounced`, `idx_giveaways_guild_status`) to improve read performance.
- All Migrations only add structure; they never delete or rebuild existing data.

---

## 08｜所有指令及使用方式 / All Commands & Usage

### 管理 / Management

```
/mod kick @成員 原因        # 踢出成員
/mod ban @成員 原因          # 封鎖成員
/mod timeout @成員 分鐘 原因  # 暫時限制成員發言
/mod purge 數量              # 清除指定數量的訊息
```

需要 `Kick Members` / `Ban Members` / `Moderate Members` / `Manage Messages` 權限。

Requires `Kick Members` / `Ban Members` / `Moderate Members` / `Manage Messages` permissions.

### 日誌 Webhook / Log Webhook

```
/log set Webhook_URL        # 設定日誌 Webhook URL
/log test                   # 傳送測試日誌
/log remove                 # 移除日誌 Webhook
```

需要 `Manage Server` 與 `Manage Webhooks` 權限。

Requires `Manage Server` and `Manage Webhooks` permissions.

### Say Webhook

```
/say 訊息 [頻道] [顯示名稱] [頭像網址]
```

以臨時 Webhook 發送訊息，發送後立即刪除 Webhook。需要 `Manage Messages` 權限。

Sends a message via a temporary webhook, then deletes the webhook immediately. Requires `Manage Messages` permission.

### 狀態／資訊

```
/ping                       # 查看連線延遲
/info                       # 查看機器人資訊
/status 線上 遊戲名稱        # 設定 Bot 狀態（僅 Bot 擁有者）
/language zh-TW             # 設定伺服器預設語言
/help                       # 查看指令選單
```

### 反核爆 / Anti-Nuke

```
/admin                      # 開啟伺服器安全管理面板
```

偵測高風險操作（頻道／角色／成員變動、Webhook 更新等）並發送警報。僅通知，不會自動處罰。

Detects high-risk operations (channel/role/member changes, webhook updates, etc.) and sends alerts. Notification only, no automatic punishment.

### RPG 冒險 / RPG Adventure

```
/rpg                        # 開啟冒險者公會面板（建立角色、探索、地城、PvP、裝備、轉職）
/rpg-admin                  # 調整伺服器 RPG 規則（經驗倍率、金幣倍率、怪物等級、怪物出生冷卻）
```

轉職不會更換基本職業，而是在原職業上擴增分支；每 10 級開放一階，最多 10 階。PvP 戰前可查看對手資料，再選「對戰」或「取消」。

Changing class does not replace the base class; it extends branches on the original class. A new tier unlocks every 10 levels, up to 10 tiers. Before PvP, the opponent's info can be viewed, then choose "Battle" or "Cancel".

### 歡迎／離開 / Welcome & Leave

```
/welcome set                # 設定歡迎與離開通知頻道
/welcome remove             # 停用通知
/welcome set_color welcome 0x00BFFF   # 自訂 Embed 顏色
/welcome set_image leave https://...  # 自訂 Embed 圖片
```

### 工單 / Ticket

```
/ticket setup               # 設定工單類別與支援身分組
/ticket panel               # 發布工單面板
```

使用者可開立私密工單，關閉或刪除工單時會將日誌送至 Webhook。

Users can open private tickets; closing or deleting a ticket sends a log to the webhook.

### 邀請 / Invites

```
/invites check              # 查看自己的邀請統計
/invites bonus @成員 次數    # 增加獎勵邀請次數
/invites fake @成員 次數     # 標記無效邀請
/invites left @成員 次數     # 標記離開的邀請
/invites regular @成員 次數  # 設定普通邀請次數
/invites leaderboard        # 邀請排行榜
```

### 抽獎 / Giveaway

```
/giveaway create 獎品 分鐘數 中獎人數 [通知頻道] [提及身分組] [啟用表情參加]  # 建立按鈕參加的抽獎
/giveaway list                # 列出已完成並公布的抽獎
/giveaway reroll 抽獎 ID       # 重新抽獎（排除目前與歷史得主）
/giveaway end 抽獎 ID          # 提前結束抽獎並自動開獎
```

抽獎訊息包含四個按鈕：
- 🎉 參與人數 (N)：參加或取消參加，顯示目前人數
- ℹ️ 查看參與者：查看完整參加名單（分頁）
- 🔄 重抽：重新抽選中獎者（僅限管理員）
- 🟥 結束抽獎：提前結束抽獎活動（僅限管理員）

參加後按鈕會變成紅色「✓ 已參加」；再次點擊可取消參加。重抽會排除歷史得主，並將新得主送至 Webhook 日誌。支援指定開獎時間（台灣時區 UTC+8）、自動倒數、抽獎通知及表情符號參加。

After joining, the button turns red "✓ Joined". Click again to cancel participation. Reroll excludes historical winners and sends the new winner to the webhook log. Supports scheduled draw time (UTC+8), automatic countdown, giveaway notifications, and emoji reaction participation.

### 自助身分組 / Role Button

```
/rolebutton create @身分組 [頻道]   # 建立身分組按鈕面板
/rolebutton remove 訊息 ID           # 移除身分組按鈕面板
```

每個身分組顯示「✅ 取得身份組」與「❌ 移除身份組」按鈕，使用者可自行領取或移除。

Each role panel shows "✅ Get Role" and "❌ Remove Role" buttons; users can claim or remove roles themselves.

---

## 09｜各功能模組介紹 / Feature Modules

| 模組 / Module | 主要職責 / Main Responsibility |
|---|---|
| `bot.py` | Bot 核心：初始化模組、註冊指令與事件、啟動／關閉處理 |
| `main.py` | 進入點，呼叫 `bot.main()` |
| `i18n.py` | 多語言翻譯管理，支援伺服器與使用者語言偏好 |
| `ui_helpers.py` | 統一 Embed、顏色與 UI 輔助函式 |
| `antinuke.py` | 反核爆監控與安全面板 |
| `community_features.py` | 工單、邀請統計 |
| `rpg_features.py` | RPG 冒險、裝備、對戰、轉職分支 |
| `giveaway_system.py` | 抽獎、參與者、重抽、倒數與持久化 |
| `reaction_roles.py` | 自助身分組按鈕面板 |
| `welcome_leave.py` | 成員歡迎／離開通知 |
| `message_logs.py` | 訊息編輯與刪除日誌 |
| `command_logs.py` | 指令使用紀錄（敏感資訊遮蔽） |
| `say_webhook.py` | Say 指令，以臨時 Webhook 發送訊息 |

---

## 10｜中英文切換說明 / Language Switching (zh-TW / en-US)

機器人內建 `i18n` 多語言系統，預設語言為英文 (`en-US`)，支援繁體中文 (`zh-TW`)。

The bot has a built-in `i18n` multilingual system. Default language is English (`en-US`); Traditional Chinese (`zh-TW`) is supported.

### 語言優先順序 / Language Priority

1. 使用者個人偏好語言（若有設定）。
2. 伺服器預設語言。
3. 預設語言 `en-US`。

1. User's preferred language (if set).
2. Guild default language.
3. Default language `en-US`.

### 切換語言 / Switching Language

```
/language zh-TW    # 設定伺服器預設語言為繁體中文
/language en-US    # 設定伺服器預設語言為英文
```

需要 `Manage Server` 權限。翻譯檔位於 `locales/zh-TW.json` 與 `locales/en-US.json`。

Requires `Manage Server` permission. Translation files are at `locales/zh-TW.json` and `locales/en-US.json`.

---

## 11｜部署教學 / Deployment

### Windows

1. 安裝 Python 3.10+。
2. `pip install -r requirements.txt`。
3. 建立 `.env` 並填入 `DISCORD_TOKEN`。
4. `python main.py`。

### Linux

1. 安裝 Python 3.10+ 與 `pip`。
2. `pip install -r requirements.txt`。
3. 建立 `.env` 並填入 `DISCORD_TOKEN`。
4. `python main.py`（建議搭配 `systemd` 或 `tmux` 讓 Bot 常駐）。

### Pterodactyl

1. 建立伺服器並選擇 Python 複製庫（Egg）。
2. 上傳專案檔案，不包含 `.env`、`data/`、`logs/` 與 `__pycache__/`。
3. 在控制台的 Environment Variables 新增 `DISCORD_TOKEN`。
4. 啟動伺服器，啟動命令為 `python main.py`。
5. 確認容器對 `data/bot/` 與 `logs/` 具有寫入權限。

### 部署注意事項 / Deployment Notes

- 確認 `requirements.txt` 存在。
- 正確設定 `DISCORD_TOKEN`。
- 容器需對 `data/bot/` 與 `logs/` 具有資料夾及 SQLite 寫入權限。
- 確保只啟動一個 `main.py` 程序，避免重複登入。
- 更新程式後重新啟動 Bot，讓新版本生效。
- `.env`、Discord Token 及 Webhook URL 均屬敏感資訊，禁止提交至公開 GitHub Repository。

- Confirm `requirements.txt` exists.
- Set `DISCORD_TOKEN` correctly.
- The container must have folder and SQLite write permission for `data/bot/` and `logs/`.
- Ensure only one `main.py` process runs to avoid duplicate logins.
- Restart the Bot after code updates for the new version to take effect.
- `.env`, Discord Token and Webhook URLs are sensitive information; do not commit to public GitHub repositories.

---

## 12｜常見問題及錯誤排查 / FAQ & Troubleshooting

| 問題 / Issue | 可能原因 / Possible Cause | 解決方案 / Solution |
|---|---|---|
| 指令未顯示 | 斜線指令同步需時 | 等待最多一小時；確認已授予 `applications.commands` scope |
| 無法啟動 | `DISCORD_TOKEN` 未設定 | 檢查 `.env` 是否存在且 Token 正確 |
| 權限錯誤 | Bot 身分組順位過低或缺權限 | 將 Bot 身分組移至目標上方，並補授對應權限 |
| 反核爆不警報 | 缺少 `View Audit Log` | 在 Developer Portal 開啟 Server Members Intent，並授予 View Audit Log |
| 資料庫錯誤 | `data/bot/` 無寫入權限 | 檢查資料夾權限；重啟前備份 SQLite 檔案 |
| 重啟後資料不見 | SQLite 路徑錯誤或未持久化 | 確認資料儲於 `data/bot/`，且未刪除資料庫檔案 |
| 日誌未輸出 | 日誌 Webhook URL 無效 | 透過 `/log set` 重新設定有效 Webhook URL |

### 日誌 / Logs

執行日誌儲於 `logs/bot.log`。排查問題時請先檢查此檔案，並避免將 Token 或敏感資訊寫入日誌。

Execution logs are stored at `logs/bot.log`. Check this file first when troubleshooting; never write Token or sensitive information into logs.

---

## 13｜最新更新紀錄 / Changelog

### 最新 / Latest

- 整合所有新功能模組至 `bot.py`，避免重複註冊指令與事件監聽器。
- 補齊資料庫 Migration：新增 `giveaway_winner_history`、`user_version` 版本追蹤，以及 `started_at`、`notification_channel_id`、`notify_role_id`、`reaction_enabled` 等欄位。
- 定義 `_add_column_if_missing`，安全地為既有資料庫補齊缺欄位，不會清空資料。
- 初始化 `say.sqlite3`（`say_webhook_usage`），使資料庫結構與程式碼一致。
- 移除重複的 `on_message_delete` 與未使用的死碼，統一錯誤處理。
- 升級抽獎 Embed：新增活動說明與相關資訊區塊、完整開獎時間（年月日、星期、時間）、自動倒數時間。
- 升級抽獎按鈕：加入 Emoji 與即時參與人數（🎉 參與人數 (N)、ℹ️ 查看參與者、🔄 重抽、🟥 結束抽獎）。
- 抽獎支援參加／取消參加切換，即時更新人數與 Embed。
- 抽獎新增通知頻道、提及身分組、表情符號參加等參數。
- 訊息編輯／刪除日誌顯示實際內容，刪除者未知時顯示「無法確認刪除者」。
- 指令執行日誌記錄使用者、指令、參數、輸出、結果、錯誤原因、時間、頻道；敏感資訊自動遮蔽。
- RPG PvP 與地城冷卻時間獨立設定並持久化。
- 重寫 `README.md`，以繁體中文／英文雙語說明全部功能與部署。

- Integrated all feature modules into `bot.py`, avoiding duplicate command and event-listener registration.
- Completed database Migration: added `giveaway_winner_history`, `user_version` tracking, and columns such as `started_at`, `notification_channel_id`, `notify_role_id`, `reaction_enabled`.
- Defined `_add_column_if_missing` to safely add missing columns to existing databases without clearing data.
- Initialized `say.sqlite3` (`say_webhook_usage`) so the database schema matches the code.
- Removed duplicate `on_message_delete` and dead code; unified error handling.
- Upgraded giveaway Embed: added activity description and related info sections, full draw date/time (year/month/day/weekday/time), automatic countdown.
- Upgraded giveaway buttons: added emojis and real-time participant count (🎉 Participant Count (N), ℹ️ View Participants, 🔄 Reroll, 🟥 End Giveaway).
- Giveaway supports join/leave toggle with real-time count and Embed update.
- Giveaway added notification channel, mention role, and emoji reaction participation parameters.
- Message edit/delete logs show actual content; unknown deleter shows "無法確認刪除者".
- Command execution log records user, command, parameters, output, result, error reason, time, channel; sensitive info auto-redacted.
- RPG PvP and dungeon cooldowns independently configured and persisted.
- Rewrote `README.md` with full Traditional Chinese / English documentation.

---

## 授權 / License

本專案採用 MIT License 授權。請參閱 `LICENSE` 檔案（如有）。

This project is licensed under the MIT License. See the `LICENSE` file (if present).

> 提醒：請勿將 `.env`、`Discord Token` 或 Webhook URL 提交至版本控制。`.gitignore` 已設定忽略 `.env`、`data/`、`logs/` 與 `__pycache__/`。

> Reminder: Do not commit `.env`, Discord Token, or Webhook URLs to version control. `.gitignore` is set to ignore `.env`, `data/`, `logs/` and `__pycache__/`.
