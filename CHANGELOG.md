# 變更紀錄

套件的版本就是映像標籤 `<tailscale 版本>-r<套件修訂>`（`quadlet/woow-tailscale.container` 的
`Image=`）。只有映像內容改變時才升 `-rN`（見 README「提供什麼」）；只動腳本、設定清單或文件的
變更先記在「未發佈」，下一次升版時併入那個版本。

## 未發佈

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
