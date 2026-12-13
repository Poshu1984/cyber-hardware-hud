# Cyber Hardware HUD

輕量級 Windows 11 桌面硬體監控小工具，內建 3 套向量繪製介面皮膚，支援遊戲滑鼠穿透（Click-Through）、無段縮放、透明度調整、橫向/網格雙版面與開機自動啟動。

A lightweight, always-on-top Windows 11 hardware monitoring HUD built with Python and PySide6. Features 3 vector-rendered skins, click-through overlay mode for borderless games, smooth scaling, opacity control, and AIDA64 Shared Memory integration.

## 下載與使用 / Download & Usage

### 方法 A：直接下載免安裝 `.exe`（一般用戶）
1. 前往本專案右側的 **Releases** 下載最新版的 `CyberHardwareHUD.exe`。
2. 建議安裝 Google Fonts 開源字體 [Orbitron](https://fonts.google.com/specimen/Orbitron) 以獲得最佳視覺效果。
3. 雙擊執行即可。（*註：此執行檔由本倉庫 GitHub Actions 公開原始碼自動編譯，因未購買商業數位簽章，Windows SmartScreen 初次執行可能跳出提醒，點選「仍要執行」即可，或改用方法 B 自行以 Python 執行。*）

### 方法 B：從原始碼執行（Python 用戶）
```powershell
pip install -r requirements.txt
pythonw cyber_hud.pyw
```

### 啟用 CPU 溫度（選配）
開啟 AIDA64 →「偏好設定」→「硬體監視」→「外部程式」→ 勾選「啟用共享記憶體（Enable shared memory）」。未開啟時會自動安全顯示 `--°C`。

## 快捷鍵一覽 / Hotkeys

| 快捷鍵 / 操作 | 功能說明 |
| :--- | :--- |
| `Ctrl + Alt + H` | 顯示 / 隱藏監控視窗 |
| `Ctrl + Alt + L` | 開啟 / 關閉遊戲滑鼠穿透鎖定 |
| `Ctrl + Alt + M` | 循環切換 3 套介面皮膚（Cyber / Industrial / Dot-Matrix） |
| `Ctrl + Alt + O` | 切換網格 / 橫向條狀排列 |
| `Ctrl + 滾輪` | 調整視窗縮放比例（60%–180%） |
| `Alt + 滾輪` | 調整視窗透明度（30%–100%） |
| 右鍵點擊視窗 / 系統匣圖示 | 開啟完整設定選單與「開機自動啟動」開關 |

## 授權聲明 / License
- 本專案程式碼採用 [MIT License](LICENSE) 開源授權。
- 依賴第三方套件 `PySide6`（LGPLv3）與 `psutil`（BSD-3-Clause）。
