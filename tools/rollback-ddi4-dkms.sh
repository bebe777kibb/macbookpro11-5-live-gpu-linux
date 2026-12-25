#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# rollback-ddi4-dkms.sh - Remove mbp115-ddi4 DKMS module
set -euo pipefail

PKG="mbp115-ddi4"
VER="1.0"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run with sudo: sudo bash $0" >&2
  exit 1
fi

dkms remove "${PKG}/${VER}" --all || true
rm -rf "/usr/src/${PKG}-${VER}"
echo "==> Removed ${PKG}/${VER}. Remember to remove mbp115_ddi4 from initramfs/modprobe.d if configured."
