#!/bin/bash
# Keeps the Pi on the Wi-Fi access point it is using now, or lets it choose again:
#
#   sudo bash /opt/kabootar/pi-wifi.sh lock
#   sudo bash /opt/kabootar/pi-wifi.sh unlock
#
# Many homes have several access points under one name, and the router asks devices
# to move between them. The Pi was refused when it tried, and dropped off the
# network, sometimes without noticing.
#
# on-pi.sh runs this apart from the SSH session, which reconnecting can cut.
set -uo pipefail

export LC_ALL=C
want=${1:-}
bssid=802-11-wireless.bssid

wifi=$(nmcli -t -f DEVICE,TYPE device | awk -F: '$2 == "wifi" {print $1; exit}')
[ -n "$wifi" ] || { echo "Not changed: this Pi has no Wi-Fi."; exit 1; }

get() { nmcli -e no -g "$2" connection show uuid "$1"; }
access_point() { iw dev "$wifi" link | awk '/^Connected to/ {print toupper($3)}'; }

# Really on the home network: the Pi can think it is connected when it is not.
online() {
    local router
    router=$(ip -4 route show default dev "$wifi" | awk '{print $3; exit}')
    [ -n "$router" ] && ping -c 3 -W 2 -I "$wifi" "$router" >/dev/null 2>&1
}

reconnect() { nmcli --wait 45 connection up uuid "$1" ifname "$wifi" >/dev/null 2>&1 && online; }

# Not saved, so restarting the Pi undoes it too.
try() { nmcli connection modify --temporary uuid "$profile" $bssid "$1" && reconnect "$profile"; }

lock() {
    profile=$(nmcli -e no -g GENERAL.CON-UUID device show "$wifi")
    here=$(access_point)
    [ -n "$profile" ] && [ -n "$here" ] || { echo "Not changed: the Pi is not on Wi-Fi."; exit 1; }
    before=$(get "$profile" $bssid)
    [ "$before" != "$here" ] || { echo "Already kept on access point $here."; exit 0; }
    # Otherwise it could not reconnect without someone at its screen.
    [[ "$(get "$profile" 802-11-wireless-security.psk-flags)" == 0* ]] ||
        { echo "Not changed: the Wi-Fi password is not saved for the whole Pi."; exit 1; }
    online || { echo "Not changed: the router is not answering, so there is no way to tell if it worked."; exit 1; }

    for _ in 1 2 3; do
        if try "$here" && [ "$(access_point)" = "$here" ]; then
            nmcli connection modify uuid "$profile" $bssid "$here" && [ "$(get "$profile" $bssid)" = "$here" ] ||
                { echo "Kept on access point $here, but only until the Pi restarts: it could not be saved."; exit 1; }
            echo "Kept on access point $here."
            exit 0
        fi
        sleep 5
    done

    until try "$before"; do
        [ $SECONDS -lt 900 ] || { echo "The Pi could not reconnect. Restart it: nothing was saved."; exit 1; }
        sleep 10
    done
    echo "Not changed: the Pi could not reconnect that way, so it is back to how it was."
    exit 1
}

# Works with no Wi-Fi too, for when that access point is gone.
unlock() {
    local profile found=
    for profile in $(nmcli -t -f UUID,TYPE connection show | awk -F: '$2 == "802-11-wireless" {print $1}'); do
        [ -n "$(get "$profile" $bssid)" ] || continue
        nmcli connection modify uuid "$profile" $bssid "" || { echo "Not changed: it could not be saved."; exit 1; }
        found=$profile
    done
    [ -n "$found" ] || { echo "The Pi already chooses its own access point."; exit 0; }
    for _ in 1 2 3; do
        reconnect "$found" && { echo "The Pi chooses its own access point again, now $(access_point)."; exit 0; }
        sleep 5
    done
    echo "The Pi may choose its own access point again, but is not connected yet."
    exit 1
}

case "$want" in
    lock | unlock) "$want" ;;
    *) echo "Usage: pi-wifi.sh lock|unlock" >&2; exit 2 ;;
esac
