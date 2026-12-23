#!/bin/sh
set -eu

if [ "$(id -u)" -ne 0 ]; then
    echo "Lancez ce script avec sudo : sudo ./Scripts/install.sh" >&2
    exit 1
fi

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT_DIR=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
. "$SCRIPT_DIR/platform.sh"

if ! command -v apt-get >/dev/null 2>&1 || ! command -v systemctl >/dev/null 2>&1; then
    echo "Installation prise en charge sur Raspberry Pi OS Bookworm ou Trixie (systemd)." >&2
    exit 1
fi
. /etc/os-release
if ! youpi_supported_os "${VERSION_CODENAME:-}"; then
    echo "Cette installation cible Raspberry Pi OS Bookworm ou Trixie; version détectée : ${VERSION_CODENAME:-inconnue}." >&2
    exit 1
fi

echo "Installation des paquets système..."
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y \
    avahi-daemon dnsmasq-base network-manager python3 python3-flask \
    python3-venv sudo vlc-bin vlc-plugin-base

if ! id youpi >/dev/null 2>&1; then
    useradd --system --user-group --home-dir /var/lib/youpi --create-home --shell /usr/sbin/nologin youpi
fi
usermod -aG audio,video youpi

install -d -o root -g root -m 755 /opt/youpi/app
cp -R "$ROOT_DIR/webflask/." /opt/youpi/app/
install -d -o root -g root -m 755 /etc/youpi
install -d -o root -g root -m 755 /usr/local/lib/youpi
install -o root -g root -m 755 "$SCRIPT_DIR/wifi-helper.py" /usr/local/lib/youpi/wifi-helper
install -d -o youpi -g youpi -m 755 /var/lib/youpi

if [ ! -x /opt/youpi/venv/bin/python ]; then
    python3 -m venv --system-site-packages /opt/youpi/venv
fi
/opt/youpi/venv/bin/pip install --disable-pip-version-check --no-cache-dir -r "$ROOT_DIR/requirements.txt"

VLC_PASSWORD=$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')
umask 077
printf 'YOUPI_VLC_PASSWORD=%s\n' "$VLC_PASSWORD" > /etc/youpi/player.env
chmod 600 /etc/youpi/player.env
install -d -o youpi -g youpi -m 700 /var/lib/youpi/.config/vlc
printf 'telnet-password=%s\n' "$VLC_PASSWORD" > /var/lib/youpi/.config/vlc/vlcrc
chown youpi:youpi /var/lib/youpi/.config/vlc/vlcrc
chmod 600 /var/lib/youpi/.config/vlc/vlcrc
unset VLC_PASSWORD

if [ ! -f /etc/youpi/ap-password ]; then
    python3 -c 'import secrets; print(secrets.token_urlsafe(15))' > /etc/youpi/ap-password
    chmod 600 /etc/youpi/ap-password
fi
AP_PASSWORD=$(cat /etc/youpi/ap-password)

systemctl enable --now NetworkManager avahi-daemon
if ! nmcli -t -f NAME connection show | grep -Fxq 'YouPi-Setup'; then
    nmcli connection add type wifi ifname wlan0 con-name YouPi-Setup ssid YouPi-Setup \
        802-11-wireless.mode ap 802-11-wireless.band bg \
        wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$AP_PASSWORD" \
        ipv4.method shared ipv4.addresses 10.42.0.1/24 ipv6.method disabled \
        connection.autoconnect yes connection.autoconnect-priority -100
else
    nmcli connection modify YouPi-Setup connection.autoconnect yes \
        connection.autoconnect-priority -100 ipv4.method shared \
        ipv4.addresses 10.42.0.1/24 ipv6.method disabled \
        802-11-wireless.mode ap 802-11-wireless.band bg \
        802-11-wireless.ssid YouPi-Setup \
        wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$AP_PASSWORD"
fi

nmcli radio wifi on
printf '%s\n' 'youpi ALL=(root) NOPASSWD: /usr/local/lib/youpi/wifi-helper' > /etc/sudoers.d/youpi-wifi
chmod 440 /etc/sudoers.d/youpi-wifi
visudo -cf /etc/sudoers.d/youpi-wifi

install -o root -g root -m 644 "$SCRIPT_DIR/youpi-player.service" /etc/systemd/system/youpi-player.service
install -o root -g root -m 644 "$SCRIPT_DIR/youpi.service" /etc/systemd/system/youpi.service
systemctl daemon-reload
systemctl enable --now youpi-player.service youpi.service
systemctl restart youpi-player.service youpi.service

echo
echo "YouPi est installé. Point d’accès de première connexion :"
echo "  Wi-Fi : YouPi-Setup"
echo "  Mot de passe : $AP_PASSWORD"
echo "  Page : http://10.42.0.1:8080"
echo "Sur le Wi-Fi de la maison, ouvrez http://$(hostname -s).local:8080."
