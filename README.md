# Discord 機器人（3 個 Bot）

`main.py` 會在同一個程序中啟動最多 3 個獨立 Discord Bot。每個 Bot 使用自己的 Discord Application Token、Webhook 設定檔與日誌檔。未設定 Token 的 Bot 會記錄警告並略過；至少要設定一個 Token。

- **Bot 1：伺服器管理** — 踢出、封鎖、Timeout、清除訊息。
- **Bot 2：RPG 遊戲** — 建立角色、冒險、等級／金幣與排行榜。
- **Bot 3：歡迎通知** — 在指定頻道通知成員加入／離開。

## 1. 建立 Discord Applications

為每個 Bot 分別建立一個 Application，並在各自的 **Bot** 頁面建立 Bot、取得 Token。

每個 Application 都要：

1. 在 **Bot → Privileged Gateway Intents** 開啟 **Server Members Intent**。
2. 在 **OAuth2 → URL Generator** 勾選 `bot` 和 `applications.commands` scopes。
3. Bot 2、Bot 3 的 Bot Permissions 勾選 `View Channels` 和 `Send Messages`。
4. Bot 1 另外勾選 `Kick Members`、`Ban Members`、`Moderate Members`、`Manage Messages` 和 `Read Message History`。
5. Bot 3 另外勾選 `Manage Roles`、`Connect` 和 `Speak`。再用各 Application 的邀請連結把 Bot 加入伺服器。

每個 Bot 的斜線指令都會全域同步；首次同步可能需要等待最多一小時。

## 2. 設定 Tokens

在專案資料夾的 `.env` 設定：

```env
DISCORD_TOKEN_1=REPLACE_WITH_DISCORD_BOT_TOKEN
DISCORD_TOKEN_2=REPLACE_WITH_DISCORD_BOT_TOKEN
DISCORD_TOKEN_3=REPLACE_WITH_DISCORD_BOT_TOKEN
```

若現有 `.env` 使用 `DISCORD_TOKEN`，程式會把它當作第一個 Bot 的 Token；新增 `DISCORD_TOKEN_2` 和 `DISCORD_TOKEN_3` 即可。未設定的 Bot 會略過並在主控台及 `logs/botN.log` 記錄原因。不要把 Token 貼到聊天或提交到 GitHub。

本機安裝與啟動：

```powershell
cd "C:\Users\luvfo\OneDrive\Desktop\花千月"
py -m venv .venv
.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
py main.py
```

不要用 `.env.example` 覆蓋已有的 `.env`；把缺少的 Token 設定加到現有檔案即可。

## 3. 指令與 Webhook

所有 Bot 都有以下指令：

- `/help`：查看該 Bot 的指令。
- `/ping`
- `/say message:你好`
- `/info`
- `/webhooklog set`：以私密表單設定該 Bot 的 Webhook
- `/webhooklog test`：測試該 Bot 的 Webhook
- `/webhooklog remove`：移除該 Bot 的 Webhook

請對每個 Bot 分別執行 `/webhooklog set`，並為它們設定不同的 Webhook。指令只允許有「管理伺服器」權限的成員使用。日誌會記錄成員加入／離開、訊息編輯／刪除及 Bot 1 的管理操作，不會記錄訊息內容。

**Bot 1 管理指令**（各指令需要相應的伺服器權限）：

- `/mod kick`：踢出成員。
- `/mod ban`：封鎖成員。
- `/mod timeout`：暫時限制成員，最長 28 天。
- `/mod purge`：清除指定頻道最近 1–100 則訊息。

Bot 1 的伺服器身分組順位也必須高於要管理的成員；清訊息功能還需要該頻道的查看及管理訊息權限。

**Bot 2 RPG 指令**（每個伺服器各自保存角色）：

- `/rpg create name:<角色名稱>`
- `/rpg profile`
- `/rpg adventure`：每小時可冒險一次，獲得經驗值與金幣；升級所需經驗會隨等級增加。
- `/rpg leaderboard`

**Bot 3 歡迎通知指令**：

- `/welcome set channel:<文字頻道>`：設定加入／離開通知頻道。
- `/welcome remove`：停用通知。

設定時 Bot 3 需要在目標頻道具備「查看頻道」和「傳送訊息」權限。

**Bot 3 抽獎指令**：

- `/giveaway create prize:<獎品> duration_minutes:<分鐘> winners:<人數>`：發佈按鈕抽獎，時間到自動抽出中獎者。時間範圍為 1–10080 分鐘，中獎人數為 1–20 人；只有具備「管理伺服器」權限的成員可建立。

**Bot 3 按鈕身分組指令**：

- `/rolebutton create role:<身分組> label:<按鈕文字> channel:<頻道>`：發佈可領取／再次點擊移除的身分組按鈕。
- `/rolebutton remove message_id:<訊息ID>`：移除該按鈕設定。

為避免自助領取管理權限，含管理員、管理伺服器、管理身分組、踢人、封鎖等權限的身分組不能建立按鈕。Bot 3 的身分組順位須高於可領取的身分組。

**Bot 3 本機音樂指令**：

- `/music list`：列出已上傳音檔。
- `/music play file_name:<檔名>`：播放音檔。
- `/music queue`、`/music skip`、`/music stop`：查看佇列、跳過或停止播放。

音檔需放在專案的 `music` 資料夾，支援 AAC、FLAC、M4A、MP3、OGG、WAV，單檔最多 100 MB。只支援本機且有權使用的音檔，不會擷取 Spotify／YouTube 音訊。播放需要主機安裝 FFmpeg，Bot 3 還需要 Connect／Speak 權限；若主機尚未安裝 FFmpeg，`/music play` 會提示無法播放。

## 4. 重啟後保留資料

- `data/bot1/webhook_config.json`、`data/bot2/webhook_config.json`、`data/bot3/webhook_config.json`：各 Bot 的 Webhook 設定。
- `data/bot2/rpg.sqlite3`：RPG 角色、等級、經驗值、金幣與冒險冷卻時間。
- `data/bot3/welcome_config.json`：各伺服器的歡迎通知頻道。
- `data/bot3/features.sqlite3`：抽獎參加名單、按鈕身分組面板。
- `logs/bot1.log`、`logs/bot2.log`、`logs/bot3.log`：各 Bot 的執行日誌，並會輪替保留舊檔。
- `music/`：上傳的本機音檔；不建議提交到 Git。

這些資料寫在專案目錄的伺服器磁碟上，停止／重啟程序後會保留；刪除伺服器或重裝容器前請先備份。積分或其他使用者資料功能目前尚未加入。

## 5. Pterodactyl 設定

若專案放在 `/home/container/花千月`，在 Startup Variables 設定：

```text
APP PY FILE=花千月/main.py
REQUIREMENTS FILE=花千月/requirements.txt
```

只用 `main.py` 啟動全部 Bot。`bot1.py`、`bot2.py`、`bot3.py` 可單獨測試，但不要同時用它們和 `main.py` 啟動同一個 Bot。

不要把 `.env`、Webhook URL 或 Token 提交到 GitHub。若 Webhook URL 外洩，請在 Discord 刪除並重新建立該 Webhook。

Pterodactyl 會從 `requirements.txt` 安裝 Discord voice 套件；這不會安裝 FFmpeg 執行檔。若要啟用語音播放，請由主機管理員將 FFmpeg 加入容器映像檔後重啟伺服器。
