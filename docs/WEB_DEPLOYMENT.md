# 排班系統 Web 部署

> 網頁版啟動後，請先到 `/#admin` 設定收款帳號並測試掃碼。若尚未設定入帳推播，管理員可在後台核對實際入帳後手動解鎖。

## 桌面版與公開網頁版

| 模式 | 使用方式 |
| --- | --- |
| Electron 桌面免費版 | 安裝後在本機使用，SQLite 資料保存在使用者電腦。 |
| 公開網頁 NT$29 解鎖版 | 在瀏覽器使用，預設預覽 7 天。FastAPI 提供前端及 API，資料保存在自架主機。 |

## A. Windows + Cloudflare Tunnel 臨時公開

1. 安裝 Python 3.12、Node.js 22 和 `cloudflared`。從專案根目錄執行以下 PowerShell 指令。

   ```powershell
   py -3.12 -m venv engine/.venv
   .\engine\.venv\Scripts\python.exe -m pip install -e ./engine
   Copy-Item .env.example .env
   ```

2. 在 `.env` 設定兩組不同的隨機密鑰（`SCHEDULER_ADMIN_SECRET`、`SCHEDULER_WEBHOOK_SECRET`）。Windows 腳本使用 `engine/web_scheduler.db` 和 `desktop/dist`。
3. 執行 `.\deploy\run-web-local.ps1`。需要重建前端時加上 `-RebuildFrontend`。先確認 `http://127.0.0.1:8000` 可用，再到 `http://127.0.0.1:8000/#admin` 測試管理登入。
4. 保持本機服務運作，在另一個視窗執行免費的 Quick Tunnel。

   ```powershell
   cloudflared tunnel --url http://127.0.0.1:8000
   ```

5. 用手機測試畫面顯示的 HTTPS 網址。關閉程序或電腦休眠會中斷服務，重開通道會取得新網址。 [Cloudflare Quick Tunnels](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)

## B. Docker / VPS 持續運作

1. 在 VPS 安裝 Docker Engine 和 Compose，將專案放到 VPS。在根目錄執行 `cp .env.example .env` 和 `chmod 600 .env`，編輯 `.env`，填入兩組密鑰。
2. 建置並啟動服務。

   ```sh
   docker compose up -d --build
   docker compose ps
   docker compose logs --tail=100 scheduler
   curl -f http://127.0.0.1:8000/
   ```

3. 將網域指向 VPS，透過有 TLS 憑證的反向代理轉送至 `127.0.0.1:8000`。在 VPS 或雲端防火牆阻擋對外的 8000 連接埠，並從外部驗證只能透過預期的 HTTPS 入口存取。
4. 命名卷 `scheduler_data` 保存 SQLite 資料。更新前請停機備份該卷或使用 SQLite 線上備份，並測試還原。`docker compose down -v` 會刪除該卷。

## 4. LINE Bank（824）TWQR 自動產碼設定

自架系統依每筆訂單產生 TWQR 個人轉帳碼，免另外申請金流串接，本站產碼 **0 手續費**。QR 本身永不過期，請只用於當前待付款訂單。銀行可能收取跨行轉帳費，請以付款 App 確認頁為準，詳見[銀行掃碼轉帳費用說明](https://www.bok.com.tw/tw-pay)。

1. 開啟網站的 `/#admin`，用 `SCHEDULER_ADMIN_SECRET` 登入「收款設定」。確認銀行代碼為 `824`、銀行名稱為「LINE Bank（連線銀行）」，填入 8–16 碼收款帳號，保留開頭的 0。公開設定不含帳號，付款人建立訂單後可看到完整帳號。
2. 預設勾選「QR 自動帶入金額」，NT$29 會寫成 `D1=2900`。若取消勾選，付款人須自行輸入金額。每筆訂單的 QR 也會寫入銀行代碼、帳號及 4 碼附言。
3. 點「產生測試 TWQR 預覽」，用另一支手機的 LINE Bank 或支援 TWQR 個人轉帳的網銀掃描。核對收款人、帳號、金額及測試附言 `1234` 後取消交易。按「儲存收款設定」會再產生預覽。正式付款前務必確認 App 有帶入本筆訂單的附言，缺漏時請手填。
4. 如需並存街口等永久個人收款碼，展開「第二收款碼」，填入名稱、上傳 PNG、JPEG 或 WebP，確認預覽後儲存。結帳預設顯示 TWQR，付款人可切換至第二碼。只用第二碼時留空銀行帳號。**請勿上傳 iPASS MONEY 等有倒數時限的個人動態收款碼**，例如畫面標示 5 分鐘後過期的碼，截圖失效後網站無法自動更新。
5. 用測試專案開啟結帳，確認手機能複製銀行代碼、純數字帳號、金額與 4 碼附言。付款人點「我已完成轉帳」後，系統每 3 秒查詢訂單，待 Webhook 或管理員確認入帳才會解鎖。

## 5. LINE Bank 推播與 MacroDroid 自動對帳 Webhook

1. 在 Android 收款手機啟用 LINE Bank 入帳推播，授予 MacroDroid 通知存取權。建立「收到通知」觸發器，只接受 LINE Bank App 的成功入帳通知。排除轉出、交易失敗、驗證碼及一般訊息。
2. 先在後台「收款設定」的「自動對帳解析測試器」貼上實際通知，確認能解析出正確金額和附言。下例應得到 `29` 和 `1234`。測試器不會改動訂單。若實際推播沒有可辨識的 4 碼附言，請保留人工核對。
3. 在 MacroDroid 新增 HTTP Request 動作，使用 `POST https://你的網域/api/payments/webhook/auto-match`。加入 `Content-Type: application/json` 和 `X-Webhook-Secret`，後者填入伺服器的 `SCHEDULER_WEBHOOK_SECRET`，切勿使用管理密鑰。
4. 在 JSON 本文把 `raw_text` 的示例換成通知內文變數，正確跳脫引號及換行。請勿固定傳送範例，正式端點會直接解鎖符合的訂單。

   ```json
   {
     "raw_text": "【LINE Bank】您的主帳戶已收到轉帳 TWD 29，附言：1234",
     "allow_amount_only_fallback": false
   }
   ```

5. 用隔離的測試專案驗證成功、重複與無法配對的通知。金額及附言須唯一對應至一筆待轉帳或待核對訂單。檢查回應的 `matched` 及 `unlocked`，兩者皆為 `true` 才代表已自動解鎖。推播延遲、缺少附言或無法配對時，請在網銀核對入帳明細，再到「待確認收款訂單」手動確認。

請限制手機及資料庫的存取權限。成功配對的訂單會保留通知前 200 個字元。避免在日誌記錄密鑰、通知全文或測試預覽的查詢參數，未儲存的預覽請求可能含有完整帳號。

## 6. 免備用手機！Ubuntu 伺服器內建 Email（IMAP）自動對帳

只要收款帳戶實際收到含金額及 4 碼附言的成功入帳 Email，Ubuntu 上的排班伺服器就能自行收信、核對訂單並解鎖。LINE Bank 公開說明列出 App 與 LINE 的交易通知，以及 Email 登入通知。請先用一筆實際入帳確認你的帳戶會寄出可對帳的信。若只有 App／LINE 推播，請沿用第 5 節的 Webhook 或人工核對。 [LINE Bank 交易通知說明](https://corp.linebank.com.tw/blog/bd4b26f3-77f2-434c-a04c-cd4cdf27e1e0)

1. 準備對帳專用的 Gmail 帳戶與 `BankAlerts` 標籤。只讓郵件服務已驗證來源的成功入帳信進入該標籤，並保持未讀。先清理舊通知，避免它們與新訂單配對。`SCHEDULER_IMAP_SENDER_FILTER` 只比對寄件人與主旨中的文字，來源驗證由郵件服務負責。若無法確認來源，請人工核對。 [LINE Bank 官方聯絡方式](https://www.linebank.com.tw/support/contact-us/inquiry-main)
2. 在 Google 帳戶開啟兩步驟驗證，建立一組排班伺服器專用的應用程式密碼。個人 Gmail 已預設開啟 IMAP。 [Gmail IMAP 設定](https://support.google.com/mail/answer/7126229?hl=zh-Hant) [Google 應用程式密碼](https://support.google.com/mail/answer/185833?hl=zh-Hant)
3. 移除 `.env.example` 下列設定範例的註解，填進 Ubuntu 專案根目錄的 `.env`。填入完整 Gmail 帳號及應用程式密碼，保留 `chmod 600 .env`，並確認已設定專用的 `SCHEDULER_ADMIN_SECRET`。`INBOX` 是預設資料夾，範例使用專用標籤。將寄件人篩選改成實際驗證過的銀行寄件地址。

   ```dotenv
   SCHEDULER_IMAP_HOST=imap.gmail.com
   SCHEDULER_IMAP_PORT=993
   SCHEDULER_IMAP_USER=payments@example.com
   SCHEDULER_IMAP_PASSWORD=replace-with-gmail-app-password
   SCHEDULER_IMAP_FOLDER=BankAlerts
   SCHEDULER_IMAP_SENDER_FILTER=@linebank.com.tw
   SCHEDULER_IMAP_POLL_SECONDS=15
   SCHEDULER_IMAP_AMOUNT_FALLBACK=false
   ```

4. 在 Ubuntu 執行 `docker compose up -d --build`。有待轉帳或待核對的訂單時，排班伺服器才會自動登入 IMAP。每次檢查最多處理最新 30 封未讀郵件，成功核對的信才會標為已讀。請保留 `SCHEDULER_IMAP_AMOUNT_FALLBACK=false`，讓配對同時比對金額與附言。
5. 建立測試訂單並用該筆附言試轉。以下指令在 Ubuntu 主機檢查狀態並立即執行一次查信，兩個端點均需提供 `X-Admin-Secret`。立即檢查即使沒有未結訂單也會連線。確認 `last_error` 為 `null`，測試訂單的 `verified_by` 是 `EMAIL_IMAP`，且對應專案已解鎖。

   ```bash
   read -rsp 'Admin secret: ' scheduler_admin_secret; printf '\n'
   curl -fsS -H "X-Admin-Secret: $scheduler_admin_secret" http://127.0.0.1:8000/api/admin/imap-status
   curl -fsS -X POST -H "X-Admin-Secret: $scheduler_admin_secret" http://127.0.0.1:8000/api/admin/imap-check-now
   unset scheduler_admin_secret
   ```

若回報「標記郵件為已讀」失敗，請先在後台確認訂單已付款，再到郵箱手動將對應郵件標為已讀。若銀行通知缺少附言或無法核對，請在網銀查證入帳再手動解鎖。

## 隱私與合規

- 建議以代號排班，避免上傳真實姓名、員工編號或病患資料。限制排班資料庫、備份與付款記錄的存取。
- 對外營業前，請確認個人帳戶的商業使用條款、收款限額和風控規則。必要時申辦業者核可的商戶帳戶。
- 台灣自 2025 年起，境內網路銷售勞務的營業稅起徵點為每月 NT$50,000。達起徵點應辦理稅籍登記，未達仍可能有所得申報義務。請依實際營業型態向國稅局確認。 [財政部網路交易課稅法規](https://www.etax.nat.gov.tw/etwmain/tax-info/network-transaction-taxtation-area/regulation)
