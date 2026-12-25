#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# rollback-gmux-dkms.sh - Remove patched apple-gmux DKMS override and restore stock module
set -euo pipefail

PKG="apple-gmux-mbp115"
VER="1.0"
KVER="$(uname -r)"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run with sudo: sudo bash $0" >&2
  exit 1
fi

echo "==> Removing ${PKG}/${VER} from DKMS"
dkms remove "${PKG}/${VER}" --all || true
rm -rf "/usr/src/${PKG}-${VER}"

echo "==> Rebuilding initramfs with stock apple-gmux"
if command -v mkinitcpio >/dev/null 2>&1; then
  if [[ -f /etc/mkinitcpio.d/linux-cachyos.preset && "$KVER" == *cachyos* && "$KVER" != *lts* ]]; then
    mkinitcpio -p linux-cachyos
  elif [[ -f /etc/mkinitcpio.d/linux.preset && "$KVER" != *lts* && "$KVER" != *zen* ]]; then
    mkinitcpio -p linux
  else
    echo "    Run: sudo mkinitcpio -p <your-preset> (or sudo mkinitcpio -P)"
  fi
elif command -v dracut >/dev/null 2>&1; then
  dracut -f --kver "${KVER}"
elif command -v update-initramfs >/dev/null 2>&1; then
  update-initramfs -u -k "${KVER}"
fi

echo "==> Verifying stock module resolution"
modinfo apple-gmux | grep -E '^(filename|vermagic|parm):' || true
echo "==> Rollback complete. Reboot to load stock apple-gmux."
