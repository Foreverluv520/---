# Discord 機器人（3 個 Bot）

`main.py` 會在同一個程序中啟動最多 3 個獨立 Discord Bot。各 Bot 使用自己的 Token、Webhook 設定和日誌；未設定 Token 的 Bot 會略過，至少需設定一個 Token。

- **Bot 1：伺服器管理** — 管理指令、反核爆偵測與警報。
- **Bot 2：RPG 遊戲** — 角色、職業、裝備、PVE、地城與 PvP。
- **Bot 3：社群功能** — 歡迎通知、抽獎和按鈕身分組。

## 1. 建立 Discord Applications

為每個 Bot 建立一個 Application，並在各自的 **Bot** 頁面建立 Bot、取得 Token。

每個 Application 都要：

1. 在 **Bot → Privileged Gateway Intents** 開啟 **Server Members Intent**。
2. 在 **OAuth2 → URL Generator** 勾選 `bot` 和 `applications.commands` scopes。
3. Bot 2、Bot 3 勾選 `View Channels` 和 `Send Messages`。
4. Bot 1 另外勾選 `Kick Members`、`Ban Members`、`Moderate Members`、`Manage Messages`、`Read Message History` 和 **View Audit Log**。
5. Bot 3 另外勾選 `Manage Roles`。再用各 Application 的邀請連結把 Bot 加入伺服器。

Bot 1 的反核爆功能需要 **View Audit Log** 才能辨認操作人；警報透過伺服器的 `/webhooklog` 設定送出。反核爆預設只通知，不會自動處罰或變更伺服器。

每個 Bot 的斜線指令都會全域同步；首次同步可能需要等待最多一小時。

## 2. 設定 Tokens

在專案資料夾的 `.env` 設定：

```env
DISCORD_TOKEN_1=REPLACE_WITH_DISCORD_BOT_TOKEN
DISCORD_TOKEN_2=REPLACE_WITH_DISCORD_BOT_TOKEN
DISCORD_TOKEN_3=REPLACE_WITH_DISCORD_BOT_TOKEN
```

若現有 `.env` 使用 `DISCORD_TOKEN`，程式會把它當作 Bot 1 的 Token。不要把 Token 貼到聊天或提交到 GitHub。

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
py main.py
```

不要用 `.env.example` 覆蓋已有的 `.env`；把缺少的 Token 設定加到現有檔案即可。

## 3. 指令與功能

所有 Bot 都有帶分類選單的 `/help`、`/ping`、`/say`、`/info` 和 `/webhooklog`。`/say` 需要「管理訊息」權限；Webhook 設定、測試和移除需要「管理伺服器」權限。每個 Bot 請分別設定自己的日誌 Webhook。

### Bot 1：管理與反核爆

- `/mod kick`、`/mod ban`、`/mod timeout`、`/mod purge`：各自需要相應的伺服器權限；Bot 身分組順位也必須高於管理對象。
- `/admin`：管理員面板，可調整反核爆警報門檻或暫停偵測。只有具備「管理伺服器」權限的成員可使用。
- 預設門檻為 10 秒內 3 次高風險操作，包含建立／刪除頻道或身分組、修改頻道／身分組權限、批量調整成員身分組、封鎖／踢出成員。觸發時只記錄並透過 Webhook 通知，不會自動處罰。

### Bot 2：RPG

- `/rpg`：玩家互動面板，以選單使用角色、探索、地城、PvP、裝備、附魔、轉職和排行榜；每個 Discord 帳號只有一個跨伺服器共用角色。
- `/admin`：只有具備「管理伺服器」權限的成員可使用；可調整該伺服器的經驗／金幣倍率、怪物等級，以及成員的 RPG 等級、經驗和金幣。
- 有 10 種職業，角色最高 100 級。升級需求每級增加 10：1 級需要 100、2 級需要 110，依此類推；100 級封頂。
- 每 10 級開放一次轉職（10、20…100），可從 10 種職業中選擇轉職方向。13 個裝備部位各有 10 階裝備，可透過探索與地城取得；50 級開放附魔，最高 +10。
- PVE 探索每小時可進行一次；五關地城每 4 小時可挑戰一次。PvP 為玩家自行發起、對方接受後才開始的 1v1 挑戰。
- 從舊版升級時，若同一玩家在多個伺服器有角色，會將轉換後等級最高的角色作為共用角色；舊資料表會保留。

### Bot 3：歡迎、抽獎與身分組

- `/welcome set`、`/welcome remove`：設定或停用成員加入／離開通知；需要「管理伺服器」權限。
- `/giveaway create`：建立按鈕抽獎，時間到自動抽出得主；只有管理員可建立。抽獎 ID 顯示在抽獎訊息頁尾。
- `/giveaway reroll giveaway_id:<抽獎 ID>`：重新抽出尚未中獎的參加者；只有管理員可使用。重抽會記錄歷屆得主，避免重複中獎。
- `/rolebutton create`、`/rolebutton remove`：建立或移除自助身分組按鈕；需要「管理身分組」權限。含管理權限的角色不可設為自助領取。

## 4. 重啟後保留資料

- `data/bot1/webhook_config.json`、`data/bot2/webhook_config.json`、`data/bot3/webhook_config.json`：各 Bot 的 Webhook 設定。
- `data/bot1/antinuke.sqlite3`：反核爆設定。
- `data/bot2/rpg.sqlite3`：全域角色、背包、裝備與各伺服器 RPG 設定。
- `data/bot3/welcome_config.json`：各伺服器的歡迎通知頻道。
- `data/bot3/features.sqlite3`：抽獎參加名單、歷屆得主和按鈕身分組面板。
- `logs/bot1.log`、`logs/bot2.log`、`logs/bot3.log`：各 Bot 的執行日誌，並會輪替保留舊檔。

資料存放於專案目錄；停止／重啟程序後會保留。刪除伺服器或重裝容器前請先備份。

## 5. Pterodactyl 設定

若專案放在 `/home/container/花千月`，在 Startup Variables 設定：

```text
APP PY FILE=花千月/main.py
REQUIREMENTS FILE=花千月/requirements.txt
```

只用 `main.py` 啟動全部 Bot。`bot1.py`、`bot2.py`、`bot3.py` 可單獨測試，但不要同時用它們和 `main.py` 啟動同一個 Bot。不要把 `.env`、Webhook URL 或 Token 提交到 GitHub。
