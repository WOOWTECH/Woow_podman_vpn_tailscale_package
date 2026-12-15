#!/usr/bin/env bash
# scripts/settings-install.sh: the installer the Cockpit settings page runs
# (config/settings.json "install"). Not meant to be run by hand: use scripts/install.sh.
#
# The settings engine (scripts/lib/woow_app_settings.py) first saves the new values in
# ~/.config/woow-tailscale/tailscale.env, then runs this script in its transient unit
# (woow-tailscale-settings-apply.service) with WOOW_SETTINGS_CHANGES set to the
# comma-separated keys of the fields that changed.
#
# Changing the control server (login_server) or the node name (hostname) of a running node
# is an identity change, which scripts/install.sh refuses without --allow-identity-change.
# Both fields declare confirm_change: the engine saves them only when the owner confirmed
# that change on the page. So the flag is passed exactly when one of them is in the list,
# and never otherwise; re-running the same failed apply ({} on the page) lists the same keys.
# shellcheck source-path=SCRIPTDIR
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)

if [[ -x /usr/sbin/tailscaled || -S /run/tailscale/tailscaled.sock ]]; then
  echo 'Quadlet settings cannot be applied to native Tailscale. Use sudo tailscale set.' >&2
  exit 1
fi
args=()
IFS=, read -r -a changed <<<"${WOOW_SETTINGS_CHANGES:-}"
for key in "${changed[@]}"; do
  case $key in
    login_server | hostname)
      args=(--allow-identity-change)
      break
      ;;
  esac
done
if [[ -f "$HOME/.config/containers/systemd/woow-tailscale.container" ]]; then
  args=(--podman "${args[@]}")
fi
printf '%s: running scripts/install.sh %s\n' "${0##*/}" "${args[*]}" >&2
exec bash "$REPO/scripts/install.sh" "${args[@]}"
