#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# install-gmux-dkms.sh - Install patched apple-gmux DKMS module (portable initramfs rebuild)
set -euo pipefail

PKG="apple-gmux-mbp115"
VER="2.2.1"
OLD_VERS=("2.2.0" "2.1.1" "2.1" "2.0" "1.0")
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC_DIR="${REPO_ROOT}/dkms/${PKG}"
DST_DIR="/usr/src/${PKG}-${VER}"
KVER="$(uname -r)"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run with sudo: sudo bash $0" >&2
  exit 1
fi

if [[ ! -d "/lib/modules/${KVER}/build" ]]; then
  echo "ERROR: Kernel headers not found for ${KVER} (/lib/modules/${KVER}/build)." >&2
  echo "Install your distro's kernel headers package first (e.g. linux-cachyos-headers / linux-headers / kernel-devel)." >&2
  exit 1
fi

echo "==> WARNING: dkms/${PKG}/apple-gmux.c is based on Linux 7.4 apple-gmux.c."
echo "    On significantly older/newer kernels, inspect patches/0001-*.patch and test with a fallback kernel in your bootloader."
echo "==> Copying patched apple-gmux source to ${DST_DIR}"
rm -rf "${DST_DIR}"
mkdir -p "${DST_DIR}"
cp -a "${SRC_DIR}/apple-gmux.c" "${SRC_DIR}/Makefile" "${SRC_DIR}/dkms.conf" "${SRC_DIR}/gen-si-dpm-offsets.sh" "${DST_DIR}/"
chown -R root:root "${DST_DIR}"

echo "==> Building & installing via DKMS (${PKG}/${VER}) for kernel ${KVER}"
for old_ver in "${OLD_VERS[@]}"; do
  if dkms status "${PKG}/${old_ver}" 2>/dev/null | grep -q "${PKG}"; then
    echo "==> Removing legacy ${PKG}/${old_ver} before upgrading to ${VER}"
    dkms remove "${PKG}/${old_ver}" --all || true
    rm -rf "/usr/src/${PKG}-${old_ver}"
  fi
done
if dkms status "${PKG}/${VER}" 2>/dev/null | grep -q "${PKG}"; then
  dkms remove "${PKG}/${VER}" -k "${KVER}" || true
fi
dkms add -m "${PKG}" -v "${VER}" 2>/dev/null || true
dkms build -m "${PKG}" -v "${VER}" -k "${KVER}"
dkms install -m "${PKG}" -v "${VER}" -k "${KVER}" --force

echo "==> Rebuilding initramfs (apple-gmux may load early in initrd)"
if command -v mkinitcpio >/dev/null 2>&1; then
  # Rebuild matching preset if present, otherwise warn rather than blindly overwriting LTS fallback
  PRESET=""
  for p in /etc/mkinitcpio.d/*.preset; do
    [[ -f "$p" ]] || continue
    if grep -q "${KVER}" "$p" 2>/dev/null; then
      PRESET="$(basename "$p" .preset)"
      break
    fi
  done
  if [[ -n "$PRESET" ]]; then
    mkinitcpio -p "$PRESET"
  elif [[ -f /etc/mkinitcpio.d/linux-cachyos.preset && "$KVER" == *cachyos* && "$KVER" != *lts* ]]; then
    mkinitcpio -p linux-cachyos
  elif [[ -f /etc/mkinitcpio.d/linux.preset && "$KVER" != *lts* && "$KVER" != *zen* ]]; then
    mkinitcpio -p linux
  else
    echo "    Note: could not auto-match mkinitcpio preset for ${KVER}."
    echo "    Run: sudo mkinitcpio -p <your-preset>  (or sudo mkinitcpio -P)"
  fi
elif command -v dracut >/dev/null 2>&1; then
  dracut -f --kver "${KVER}"
elif command -v update-initramfs >/dev/null 2>&1; then
  update-initramfs -u -k "${KVER}"
else
  echo "    Note: no known initramfs generator found (mkinitcpio/dracut/update-initramfs). Rebuild manually if apple-gmux is in initramfs."
fi

echo "==> Verifying module resolution & parameters"
modinfo apple-gmux | grep -E '^(filename|vermagic|parm):' || true

echo ""
echo "==> Done! Keep a fallback kernel in your bootloader menu, reboot, and verify:"
echo "    cat /sys/bus/pci/devices/0000:01:00.0/power_state /sys/bus/pci/devices/0000:01:00.0/power/runtime_status"
echo "    dmesg | grep -E 'gmux-(wait|runpm|hotplug)' | tail -n 10"
echo "Rollback anytime with:"
echo "    sudo bash ${REPO_ROOT}/tools/rollback-gmux-dkms.sh"
