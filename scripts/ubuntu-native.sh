#!/usr/bin/env bash
# Install the official Ubuntu package. No secrets, login or routing changes here.
set -euo pipefail
die() { printf 'woow-tailscale: %s\n' "$*" >&2; exit 1; }
mode=install
case "$#" in
    0) ;;
    1) case "$1" in
        --dry-run) mode=plan ;;
        --stage) mode=stage ;;
        --help|-h)
            echo 'sudo scripts/install.sh [--dry-run | --stage]'
            echo 'Ubuntu native systemd installation. --stage is for a supervised migration only.'
            echo 'Use scripts/install.sh --podman ... only on legacy hosts without native Tailscale.'
            exit ;;
        *) die "Unsupported Ubuntu option: $1. Use --help." ;;
    esac ;;
    *) die 'Choose one Ubuntu installation mode. See --help.' ;;
esac
# shellcheck source=/dev/null
. /etc/os-release
[[ $ID == ubuntu ]] || die 'This path requires Ubuntu.'
suite=${VERSION_CODENAME:?Missing Ubuntu codename}
[[ $suite =~ ^[a-z]+$ ]] || die 'Invalid Ubuntu codename'
keyring=/usr/share/keyrings/tailscale-archive-keyring.gpg
source_list=/etc/apt/sources.list.d/tailscale.list
base=https://pkgs.tailscale.com/stable/ubuntu
fingerprint=2596A99EAAB33821893C0A79458CA832957F5868
if [[ $mode == plan ]]; then
    echo "Ubuntu $suite | official Tailscale stable | systemd tailscaled | kernel tailscale0"
    echo 'Preflight only. No changes. Existing Podman nodes need an offline state transfer.'
    exit 0
fi
(( EUID == 0 )) || die 'Re-run with sudo from an independent management session.'
[[ -c /dev/net/tun ]] || die '/dev/net/tun is required.'
[[ -d /run/systemd/system ]] || die 'Systemd is required.'
for tool in curl gpg apt-get systemctl install pgrep flock; do
    command -v "$tool" >/dev/null || die "Missing prerequisite: $tool"
done
exec 9>/run/woow-tailscale-native.lock
flock -n 9 || die 'An installer is already running.'
active=0
if systemctl is-active --quiet tailscaled; then active=1; fi
if [[ $mode == stage ]]; then
    [[ $active == 0 && ! -e /var/lib/tailscale/tailscaled.state && ! -e /usr/sbin/tailscaled ]] ||
        die 'Staging requires a host without a native installation or native identity.'
    [[ ! -e /etc/systemd/system/tailscaled.service && ! -L /etc/systemd/system/tailscaled.service ]] || die 'Existing service override. Review before staging.'
elif [[ $active == 0 ]]; then
    if pgrep -x tailscaled >/dev/null || compgen -G '/home/*/.config/containers/systemd/woow-tailscale.container' >/dev/null ||
        [[ -e /root/.config/containers/systemd/woow-tailscale.container || -e /etc/containers/systemd/woow-tailscale.container ]]; then
        die 'Another node or Quadlet exists. Review docs/ubuntu-native.md before migration.'
    fi
    [[ ! -e /var/lib/tailscale/tailscaled.state ]] || die 'Native state exists with a stopped daemon. Review it before starting.'
elif ! dpkg-query -W -f='${Status}' tailscale 2>/dev/null | grep -qx 'install ok installed'; then
    die 'An unmanaged native daemon is already running.'
fi
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
curl -fsS --proto '=https' --max-time 45 "$base/$suite.noarmor.gpg" -o "$tmp/key"
actual=$(gpg --batch --homedir "$tmp" --with-colons --show-keys "$tmp/key" | awk -F: '$1=="pub" {want=1} $1=="fpr" && want {print $10;want=0}')
[[ $actual == "$fingerprint" ]] || die 'Unexpected signing key. Check the publisher before proceeding.'
printf 'deb [signed-by=%s] %s %s main\n' "$keyring" "$base" "$suite" >"$tmp/list"
for pair in "key:$keyring" "list:$source_list"; do
    dest=${pair#*:}
    [[ ! -L $dest ]] || die "Refusing symlink $dest"
    if [[ -e $dest ]]; then
        cmp -s "$tmp/${pair%%:*}" "$dest" || die "Review existing $dest before continuing."
    else
        install -m 0644 "$tmp/${pair%%:*}" "$dest"
    fi
done
opts=(-o "Dir::Etc::sourcelist=$source_list" -o Dir::Etc::sourceparts=- -o APT::Get::List-Cleanup=0 -o APT::Update::Error-Mode=any)
apt-get "${opts[@]}" update
if [[ $mode == stage ]]; then
    # Do not allow the package manager or a reboot to start a second node.
    systemctl mask tailscaled.service
fi
DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l apt-get -y --no-remove --no-install-recommends install tailscale
if [[ $mode == stage ]]; then
    if systemctl is-active --quiet tailscaled; then die 'Unexpected daemon start. Stop the migration.'; fi
    [[ $(systemctl is-enabled tailscaled 2>/dev/null || :) == masked ]] || die 'Expected a masked service.'
    echo 'Staged only. Keep the native service masked until the old daemon is stopped and state is adopted.'
    exit 0
fi
systemctl enable --now tailscaled
systemctl is-active --quiet tailscaled || die 'tailscaled is not running.'
tailscale version
echo 'For a new node run: sudo tailscale up --accept-dns=false --accept-routes=false'
echo 'After approval check: tailscale status; ip addr show tailscale0'
