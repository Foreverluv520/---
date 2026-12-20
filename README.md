# Discord 機器人

`main.py` 只啟動一個 Discord Bot，整合管理、反核爆、RPG、歡迎通知、抽獎、自助身分組、工單與邀請統計。所有設定及資料集中在 `data/bot/`，執行日誌集中在 `logs/bot.log`。舊資料會在啟動時遷移至單一資料夾，既有 SQLite 資料會保留。

## 建立與邀請

在 Discord Developer Portal 建立一個 Application，開啟 **Bot → Privileged Gateway Intents → Server Members Intent**，再於 **OAuth2 → URL Generator** 勾選 `bot` 和 `applications.commands` scopes。

邀請機器人至伺服器，授予所需權限：

- View Channels、Send Messages、Read Message History、Embed Links
- Manage Server、View Audit Log
- Manage Channels、Manage Roles、Manage Webhooks
- Manage Messages、Kick Members、Ban Members、Moderate Members
- Manage Emojis and Stickers

反核爆功能需要 **View Audit Log** 才能辨認操作者。警報使用伺服器的 `/log` Webhook 設定；偵測器只會通知，不會自動處罰或變更伺服器。工單、邀請統計、自助身分組、歡迎通知與抽獎也需要上述權限。

斜線指令會全域同步；首次同步可能需要等待最多一小時。

## 設定 Token 與啟動

在專案資料夾的 `.env` 設定：

```env
DISCORD_TOKEN=REPLACE_WITH_DISCORD_BOT_TOKEN
```

不要把 Token 貼到聊天或提交到 GitHub。若既有 `.env` 還有其他設定，請保留原內容，只更新 Token 的變數名稱。

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
py main.py
```

只使用 `main.py` 啟動，避免同時登入多個相同 Bot。

## 指令與功能

### 管理與日誌

- `/help`：以分類選單查看所有指令。
- `/ping`、`/info`：查看連線和機器人資訊。
- `/status`：設定機器人狀態，僅 Bot 擁有者可用。
- `/say`：以機器人身分傳送訊息，需要「管理訊息」權限。
- `/log set|test|remove`：設定、測試或移除此伺服器的日誌 Webhook，需要「管理伺服器」權限。每次斜線指令都會以背景工作記錄指令名稱及使用者／伺服器／頻道 metadata，不會記錄指令參數；私訊指令會寫入本機日誌。
- `/mod kick|ban|timeout|purge`：伺服器管理，需要相應權限；機器人身分組順位也須高於管理對象。
- `/admin`：反核爆管理面板。預設為 10 秒內 3 次高風險操作，包含頻道、身分組、成員角色、伺服器安全設定、Webhook、整合、機器人加入、表情符號／貼圖及封鎖／踢出操作。警報只通知，不會自動處罰。

### RPG

- `/rpg`：玩家互動面板，可使用角色、探索、地城、PvP、裝備與轉職功能。
- `/rpg-admin`：管理 RPG 伺服器規則及玩家數值，需要「管理伺服器」權限。
- 共 10 種職業，角色最高 100 級。升級需求每級增加 10：1 級需要 100、2 級需要 110，依此類推；100 級封頂。
- 每 10 級開放轉職；13 個裝備部位各有 10 階裝備；50 級開放附魔，最高 +10。
- PVE 探索每小時可進行一次；五關地城每 4 小時可挑戰一次。PvP 為玩家自行發起、對方接受後才開始的 1v1 挑戰。

### 社群、抽獎與工單

- `/welcome set|remove`：設定或停用成員加入／離開通知。
- `/giveaway create`：建立抽獎。參加按鈕旁可查看分頁參加名單；抽獎結束後，原訊息會列出得主並提供管理員重抽按鈕。每位得主在同一抽獎中只會中獎一次。
- `/rolebutton create|remove`：建立或移除自助身分組按鈕；需要「管理身分組」權限，含管理權限的角色不可開放自助領取。
- `/ticket setup` 設定支援人員；`/ticket panel` 發布開單面板。工單為私密文字頻道，每人同時只能開一張；關單後刪除頻道。
- `/invites check|leaderboard` 查看邀請統計；管理員可用 `/invites bonus|fake|left|regular` 調整統計。
- 首次啟動時以仍有效的邀請碼使用次數建立邀請歷史基準。Discord 無法將已刪除／過期邀請碼或 vanity invite 歸屬到特定成員；無法回溯的數字可用 `/invites regular` 手動設定。

## 重啟後保留資料

- `data/bot/antinuke.sqlite3`：反核爆設定。
- `data/bot/rpg.sqlite3`：全域角色、背包、裝備與伺服器 RPG 設定。
- `data/bot/features.sqlite3`：抽獎名單、得主紀錄和自助身分組面板。
- `data/bot/community.sqlite3`：工單設定及邀請統計。
- `data/bot/webhook_config.json`：伺服器日誌 Webhook。
- `data/bot/welcome_config.json`：歡迎通知頻道。
- `data/bot/presence_config.json`：機器人狀態。
- `logs/bot.log`：執行日誌，並會輪替保留舊檔；遷移的舊日誌會放在 `logs/archive/`。

資料存放於專案目錄；停止／重啟程序後會保留。刪除伺服器或重裝容器前請先備份。

## Pterodactyl 設定

只使用 `main.py` 啟動。若專案放在 `/home/container/花千月`，Startup Variables 可設定：

```text
APP PY FILE=花千月/main.py
REQUIREMENTS FILE=花千月/requirements.txt
```

不要把 `.env`、Webhook URL 或 Token 提交到 GitHub。
