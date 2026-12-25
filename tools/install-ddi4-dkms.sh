#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# install-ddi4-dkms.sh - Install mbp115-ddi4 DKMS module (MacBookPro11,5 DDI_A_4_LANES fix)
set -euo pipefail

PKG="mbp115-ddi4"
VER="1.0"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC_DIR="${REPO_ROOT}/dkms/${PKG}"
DST_DIR="/usr/src/${PKG}-${VER}"
KVER="$(uname -r)"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run with sudo: sudo bash $0" >&2
  exit 1
fi

echo "==> Copying ${PKG} source to ${DST_DIR}"
rm -rf "${DST_DIR}"
mkdir -p "${DST_DIR}"
cp -a "${SRC_DIR}/mbp115_ddi4.c" "${SRC_DIR}/Makefile" "${SRC_DIR}/dkms.conf" "${DST_DIR}/"
chown -R root:root "${DST_DIR}"

echo "==> Building & installing via DKMS (${PKG}/${VER}) for kernel ${KVER}"
if dkms status "${PKG}/${VER}" 2>/dev/null | grep -q "${PKG}"; then
  dkms remove "${PKG}/${VER}" -k "${KVER}" || true
fi
dkms add -m "${PKG}" -v "${VER}" 2>/dev/null || true
dkms build -m "${PKG}" -v "${VER}" -k "${KVER}"
dkms install -m "${PKG}" -v "${VER}" -k "${KVER}" --force

echo ""
echo "==> Done! Ensure early load order before i915:"
echo "    /etc/modprobe.d/mbp115-gpu.conf:"
echo "      softdep i915 pre: apple-gmux mbp115_ddi4"
echo "    And add apple-gmux, mbp115_ddi4, and i915 to your initramfs modules,"
echo "    then rebuild initramfs (e.g. mkinitcpio / dracut / update-initramfs)."
