#!/bin/bash
# The half of install.sh that runs on the Pi, as root. Safe to run again.
set -euo pipefail

zone=$1
password=$2
sound=$3           # usb, or earbuds to use whatever the Pi's desktop uses
wifi=$4            # lock, unlock or leave: see pi-wifi.sh
code=$(cd "$(dirname "$0")/.." && pwd)
root=/opt/kabootar
data=/var/lib/kabootar

wacli=0.29.0        # the only version boxd accepts
wacli_sha256=c2a217ddd48ff4bf5ff4b23abe42253450fcdfe089616ff41cae0d835f301b35

step() { printf '\n%s\n' "$*"; }
fail() { printf '\nStopped: %s\n' "$*" >&2; exit 1; }

# Runs boxd from folder $1 the way the service will: same account, same options.
box() {
    local app=$1
    shift
    systemd-run --quiet --pipe --wait --collect ${settings[@]+"${settings[@]}"} \
        -p User="$account" -p SupplementaryGroups="audio gpio" -p WorkingDirectory="$app" \
        -p EnvironmentFile=/etc/kabootar.env \
        $root/venv/bin/python -m boxd --data $data --wacli $root/wacli-$wacli/wacli "$@"
}

[ "$(id -u)" = 0 ] || fail "run this through install.sh"
[ "$(uname -m)" = aarch64 ] || fail "this Pi needs the 64-bit Raspberry Pi OS"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' ||
    fail "this Pi needs a newer Raspberry Pi OS (Trixie). Write the SD card again with the current one"

account=boxd
settings=()
packages=()
if [ "$sound" = earbuds ]; then
    # Desktop sound, Bluetooth included, belongs to whoever is signed in to the
    # desktop. So for now the box runs as them.
    account=${SUDO_USER:-root}
    [ "$account" != root ] || fail "run this through install.sh"
    session=/run/user/$(id -u "$account")
    [ -S "$session/pipewire-0" ] || fail "sign in to the Pi's desktop as $account first, then run this again"
    settings=("--setenv=XDG_RUNTIME_DIR=$session" --setenv=KABOOTAR_MIC=pipewire --setenv=KABOOTAR_SPEAKER=pipewire --setenv=KABOOTAR_BOOST=8)
    packages=(pipewire-alsa)
fi

step "Installing system packages"
export DEBIAN_FRONTEND=noninteractive
apt-get -q update
apt-get -qy install --no-install-recommends \
    alsa-utils avahi-daemon ca-certificates curl iw libportaudio2 procps python3-venv rclone ${packages[@]+"${packages[@]}"}

step "Keeping the Wi-Fi awake"
# With power saving on, the Pi can browse but misses phones that try to reach it.
install -d -m 755 /etc/NetworkManager/conf.d
printf '[connection]\nwifi.powersave = 2\n' > /etc/NetworkManager/conf.d/zz-kabootar.conf
systemctl reload NetworkManager || true
for w in /sys/class/net/*/wireless; do
    [ -e "$w" ] || continue
    w=$(basename "$(dirname "$w")")
    iw dev "$w" set power_save off || true      # until the next restart, when the file above does it
    echo "  $w: $(iw dev "$w" get power_save || true)"
done

step "Preparing the box's own account and folders"
id boxd >/dev/null 2>&1 ||
    useradd --system --user-group --home-dir $data --no-create-home --shell /usr/sbin/nologin boxd
install -d -m 755 $root
[ -d $data ] || install -d -m 700 -o boxd -g boxd $data
[ -e /etc/kabootar.env ] || install -m 644 "$code/deploy/kabootar.env" /etc/kabootar.env
timedatectl set-timezone "$zone"

if [ ! -x $root/wacli-$wacli/wacli ]; then
    step "Downloading wacli $wacli"
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    curl -fsSL -o "$tmp/wacli.tar.gz" \
        "https://github.com/openclaw/wacli/releases/download/v$wacli/wacli_${wacli}_linux_arm64.tar.gz"
    echo "$wacli_sha256  $tmp/wacli.tar.gz" | sha256sum --check --quiet ||
        fail "the wacli download is not the file we expect"
    tar -xzf "$tmp/wacli.tar.gz" -C "$tmp" --no-same-owner
    [ -f "$tmp/wacli" ] || fail "the wacli download does not contain the program"
    install -d -m 755 $root/wacli-$wacli
    install -m 755 "$tmp/wacli" $root/wacli-$wacli/wacli.new
    mv $root/wacli-$wacli/wacli.new $root/wacli-$wacli/wacli
fi

step "Installing Python packages"
python3 -m venv $root/venv
$root/venv/bin/pip install --quiet --disable-pip-version-check --only-binary=:all: \
    -r "$code/deploy/requirements.txt"

# Checked beside the running box, which keeps working if this version does not.
step "Checking the parts"
rm -rf $root/app.new
install -d -m 755 $root/app.new
cp -R "$code/boxd" $root/app.new/
chmod -R u=rwX,go=rX $root/app.new
$root/venv/bin/python -m compileall -q $root/app.new
box $root/app.new --check || fail "a part marked FAILED above does not work. The box was not changed"

if [ "$sound" = earbuds ]; then
    step "Trying the earbuds"
    box $root/app.new --sound-test || echo "  Carrying on anyway: the box can still play messages if you heard the pigeon."
fi

step "Starting the box"
systemctl stop kabootar 2>/dev/null || true
chown -R "$account:" $data
ln -sfn $root/wacli-$wacli/wacli $root/wacli
rm -rf $root/app
mv $root/app.new $root/app
install -m 644 "$code/deploy/kabootar.service" /etc/systemd/system/kabootar.service
extra=/etc/systemd/system/kabootar.service.d
rm -f $extra/earbuds.conf
if [ "$sound" = earbuds ]; then
    install -d -m 755 $extra
    cat > $extra/earbuds.conf <<END
# Temporary, from install.sh --earbuds. A plain install removes it.
[Unit]
After=user@$(id -u "$account").service

[Service]
User=$account
Environment=HOME=$data XDG_RUNTIME_DIR=$session KABOOTAR_MIC=pipewire KABOOTAR_SPEAKER=pipewire KABOOTAR_BOOST=8
# Only the sound of their desktop, not their files.
ProtectHome=tmpfs
BindReadOnlyPaths=$session
END
fi
systemctl daemon-reload
box $root/app "$password" || fail "could not set the settings password"
systemctl enable --quiet kabootar
if ! systemctl start kabootar; then
    journalctl -u kabootar -n 30 --no-pager
    fail "the box did not start. Its last messages are above"
fi

if [ "$wifi" != leave ]; then
    step "Changing how the Pi picks its Wi-Fi access point"
    echo "  The Wi-Fi drops for a moment. If this window stops, the box is installed and the Pi finishes this by itself."
    install -m 755 "$code/deploy/pi-wifi.sh" $root/pi-wifi.sh
    log=/run/kabootar-wifi.log
    rm -f $log
    systemd-run --quiet --wait --collect --unit=kabootar-wifi -p StandardOutput=file:$log -p StandardError=inherit \
        bash $root/pi-wifi.sh "$wifi" || true
    sed 's/^/  /' $log || true
fi

step "The box is running, and will start by itself whenever the Pi has power."
if [ "$sound" = earbuds ]; then
    echo "It is using the desktop's sound for now. Once the USB mic and speaker are in, install without --earbuds."
fi
echo "Settings page, from a phone on this Wi-Fi: http://$(hostname).local:8780"
