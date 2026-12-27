# 變更紀錄

套件的版本就是映像標籤 `<tailscale 版本>-r<套件修訂>`（`quadlet/woow-tailscale.container` 的
`Image=`）。只有映像內容改變時才升 `-rN`（見 README「提供什麼」）；只動腳本、設定清單或文件的
變更先記在「未發佈」，下一次升版時併入那個版本。

## 未發佈

- 設定引擎 2.0.8（與 Woow_cockpit `app-settings/` 逐位元組相同，測試釘選 SHA-256）：設定變更的 `try-restart` 回報成功後，再觀察服務 15 秒；服務在這段時間停止、失敗，或被 systemd 反覆重新啟動（例如新設定讓應用一啟動就結束），也算套用失敗並自動回退（2.0.7 看不到這種情況）。有服務重新啟動的套用因此多花約 15 秒。設定頁「等待重新啟動」的提示不再列出主機上沒有的服務，也不列計時器執行的一次性工作。從 2.0.4 升上來，一併帶入 2.0.5–2.0.7：自訂環境變數名稱也以正規形式比對（受保護的名稱換成不同大小寫或 `__` 數量仍會拒絕，2.0.5）、首次安裝欄位的保護（2.0.6）、secret 還不存在時 `podman secret create` 不加 `--replace`（podman 4.9.3 會拒絕），以及背景套用失敗時把這次改過的 env 鍵改回原值並重新套用、頁面顯示「已回退」（2.0.7）。需要認得引擎 2.0.8 的 Cockpit（`BOUND_REPLAY_ENGINES` 含 2.0.8），請先更新 Cockpit 再更新這個套件。映像沒有變，不升 `-rN`。

- 全新安裝的 Podman 節點預設不上傳診斷記錄到 Tailscale。既有節點保留原設定，舊檔缺鍵時維持原有行為。

- Cockpit 會在儲存、重試和背景套用前核對 Tailscale 安裝目標，避免原生節點誤寫舊的 Quadlet 設定。
  首次安裝仍可在分頁確認新的節點名稱，已停止的節點變更身分後仍保持停止。

- Ubuntu 安裝與升級預設使用官方 stable 套件、systemd 和 tailscale0。保留明確指定的
  `--podman` 舊版入口，加入原生與容器衝突檢查以及同機切換、回復與 Serve 驗證說明。

- Settings engine 2.0.4 candidate: refuse settings, actions and retries when systemd state cannot be confirmed, before writing settings or starting a job; pinned by SHA-256.

- Settings engine 2.0.3 candidate (Woow_cockpit commit `07c1731e0087e78274d846d540e377fc8159e379`): bound replay checks the observed run ID under the settings lock; new run IDs include random entropy. Legacy unbound replay remains available to old clients.

### 新增
- **Cockpit 設定分頁（設定協定 v2）**：Cockpit「工具 → 應用軟體 → Tailscale → 設定」可以直接改
  控制伺服器、節點名稱、配對金鑰、標籤、接受 DNS、接受路由、宣告子網路由、作為出口節點、
  使用出口節點、不上傳診斷記錄與記錄等級，欄位與 Home Assistant 外掛、PaaS 的 VPN 節點設定對齊。
  - 新檔案：`config/settings.json`（欄位清單）、`scripts/settings.py`（入口）、
    `scripts/lib/woow_app_settings.py`（Woow_cockpit `app-settings/` 引擎 2.0.1，逐位元組相同）、
    `scripts/settings-install.sh`（設定分頁執行的安裝程式）。
  - 控制伺服器與節點名稱是身分變更：頁面要再次確認，確認過才以 `--allow-identity-change`
    重新執行 `install.sh`；其他欄位改完只重新啟動正在執行的節點。
  - `install.sh` 每次執行都把 checkout 路徑寫進 `~/.config/woow-tailscale/package-dir`
    （0600），Cockpit 靠它找到這個套件。
- 設定引擎更新為 2.0.2（與 Woow_cockpit `app-settings/` 逐位元相同，測試釘住新的 SHA-256）：超過 2^53 的數字直接拒絕，不會再讓設定頁讀取失敗；podman 出錯時密碼欄顯示「無法確認」（`secret-unknown`），不再當成未設定，清除時也會拒絕；套用前先檢查整個請求與每個要改寫的 env 檔，之後的步驟失敗時逐項說明哪些已保存（`partial`），已保存的部分按「重新套用」即可生效；「重新套用」會再問一次原本要確認的事（`{"confirm": true}`）。測試用的假 podman 對不存在的 secret 改用 podman 自己的「no such secret」訊息回答。
- **不上傳診斷記錄**：`tailscale.env` 新增 `TS_NO_LOGS_NO_SUPPORT`（tailscaled 自己讀這個變數，
  效果同 `--no-logs-no-support`）。預設 `false`，與先前版本相同：照常上傳。既有安裝的
  `tailscale.env` 沒有這一行時也是 `false`；`install.sh` 會提醒範例檔多了這個鍵。
- `tests/app-settings.py`：設定分頁的協定測試（假的 systemctl／systemd-run／podman），
  在 `.github/workflows/scripts.yml` 執行。

## 1.102.3-r2 — 2026-10-19
- `tailscale web` 改聽 `127.0.0.1:8089`（原本 `:8088`，留給 woow-auth-gateway）。升級時指向
  `127.0.0.1:8088` 的 `tailscale serve` 轉發或 reverse proxy 要改成 `8089`。
- 推送與映像標籤相同的 git tag 時，把 arm64 映像發佈到 `ghcr.io/woowtech/woow-tailscale`。

## 1.102.3-r1 — 2026-09-12
- 第一個 Quadlet 版本：主機網路加 userspace 模式的單一 unit，bind mount 的 state 目錄保存節點身分。
- `install.sh`（身分、state 目錄與 UDP 連接埠防護）、`upgrade.sh`（watchdog 與自動回滾）、
  backup、restore、uninstall，以及以 watchdog 保護、從 compose／手動部署接管的 `migrate-legacy.sh`。
