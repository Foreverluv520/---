Discord 全功能整合機器人

一套以 Python 開發的 Discord 多功能整合機器人，採用單一入口架構，由 "main.py" 統一啟動，整合伺服器管理、反核爆監控、RPG 冒險系統、成員歡迎通知、抽獎活動、自助身分組、工單系統及邀請統計等功能。

專案採模組化設計，將各項功能集中管理，並統一保存設定、資料庫及執行日誌，降低維護成本，方便後續擴充與部署。

專案設計原則

- 單一入口： 僅需執行 "main.py" 即可啟動所有功能。
- 資料集中： 所有設定與資料統一存放於 "data/bot/"。
- 持久化儲存： 使用 SQLite 保存重要資料，重啟後不會遺失。
- 安全監控： 透過 Discord Audit Log 偵測伺服器異常操作。
- 部署彈性： 支援 Windows、Linux 及 Pterodactyl 環境。
- 相容遷移： 啟動時自動整理舊版資料，保留既有 SQLite 資料。

---

01｜建立機器人與邀請至伺服器

1. 建立 Discord Application

前往 "Discord Developer Portal" (https://discord.com/developers/applications) 建立新的 Application，並完成以下設定：

Bot 設定

- 開啟 Bot 頁面。
- 啟用 Privileged Gateway Intents 中的 Server Members Intent。
- 複製 Bot Token，供後續環境變數設定使用。

OAuth2 設定

進入 OAuth2 → URL Generator，勾選以下 Scopes：

- "bot"
- "applications.commands"

產生邀請連結，將機器人加入目標伺服器。

2. 機器人所需權限

依照功能需求授予以下權限：

權限| 用途
View Channels| 查看伺服器頻道
Send Messages| 傳送訊息
Read Message History| 讀取訊息紀錄
Embed Links| 發送嵌入式訊息
Manage Server| 管理伺服器設定
View Audit Log| 偵測高風險管理操作
Manage Channels| 建立及管理工單頻道
Manage Roles| 管理及配置身分組
Manage Webhooks| 設定日誌 Webhook
Manage Messages| 管理訊息及清理訊息
Kick Members| 踢出成員
Ban Members| 封鎖成員
Moderate Members| 暫時限制成員
Manage Emojis and Stickers| 管理表情符號及貼圖

重要說明

- 反核爆監控必須具備 "View Audit Log"，才能取得操作者資訊。
- 機器人的身分組順位必須高於需要管理的對象。
- 工單、自助身分組及管理功能須具備相應權限。
- 歡迎通知及抽獎功能須能讀取與發送頻道訊息。

3. 斜線指令同步

機器人採用 Discord 全域 Application Commands 同步機制。

首次啟動或更新指令後，可能需要等待一段時間才會完全顯示，最長可能約需一小時。

---

02｜環境設定與啟動

1. 設定 Discord Token

在專案根目錄建立 ".env"，填入：

DISCORD_TOKEN=YOUR_DISCORD_BOT_TOKEN

注意事項：

- Token 屬於機器人的最高敏感憑證，請勿公開。
- 不要將 ".env" 上傳至 GitHub。
- 若原本已有其他環境變數，請保留既有設定，只更新 Token 對應的變數。
- 若 Token 不慎外洩，應立即至 Developer Portal 重設。

2. 安裝與啟動

Windows PowerShell：

py -m venv .venv
.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
py main.py

3. 啟動規範

- 統一使用 "main.py" 作為唯一啟動入口。
- 不要同時啟動多個相同 Bot 程序。
- 更新依賴套件後，重新安裝 "requirements.txt"。
- 正常停止及重新啟動不會清除已儲存的資料。

---

03｜功能系統與指令總覽

A. 伺服器管理與操作日誌

提供完整的伺服器管理工具，包含基本資訊、管理指令、操作日誌及反核爆監控。

指令| 功能說明
"/help"| 透過分類選單查看完整指令列表
"/ping"| 查看機器人連線延遲
"/info"| 查看機器人基本資訊
"/status"| 設定機器人狀態，僅 Bot 擁有者可使用
"/say"| 以機器人身分發送指定訊息，須具備管理訊息權限
"/log set"| 設定伺服器日誌 Webhook
"/log test"| 測試日誌 Webhook 是否正常
"/log remove"| 移除伺服器日誌設定
"/mod kick"| 踢出指定成員
"/mod ban"| 封鎖指定成員
"/mod timeout"| 暫時限制指定成員
"/mod purge"| 批次清除訊息
"/admin"| 開啟反核爆管理面板

操作日誌機制

- 每次斜線指令均會透過背景工作記錄。
- 記錄內容包含指令名稱、使用者、伺服器及頻道 Metadata。
- 不記錄指令參數，降低敏感資訊暴露風險。
- 私訊中的指令紀錄會保存於本機日誌。
- 伺服器日誌透過各伺服器獨立設定的 Webhook 傳送。

反核爆監控（Anti-Nuke）

透過 Discord Audit Log 監控伺服器高風險操作，協助管理員及時發現異常管理行為。

預設觸發條件：

"10 秒內發生 3 次高風險操作"

監控範圍包括：

- 頻道建立、刪除及修改。
- 身分組建立、刪除及修改。
- 成員身分組異動。
- 伺服器安全設定變更。
- Webhook 建立及異動。
- 整合服務異動。
- 機器人加入伺服器。
- 表情符號及貼圖異動。
- 成員封鎖及踢出操作。

安全設計： 反核爆系統採取通知優先原則。偵測到異常時只會發送警報，不會自動處罰操作者，也不會擅自修改伺服器設定，避免誤判造成額外影響。

---

B. RPG 冒險與角色成長系統

內建完整的文字 RPG 系統，玩家可透過斜線指令進行角色培養、探索、地城挑戰、裝備收集及 PvP 對戰。

指令| 功能說明
"/rpg"| 開啟玩家 RPG 互動面板
"/rpg-admin"| 管理 RPG 規則及玩家數值

角色系統

- 共提供 10 種職業。
- 角色最高等級為 100 級。
- 每 10 級開放一次轉職。
- 玩家可透過冒險及戰鬥累積經驗值。

升級經驗需求

每提升一級，所需經驗值增加 10 點。

等級| 升級所需經驗
1 級| 100
2 級| 110
3 級| 120
4 級| 130
依此類推| 每級 +10
100 級| 等級上限

裝備與附魔

- 共設有 13 個裝備部位。
- 每個部位提供 10 階裝備。
- 角色達到 50 級後開放附魔系統。
- 附魔最高可提升至 +10。

冒險與戰鬥

- PVE 探索：每小時可進行一次。
- 五關制地城：每 4 小時可挑戰一次。
- PvP 對戰：採玩家邀請、對方接受後才開始的 1v1 挑戰機制。

管理功能

管理員可透過 "/rpg-admin" 調整伺服器 RPG 規則及玩家數值，並管理整體遊戲環境。

---

C. 社群管理與成員互動

提供多種社群功能，減少管理員手動操作，提升伺服器互動性。

歡迎通知

指令：

- "/welcome set"：設定成員加入／離開通知頻道。
- "/welcome remove"：停用歡迎通知。

抽獎系統

指令：

- "/giveaway create"：建立新的抽獎活動。

功能特色：

- 透過按鈕參加抽獎。
- 支援分頁查看完整參加名單。
- 活動結束後自動公布得獎者。
- 原抽獎訊息會顯示得獎名單。
- 管理員可透過按鈕重新抽獎。
- 同一場抽獎中，每位得主最多中獎一次。

自助身分組

指令：

- "/rolebutton create"：建立自助身分組按鈕。
- "/rolebutton remove"：移除指定自助身分組面板。

功能特色：

- 成員可透過按鈕自行領取身分組。
- 需要管理身分組權限。
- 不允許開放具有管理權限的身分組供一般成員領取。

工單系統（Ticket）

指令：

- "/ticket setup"：設定工單支援人員。
- "/ticket panel"：發布工單開單面板。

功能特色：

- 自動建立私密文字頻道。
- 僅允許開單者及授權支援人員查看。
- 每位成員同時只能持有一張開啟中的工單。
- 關閉工單後刪除對應頻道。

邀請統計系統

指令：

- "/invites check"：查詢個人邀請統計。
- "/invites leaderboard"：查看邀請排行榜。
- "/invites bonus"：調整額外邀請數。
- "/invites fake"：調整無效邀請數。
- "/invites left"：調整已離開成員統計。
- "/invites regular"：手動調整一般邀請數。

邀請統計限制與初始化

- 首次啟動時，以仍有效的邀請碼使用次數建立歷史基準。
- Discord 無法將已刪除或過期的邀請碼，以及 Vanity Invite，追溯歸屬至特定成員。
- 對於無法回溯的歷史數據，可透過 "/invites regular" 手動補正。

---

04｜資料儲存與持久化架構

所有機器人設定、資料庫及執行日誌集中管理，統一存放於專案目錄。

資料夾結構

專案根目錄/
│
├── main.py
├── requirements.txt
├── .env
│
├── data/
│   └── bot/
│       ├── antinuke.sqlite3
│       ├── rpg.sqlite3
│       ├── features.sqlite3
│       ├── community.sqlite3
│       ├── webhook_config.json
│       ├── welcome_config.json
│       └── presence_config.json
│
└── logs/
    ├── bot.log
    └── archive/

資料庫用途

檔案| 儲存內容
"antinuke.sqlite3"| 反核爆設定與監控資料
"rpg.sqlite3"| 角色、背包、裝備、伺服器 RPG 設定
"features.sqlite3"| 抽獎名單、得主紀錄、自助身分組面板
"community.sqlite3"| 工單設定、邀請統計
"webhook_config.json"| 各伺服器日誌 Webhook 設定
"welcome_config.json"| 歡迎及離開通知頻道設定
"presence_config.json"| 機器人狀態設定
"bot.log"| 機器人執行及錯誤日誌

資料保留與遷移

- 所有重要資料均保存於專案目錄。
- 停止或重新啟動 Bot 不會清除既有資料。
- 舊版資料會在啟動時自動遷移至統一資料夾。
- 既有 SQLite 資料會予以保留。
- 執行日誌採輪替保存機制，避免單一日誌檔案無限制增長。
- 遷移的舊版日誌會保存在 "logs/archive/"。

注意： 刪除伺服器檔案、重裝容器或更換部署環境前，請先備份整個 "data/bot/" 及需要保留的日誌。

---

05｜Pterodactyl 部署設定

本專案支援 Pterodactyl Panel 部署，適合長時間運行的 Discord Bot 主機。

假設專案放置於：

/home/container/花千月/

請於 Startup Variables 設定：

APP PY FILE=花千月/main.py
REQUIREMENTS FILE=花千月/requirements.txt

部署注意事項

1. 確認專案路徑與啟動檔名稱正確。
2. 確認 "requirements.txt" 存在。
3. 在執行環境中正確設定 "DISCORD_TOKEN"。
4. 確認容器具備資料夾及 SQLite 寫入權限。
5. 確保只啟動一個 "main.py" 程序。
6. 更新程式後重新啟動，讓新版本生效。

重要： ".env"、Discord Token 及 Webhook URL 均屬於敏感資訊，禁止提交至公開 GitHub Repository。

---

06｜安全性與維護建議

為確保機器人長期穩定運行，建議遵循以下原則：

- 定期備份 "data/bot/"。
- 妥善保管 Discord Bot Token。
- 避免將 Webhook URL 暴露於公開程式碼。
- 定期檢查 "logs/bot.log"，排查異常及錯誤。
- 更新套件時確認相容性。
- 部署前確認 Discord 權限及身分組順位。
- 修改資料庫結構前，先備份既有 SQLite 檔案。
- 不要同時執行多個相同 Bot 實例。

---

07｜專案特色總結

系統| 核心功能
管理系統| 管理指令、操作日誌、資訊查詢
Anti-Nuke| 高風險操作偵測及即時警報
RPG| 職業、升級、轉職分支、裝備、附魔、PvP 對戰
PVE| 探索、地城及冒險挑戰（戰鬥回合、暴擊、缺卡敘事）
PvP| 玩家自主 1v1 對戰（戰前查看對手、對戰／取消）
Welcome| 成員加入及離開通知
Giveaway| 按鈕抽獎、名單及重新抽獎（重抽排除歷史得主、參加後紅色已參加按鈕）
Role Button| 自助身分組管理
Ticket| 私密工單及支援人員管理（開單／關閉／刪除皆送日誌 Webhook）
Invites| 邀請統計及排行榜
Storage| SQLite 資料持久化
Deployment| Windows、Linux、Pterodactyl

一個 Bot，整合完整伺服器管理與社群生態。

以單一入口、集中式資料管理及模組化功能為核心，讓伺服器管理、成員互動與 RPG 娛樂系統在同一個 Discord Bot 中完整運作。

---

## 08｜新功能說明

### 抽獎（Giveaway）
- **參加後變紅色按鈕**：點擊「參加抽獎」成功後，按鈕會變成紅色的「✓ 已參加」狀態，提示已報名。
- **重抽排除歷史得主**：重新抽獎時會同時排除「目前得主」與「歷史得主」，避免重複中獎；若沒有尚未中獎的參加者，會提示無可供重抽的人。
- **重抽日誌**：重抽會將新得主記錄並送至伺服器設定的 Webhook 日誌。

### 工單（Ticket）
- **開單／關閉／刪除皆送日誌**：誰建立工單、誰關閉並刪除工單，都會送一則日誌到 Webhook，包含操作者、工單用戶與頻道資訊。

### RPG 冒險系統
- **轉職改為分支擴增**：轉職不再更換基本職業，而是在原先選的職業上擴增更多分支（例如戰士可進階為狂戰士、盾衛…），每 10 級開放一階，最多 10 階，基本職業保持不變。
- **伺服器 RPG 設定新增怪物出生冷卻**：管理員可在 `/rpg-admin` 調整經驗倍率、金幣倍率、怪物等級調整，以及「怪物出生冷卻（分鐘）」，0 分鐘代表關閉冷卻。
- **PvP 戰前查看對手**：發起 PvP 時會先顯示對手的名字、職業、分支、等級與金幣，對手可在 3 分鐘內點「對戰」接受，或點「取消」拒絕。
- **戰鬥動畫/敘事加強**：PvE 與 PvP 戰鬥都會以回合制敘事呈現，包含暴擊、缺卡（攻擊落空）、剩餘血量等描述。
- **初始 /rpg 面板公開**：`/rpg` 開啟的冒險者公會面板預設為公開訊息（非僅自己可見），方便隊友參考；操作按鈕仍僅限角色持有者使用。