<img src="assets/icon.svg" width="64" height="64" alt="">

# 醫院三班共用排班系統

一套針對醫院三班制（白班、小夜、大夜）設計的**離線雙系統桌面排班軟體**（支援 **Windows** 與 **macOS**）。
底層使用 **Google OR-Tools CP-SAT** 限制規劃求解器與**獨立規則驗證器**，確保班表合規、降低高壓連班疲勞，並在跨班協調資源時**自動保護來源班別不違反排班原則**。

## 核心規則與功能
- **兩週至少休 4 天（固定週期）**：依台灣《勞基法》第 36 條及院方工時制度、固定週期起算日跨月延續計算，不因換月歸零；支援假別細分檢查。
- **最多連上 5 天（嚴禁連 6）**：跨週、跨月銜接上期尾端班表檢查，並精準最小化「完整連五／連四」段數與單人集中度。
- **Leader 與經驗搭配**：每班必有合格當班 Leader；正式 Leader 優先、全期最小化候補帶班次數；支援獨立作業人數、新人上限與帶教比例設定。
- **假日休假公平**：可自訂假日日曆（週末＋國定假日），縮小每人累計假日休假差距。
- **分階段按需匯入與跨班保護**：先排本班，無解時以 MUS 診斷精準指出缺口日期，再選擇協調本班一般畫假（必休絕不動）或按需匯入他班班表尋找跨班支援／連動補位——**同步保護原班人數、原班 Leader、11 小時班間休息與連勤規則**。
- **互動班表與獨立驗證**：產出 3～5 套差異方案比較；手動改班即時毫秒級驗證、支援復原/重做、鎖定格子、正式確認把關與 4 工作表 Excel (`.xlsx`) 匯出。

## 專案結構
- `docs/DATA_CONTRACT.md`：標準資料契約與規則規格。
- `engine/`：Python 3.12 核心引擎（OR-Tools CP-SAT、獨立驗證器、SQLite、FastAPI、Excel 匯出與 PyInstaller 打包腳本）。
- `desktop/`：Electron + React + TypeScript 跨平台桌面介面。
- `.github/workflows/build-release.yml`：GitHub Actions 免費自動化建置（Windows `.exe` ＋ macOS `.dmg`）。

## 本機開發與啟動（Windows）
### 1. 測試與啟動 Python 核心引擎
```powershell
cd engine
.venv\Scripts\python.exe -m pytest -v
```
可先用終端機檢視五組醫院小夜班模擬情境：
```powershell
.venv\Scripts\python.exe -m scheduler_engine.cli --scenario all
```

### 2. 啟動 Electron 桌面介面（開發模式）
```powershell
cd desktop
npm install
npm run dev
```
Electron 會自動啟動本機 Python 引擎並開啟桌面視窗，所有資料皆存於本機 SQLite（離線不離院）。

## 免費雙系統打包（Windows 本機 ＋ macOS GitHub Actions）
### Windows 本機打包 `.exe`
```powershell
cd engine
.venv\Scripts\python.exe build_sidecar.py
cd ..\desktop
npm run package:win
```
完成後安裝檔位於 `desktop/release/`。

### macOS 免費雲端打包 `.dmg`（$0 成本）
1. 將本專案推送至 **GitHub 公開倉庫（Public Repository）**（公開倉庫的 GitHub Actions `macos-latest` 完全免費、無額度費用）。
2. 在 GitHub 頁面進入 **Actions → Build & Release (Windows + macOS Free CI)**，每次 push 或手動點選 **Run workflow**，完成後即可於 **Artifacts** 下載 `HospitalScheduler-macOS-AppleSilicon`（`.dmg`）與 `HospitalScheduler-Windows-x64`（`.exe`）。
3. 若推送版本標籤（例如 `git tag v0.2.0 && git push --tags`），會自動建立 GitHub Release 並附上雙系統安裝檔。
4. **macOS 首次開啟說明（免付費 Apple 開發者帳號 $99/年）**：因 `.dmg` 採免費本機簽章，首次開啟若出現「無法驗證開發者」，請對 App 圖示按「右鍵 → 打開」，或在終端機執行 `xattr -cr /Applications/醫院三班排班系統.app` 即可正常使用。
