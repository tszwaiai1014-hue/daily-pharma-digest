# Daily Global Pharma News Digest

一個 **100% 免費、全自動雲端運行** 的每日全球藥廠新聞摘要系統：
- 每天早上約 **08:00 HKT** 由 GitHub Actions 自動執行（即使電腦關機亦照常運作）
- 混合抓取 **精選醫藥 RSS / 藥廠 Press Release / 監管機構 / 地區新聞** + **Gemini Google Search Grounding 補漏**
- 涵蓋五大地區：**United States、Japan、China、Europe、Hong Kong**
- 使用 Google AI Studio 免費 **Gemini API**（`google-genai` Interactions API）整理並輸出專業英文高管簡報，重點標註 **Otsuka** 及 Watchlist 藥廠與治療領域
- 每則摘要 100% 對應已驗證的真實來源連結，並透過 `data/sent_history.json` 自動跨日去重
- 透過 **Brevo 免費 API** 發送兼容 Outlook 桌面及手機版的精美 HTML 電郵至 `chris@otsuka.com.hk`

---

## 由零開始設定指南（約 10 分鐘完成）

### 步驟 1：取得 Google AI Studio 免費 Gemini API Key
1. 登入 [Google AI Studio](https://aistudio.google.com/)。
2. 點擊左下角或右上角的 **Get API key** → **Create API key**。
3. 複製生成的 `AIza...` 金鑰（稍後存入 GitHub Secrets 作為 `GEMINI_API_KEY`）。
   - 本系統已針對 Free Tier 優化：每日最多只呼叫 1–2 次 API；若 Google Search Grounding 遇到免費限額，會自動優雅降級改用 RSS 繼續完成，不會中斷寄信。

### 步驟 2：設定 Brevo 免費電郵 API（含防公司電郵攔截貼士）
1. 前往 [Brevo](https://www.brevo.com/) 免費註冊帳號（Free Plan 每日免費 300 封，毋須信用卡）。
2. **驗證發件人電郵（重要！）**：
   - 在 Brevo 後台進入 **Senders, Domains & Dedicated IPs** → **Senders** → **Add a sender**。
   - **強烈建議使用你的個人電郵（例如個人 Gmail / Outlook.com）作為 `SENDER_EMAIL`**，而**不要**直接填 `@otsuka.com.hk`！
     > 原因：企業域名通常啟用嚴格的 DMARC/SPF 防偽造政策，若未經公司 IT 設定 DNS 紀錄就從外部服務冒用 `@otsuka.com.hk` 發信，公司郵件伺服器很可能會直接拒收或放入隔離區。使用已驗證的個人 Gmail 作為發件人，並在公司 Outlook 把該地址加入「安全寄件者（Safe Senders）」最穩妥。
   - 到你的個人郵箱點擊 Brevo 驗證連結完成確認。
3. **取得 Brevo API Key**：
   - 點擊右上角帳號選單 → **SMTP & API** → **API Keys** → **Generate a new API key**。
   - 複製 `xkeysib-...` 金鑰（稍後存入 GitHub Secrets 作為 `BREVO_API_KEY`）。
4. **關閉 Brevo 未知 IP 封鎖（GitHub Actions 必做！）**：
   - Brevo 新帳號預設會封鎖未知 IP 的 API 呼叫，但 GitHub Actions 每次執行的雲端 IP 都是動態變動的。
   - 請前往 [Brevo Authorised IPs](https://app.brevo.com/security/authorised_ips) → 點選 **Deactivate blocking（停用 IP 封鎖）**，確保本機與 GitHub Actions 每日都能順利寄信。

### 步驟 3：建立 Private GitHub Repository 並上傳程式碼
1. 登入 [GitHub](https://github.com/)，建立一個新的 **Private** Repository（例如命名為 `daily-pharma-digest`）。
2. 將本資料夾所有檔案上傳（可用 GitHub Desktop、VS Code 或終端機 `git push`）：
   ```bash
   git init
   git add .
   git commit -m "Initial commit: Daily Global Pharma News Digest"
   git branch -M main
   git remote add origin https://github.com/<你的GitHub用戶名>/daily-pharma-digest.git
   git push -u origin main
   ```

### 步驟 4：設定 GitHub Secrets
進入你的 GitHub Repository → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**，逐一新增以下 Secrets：

| Secret 名稱 | 必填 | 內容範例 |
| :--- | :---: | :--- |
| `GEMINI_API_KEY` | 必填 | 你從 AI Studio 取得的 Gemini API Key |
| `BREVO_API_KEY` | 必填 | 你從 Brevo 取得的 `xkeysib-...` API Key |
| `SENDER_EMAIL` | 必填 | 你在 Brevo 驗證過的個人發件電郵（例如 `yourname@gmail.com`） |
| `RECIPIENT_EMAIL` | 選填 | `chris@otsuka.com.hk`（支援逗號分隔多個電郵，並會自動與 `config.yaml` 的 `email.recipients` 合併去重） |
| `SENDER_NAME` | 選填 | `Daily Pharma News Digest`（如不填會自動使用此預設值） |

> 同時請到 **Settings** → **Actions** → **General** → **Workflow permissions**，確認已勾選 **Read and write permissions**，讓排程執行後可以自動更新 `data/sent_history.json` 跨日去重紀錄。

### 步驟 5：立即手動試跑驗證
1. 在 GitHub Repository 點擊頂部 **Actions** 分頁 → 左側選擇 **Daily Global Pharma News Digest**。
2. 點擊右側 **Run workflow**：
   - **第一次建議先勾選 `dry_run`** → 點 **Run workflow**。完成後可於該次 Run 頁面最底部的 **Artifacts** 下載 `digest-preview-html` 在瀏覽器預覽排版效果。
   - 滿意後，再按 **Run workflow**（不勾選 `dry_run`），約 1 分鐘內 `chris@otsuka.com.hk` 就會收到第一封實戰簡報！
3. 如果第一封信落入 Outlook 的 Junk / 其他資料夾，右鍵將發件人加入 **Safe Senders（安全寄件者）**，之後每天早上 ~08:00 HKT 就會準時直達收件箱。

---

## 自訂與日常維護

- **修改 Watchlist（藥廠／治療領域）或增減 RSS 新聞源**：直接打開 [`config.yaml`](config.yaml) 編輯並儲存即可，無須改任何程式碼。
- **修改每日發送時間**：編輯 [`.github/workflows/daily_pharma_digest.yml`](.github/workflows/daily_pharma_digest.yml) 的 `cron: "45 23 * * *"`（UTC 時間；`23:45 UTC` = 香港時間早上 `07:45`，預留約 5–15 分鐘 GitHub 排程緩衝，令電郵約於 `08:00 HKT` 送達）。
- **本機測試指令**（如本機已安裝 Python 3.11+）：
  ```bash
  pip install -r requirements.txt
  cp .env.example .env   # 填入你的 API Keys
  python -m src.main --dry-run
  ```

---

## 專案結構

```text
├── .github/workflows/daily_pharma_digest.yml  # 每日雲端排程與自動 commit 去重紀錄
├── config.yaml                                # 地區、Watchlist、主題篩選、RSS 清單與模型設定
├── data/sent_history.json                     # 近 14 日已發送去重紀錄
├── src/
│   ├── config.py                              # 設定與環境變數讀取
│   ├── models.py                              # Pydantic 結構化輸出與驗證資料模型
│   ├── history.py                             # URL 正規化與標題相似度跨日去重
│   ├── fetcher.py                             # 多線程 RSS 抓取、24h 篩選、Watchlist 標記
│   ├── gemini_service.py                      # Gemini Interactions API 搜尋補漏與結構化摘要
│   ├── renderer.py                            # 兼容 Outlook 的 HTML + 純文字電郵排版
│   ├── mailer.py                              # Brevo v3 API 發信與異常警示電郵
│   └── main.py                                # 主程式 CLI 入口
└── tests/                                     # 單元測試
```
