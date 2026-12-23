#!/bin/bash
# Installs or updates the box on a Raspberry Pi, over Wi-Fi. Run it on the Mac:
#
#   deploy/install.sh NAME@kabootar.local
#   deploy/install.sh NAME@kabootar.local --new-password    if the settings password is lost
#   deploy/install.sh NAME@kabootar.local --earbuds         temporary: use the sound of the Pi's desktop,
#                                                           such as Bluetooth, until the next plain install
#   deploy/install.sh NAME@kabootar.local --lock-wifi       keep the Pi on the access point it is using now,
#                                                           if it drops off when the router moves it to another
#   deploy/install.sh NAME@kabootar.local --unlock-wifi     let it choose again
#
# Messages, people and settings already on the Pi are kept.
set -euo pipefail
cd "$(dirname "$0")/.."

pi=${1:-}
case "$pi" in
    "" | -*) echo "Usage: deploy/install.sh NAME@kabootar.local [--new-password] [--earbuds] [--lock-wifi | --unlock-wifi]" >&2; exit 2 ;;
esac
shift
password=--first-password
sound=usb
wifi=leave
for option in "$@"; do
    case "$option" in
        --new-password) password=$option ;;
        --earbuds) sound=earbuds ;;
        --lock-wifi) wifi=lock ;;
        --unlock-wifi) wifi=unlock ;;
        *) echo "Unknown option $option" >&2; exit 2 ;;
    esac
done

# Quiet hours need the Pi to be in the same time zone as home.
zone=$(readlink /etc/localtime || true)
zone=${zone##*zoneinfo/}
[[ "$zone" =~ ^[A-Za-z0-9_+/-]+$ ]] || { echo "Cannot tell this Mac's time zone." >&2; exit 1; }

echo "Copying the code to $pi"
# Only these two folders, so recordings and WhatsApp keys on the Mac are never sent.
COPYFILE_DISABLE=1 tar --no-xattrs --exclude __pycache__ --exclude .DS_Store -czf - boxd deploy |
    ssh -o ConnectTimeout=15 "$pi" 'rm -rf .kabootar-install && mkdir .kabootar-install && tar -xzf - -C .kabootar-install'
ssh -t "$pi" "sudo bash .kabootar-install/deploy/on-pi.sh '$zone' '$password' '$sound' '$wifi'"
