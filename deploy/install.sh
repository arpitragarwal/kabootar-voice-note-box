#!/bin/bash
# Installs or updates the box on a Raspberry Pi, over Wi-Fi. Run it on the Mac:
#
#   deploy/install.sh NAME@kabootar.local
#   deploy/install.sh NAME@kabootar.local --new-password    if the settings password is lost
#
# Messages, people and settings already on the Pi are kept.
set -euo pipefail
cd "$(dirname "$0")/.."

pi=${1:-}
password=${2:---first-password}
case "$pi" in
    "" | -*) echo "Usage: deploy/install.sh NAME@kabootar.local [--new-password]" >&2; exit 2 ;;
esac
case "$password" in
    --first-password | --new-password) ;;
    *) echo "Unknown option $password" >&2; exit 2 ;;
esac

# Quiet hours need the Pi to be in the same time zone as home.
zone=$(readlink /etc/localtime || true)
zone=${zone##*zoneinfo/}
[[ "$zone" =~ ^[A-Za-z0-9_+/-]+$ ]] || { echo "Cannot tell this Mac's time zone." >&2; exit 1; }

echo "Copying the code to $pi"
# Only these two folders, so recordings and WhatsApp keys on the Mac are never sent.
COPYFILE_DISABLE=1 tar --no-xattrs --exclude __pycache__ --exclude .DS_Store -czf - boxd deploy |
    ssh -o ConnectTimeout=15 "$pi" 'rm -rf .kabootar-install && mkdir .kabootar-install && tar -xzf - -C .kabootar-install'
ssh -t "$pi" "sudo bash .kabootar-install/deploy/on-pi.sh '$zone' '$password'"
