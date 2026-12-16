# Ubuntu 主機版 Tailscale

Ubuntu 預設由官方 stable APT 套件提供 `tailscaled.service`。需有 systemd、核心 TUN、curl、
gpg、apt、procps 和 util-linux。執行前確認能從其他管理通道登入。套件更新可能重啟 VPN。

## 新節點

```bash
scripts/install.sh --dry-run
sudo scripts/install.sh
sudo tailscale up --accept-dns=false --accept-routes=false
systemctl is-enabled tailscaled
systemctl is-active tailscaled
tailscale status --peers=false
ip -br address show tailscale0
```

在瀏覽器完成官方帳戶登入，核對裝置名稱與 tailnet。使用自管控制平面的新節點，首次登入
須另外指定自己的 `--login-server`。保留原有路由與 DNS 政策。預設不開子網路由、
出口節點、SSH 或公開入口。主機原生模式會改變主機的 VPN 可達性，須檢查服務綁定位址
與 tailnet 存取權限。不要將登入連結、裝置狀態或授權金鑰放入 Git。

`--dry-run` 只顯示所選模式。實際執行會核對官方套件庫簽章金鑰指紋、現有來源設定及
使用中的 daemon。已存在的來源或金鑰不同時先人工核對，不會自動覆寫。正式安裝不會
替使用者登入。APT 安裝後的首次登入前，狀態可能為 NeedsLogin。

## 現有 rootless Quadlet 同機轉換

舊節點很可能承載管理通道。請先建立與 VPN 無關的 SSH 或主控台，設定在驗收逾時後自動
回復的本機工作，確認有足夠磁碟空間。一次只換一個節點。以下為核對流程，需按實際的
擁有者、掛載和網路政策調整。不同機器之間請分別建立裝置身分。

1. 在原服務帳戶下記錄 `systemctl --user show -p SourcePath woow-tailscale.service` 和
   `podman inspect woow-tailscale --format '{{json .Mounts}}'`。核對實際來源路徑、
   版本、登入狀態、裝置 ID、兩種 IP、DNS 名稱、路由、Serve、管理埠與健康基準。
   只記錄必要的非敏感欄位。保留可立即還原的映像、Quadlet 和受限備份。
2. 由管理員執行 `sudo scripts/install.sh --stage`。只在尚未安裝原生版的主機使用。
   此模式先 mask 原生服務再安裝。套件可能提示無法 preset 已 mask 的服務。
   確認舊節點在線，`systemctl is-enabled tailscaled` 顯示 masked，原生 daemon 未啟動。
   中途中斷應先檢查套件與 mask 狀態。
3. 停舊版 `systemctl --user stop woow-tailscale.service`，確認沒有殘留 daemon。
   將該 Quadlet 原始檔移到產生器搜尋範圍外並執行 `systemctl --user daemon-reload`。
   確認其他 pod、計時器、開機腳本不會重建它。從這一步起 VPN 會短暫中斷。
4. 確認來源目錄為已核准的實體目錄，未含連結或特殊檔案。保留離線原件於同機 root
   專用備份。核對目標目錄為空，再由管理員將整個離線狀態目錄內容複製到
   `/var/lib/tailscale/`，使用 root 擁有、目錄 0700、狀態檔 0600。不得把狀態寫入
   程式碼、輸出至螢幕或從兩個執行中的節點共用。已有任何不同的原生身分即停止。
5. `sudo systemctl unmask tailscaled` 後執行 `sudo systemctl enable --now tailscaled`。
   勿執行新的 login 或 logout。核對裝置 ID、IP、tailnet、DNS 名稱、設定與原機一致。
   如要求重新註冊，先回復再找出狀態載入失敗的原因。
6. 主機核心模式下，僅綁 loopback 的服務需要逐項確認。先看 `sudo tailscale serve status`，
   保留原本的 HTTPS 轉送。下例只對 VPN 開放已核准的單一測試服務，請替換成自己的埠。
   這裡不啟用 Funnel。用另一台已授權的裝置驗證，並核對本機管理服務仍無公網監聽。

   ```bash
   sudo tailscale serve --bg --tcp=18001 tcp://127.0.0.1:18001
   sudo tailscale serve status
   ```

7. 使用 `ip route get <核准的對端位址>` 確認來源位址和介面。從主機驗證每個實際的
   HTTPS 服務，保留原主機名稱與憑證檢查。確認 DNS、路由、SSH 偏好、控制平面、
   各個管理入口，重啟服務後再做一次。VPN 上的 443 可能由 Serve 使用。預計對外的
   轉送器只可綁定規劃的 VPC 私有位址，避免和 VPN 管理入口發生衝突。
8. 核對只有一個 daemon、開機自動啟用、舊 unit 已退出，所有驗收通過才取消回復計時器。
   保留受限備份。若失敗，先停止、停用並 mask 原生服務，確認已停止。將原生狀態
   另存於受限目錄，復原原本擁有者與權限的舊狀態、Quadlet 與環境，再以原帳戶執行
   `systemctl --user daemon-reload` 和 `systemctl --user start woow-tailscale.service`。
   在另一端核對身分、IP 與服務。切換後若已輪替裝置身分，先檢查最新狀態再決定回復方式。

## 維護範圍

原生更新使用 `sudo scripts/upgrade.sh`，主機設定使用 `sudo tailscale set`。
既有 Quadlet 由原使用者維護，執行 `scripts/install.sh --podman`。舊機的 Cockpit 設定、
容器備份還原和遷移腳本屬於 Podman 功能。它們不負責原生服務的狀態備份。
HA add-on、K3s Pod 及非 Ubuntu 平台的安裝政策維持原狀。

### 原生安裝與 Cockpit 設定頁

先用 `systemctl is-active tailscaled.service` 和 `systemctl --user is-active woow-tailscale.service`
分辨實際執行的服務。Cockpit 的「記錄等級」只控制 Quadlet 套件的 `TS_LOG_LEVEL`。
若有 `/usr/sbin/tailscaled` 執行檔、`/run/tailscale/tailscaled.sock` 通訊端或
`/etc/default/tailscaled`，這版套件會拒絕從 Quadlet 分頁儲存或重試。背景作業也會重新檢查。
若原生標記在儲存後才出現，舊檔裡會保留剛儲存的值，請先核對目標，勿盲目重試。
較早版本的入口可能仍顯示表單，甚至寫入舊檔並回報成功。請勿用舊表單管理原生節點。
若 SSH 連線正經過該節點，請先備妥獨立管理入口再安排服務切換。

- [官方 Linux 安裝說明](https://tailscale.com/docs/install/linux)
- [官方 Ubuntu 套件](https://pkgs.tailscale.com/stable/)
- [tailscaled 參數](https://tailscale.com/docs/reference/tailscaled)
- [Tailscale Serve](https://tailscale.com/docs/reference/tailscale-cli/serve)
