<img src="assets/icon.svg" width="64" height="64" alt="">

# 排班軟體

排班軟體支援一般排班與護理／專業輪班。貼上名單，設定白班、小夜或大夜的人數範圍，就能標記休假、比較多套班表、協調人力缺口，最後匯出 Excel。Windows 與 macOS 桌面版可離線使用，公開網頁版另提供專屬連結與整月解鎖。

**[閱讀五步驟使用說明](docs/USER_GUIDE.md)**，或在軟體的側欄、頂端書本圖示或歡迎畫面開啟說明。

## 核心規則與功能

- **兩種模式**。一般排班適合門市、餐飲與客服。護理排班會額外啟用每班主管與資深帶新人，優先安排正式主管。
- **六項可選規則**。可自由切換帶班主管、減少連四／連五、假日休假公平、帶教、缺口協調與嚴格法定假別。既有專案可在「排班規則與假日」調整。
- **連勤與休息**。預設最多連上五天，固定兩週週期至少休四天。可設定工時制度、起算日及班間休息時數，並匯入上期班表銜接跨月檢查。
- **缺口診斷與跨班保護**。先排本班，必要時協調畫假或匯入他班班表。借調時一併檢查原班人數、主管配置、班間休息及連勤限制。
- **多方案比較與獨立驗證**。使用 Google OR-Tools CP-SAT 求解，對照候補次數、連班與假日差距。可改班、鎖定、復原及重做，確認正式班表後匯出含四張工作表的 Excel 檔。

## 專案結構
- `docs/DATA_CONTRACT.md`：標準資料契約與規則規格。
- `engine/`：Python 3.12 核心引擎（OR-Tools CP-SAT、獨立驗證器、SQLite、FastAPI、Excel 匯出與 PyInstaller 打包腳本）。
- `desktop/`：Electron + React + TypeScript 跨平台桌面介面。
- `.github/workflows/build-release.yml`：GitHub Actions 自動化建置（Windows `.exe` ＋ macOS `.dmg`）。

## 本機開發與啟動（Windows）
以下各節從專案根目錄開始。開發環境可使用 Python 3.12 與 Node.js 22。

### 1. 測試與啟動 Python 核心引擎

首次使用請建立虛擬環境並安裝相依套件。

```powershell
cd engine
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\python.exe -m pytest -v
```
想單獨測試求解器，可在同一個終端機執行內建測試情境。
```powershell
.venv\Scripts\python.exe -m scheduler_engine.cli --scenario all
```

### 2. 啟動 Electron 桌面介面（開發模式）
```powershell
cd desktop
npm install
npm run dev
```
Electron 會自動啟動本機 Python 引擎並開啟桌面視窗，桌面版預設將專案保存在本機 SQLite。

## 雙系統打包（Windows 本機 ＋ macOS GitHub Actions）
### Windows 本機打包 `.exe`
```powershell
cd engine
.venv\Scripts\python.exe build_sidecar.py
cd ..\desktop
npm run package:win
```
完成後安裝檔位於 `desktop/release/`。

### macOS 雲端打包 `.dmg`
1. 將專案推送至已啟用 GitHub Actions 的 GitHub 儲存庫，工作流程會使用 Windows 和 macOS 執行器。
2. 在 GitHub 頁面進入 **Actions → Build & Release (Windows + macOS Free CI)**，推送至 `main` 或 `master`，或手動點選 **Run workflow**，完成後即可於 **Artifacts** 下載 `HospitalScheduler-macOS-AppleSilicon`（`.dmg`）與 `HospitalScheduler-Windows-x64`（`.exe`）。
3. 若推送版本標籤（例如 `git tag v0.2.0 && git push --tags`），會自動建立 GitHub Release 並附上雙系統安裝檔。
4. **macOS 首次開啟**。此建置未使用 Apple 開發者 ID 簽章。請先確定安裝檔來自可信來源，再對「排班軟體.app」按右鍵選「打開」。若確定檔案可信且已安裝到「應用程式」，也可在終端機執行 `xattr -cr /Applications/排班軟體.app`，清除該 App 的延伸屬性後再開啟。
