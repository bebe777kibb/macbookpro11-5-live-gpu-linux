#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# install.sh - Unified portable installer for the dual-GPU switcher stack.
#
# Usage:
#   sudo bash gpu-switcher/install.sh [--with-sleep-hook] [--with-fan-ctl] [--root-only]
#
# Installs:
#   User (~/.local/bin, ~/.config, GNOME extension) for $SUDO_USER (unless --root-only)
#   Root (/usr/local/sbin/mbp-gpu-helper, /usr/local/bin/dgpu, Polkit rule/policy,
#         macbook-dgpu-off.service, optional systemd-sleep hook, optional mbp-fan-ctl)
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EXT_UUID="gpu-switcher@mbp115-live-gpu"
WITH_SLEEP_HOOK=0
WITH_FAN_CTL=0
ROOT_ONLY=0

for arg in "$@"; do
  case "$arg" in
    --with-sleep-hook) WITH_SLEEP_HOOK=1 ;;
    --with-fan-ctl) WITH_FAN_CTL=1 ;;
    --root-only) ROOT_ONLY=1 ;;
    -h|--help)
      sed -n '2,12p' "$0"
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run with sudo: sudo bash $0 $*" >&2
  exit 1
fi

TARGET_USER="${SUDO_USER:-}"
if [[ -z "$TARGET_USER" || "$TARGET_USER" == "root" ]]; then
  echo "ERROR: Run via sudo from your desktop user account (SUDO_USER must be non-root)." >&2
  exit 1
fi
if ! [[ "$TARGET_USER" =~ ^[a-z_][a-z0-9_-]*$ ]]; then
  echo "ERROR: Unsafe username format: $TARGET_USER" >&2
  exit 1
fi

USER_ENTRY="$(getent passwd "$TARGET_USER" || true)"
if [[ -z "$USER_ENTRY" ]]; then
  echo "ERROR: User not found: $TARGET_USER" >&2
  exit 1
fi
TARGET_UID="$(echo "$USER_ENTRY" | cut -d: -f3)"
TARGET_GID="$(echo "$USER_ENTRY" | cut -d: -f4)"
TARGET_HOME="$(echo "$USER_ENTRY" | cut -d: -f6)"

TS="$(date +%Y%m%d-%H%M%S)"
BACKUP_DIR="/var/backups/mbp-gpu-switcher-${TS}"

echo "==> Backing up existing root files to ${BACKUP_DIR}"
mkdir -p "${BACKUP_DIR}"
for f in \
  /etc/systemd/system/macbook-dgpu-off.service \
  /etc/systemd/system/mbp-fan-ctl.service \
  /usr/lib/systemd/system-sleep/mbp-gpu-switcher \
  /usr/local/sbin/mbp-gpu-helper \
  /usr/local/sbin/mbp-fan-ctl \
  /usr/local/bin/dgpu \
  /usr/share/polkit-1/actions/org.mbp.gpu-switcher.policy \
  /etc/polkit-1/rules.d/50-mbp-gpu-switcher.rules; do
  if [[ -f "$f" ]]; then
    cp -a --parents "$f" "${BACKUP_DIR}/"
  fi
done
ln -sfn "${BACKUP_DIR}" /var/backups/mbp-gpu-switcher-latest

if [[ "$ROOT_ONLY" -eq 0 ]]; then
  echo "==> Installing user components for ${TARGET_USER} (${TARGET_HOME})"
  install -d -o "$TARGET_UID" -g "$TARGET_GID" -m 0755 \
    "${TARGET_HOME}/.local/bin" \
    "${TARGET_HOME}/.local/share/gpu-switcher" \
    "${TARGET_HOME}/.config/systemd/user" \
    "${TARGET_HOME}/.config/mbp-gpu-switcher" \
    "${TARGET_HOME}/.local/share/gnome-shell/extensions"

  install -o "$TARGET_UID" -g "$TARGET_GID" -m 0755 \
    "${SRC_DIR}/bin/mbp-gpu-sync" "${TARGET_HOME}/.local/bin/mbp-gpu-sync"
  install -o "$TARGET_UID" -g "$TARGET_GID" -m 0755 \
    "${SRC_DIR}/bin/gpu-run" "${TARGET_HOME}/.local/bin/gpu-run"
  install -o "$TARGET_UID" -g "$TARGET_GID" -m 0644 \
    "${SRC_DIR}/helper/mbp-gpu-sync.service" "${TARGET_HOME}/.config/systemd/user/mbp-gpu-sync.service"
  install -o "$TARGET_UID" -g "$TARGET_GID" -m 0755 \
    "${SRC_DIR}/install.sh" "${TARGET_HOME}/.local/share/gpu-switcher/install.sh"
  install -o "$TARGET_UID" -g "$TARGET_GID" -m 0755 \
    "${SRC_DIR}/rollback.sh" "${TARGET_HOME}/.local/share/gpu-switcher/rollback.sh"

  if [[ ! -f "${TARGET_HOME}/.config/mbp-gpu-switcher/config.json" ]]; then
    install -o "$TARGET_UID" -g "$TARGET_GID" -m 0644 \
      "${SRC_DIR}/config.example.json" "${TARGET_HOME}/.config/mbp-gpu-switcher/config.json"
  fi

  EXT_DST="${TARGET_HOME}/.local/share/gnome-shell/extensions/${EXT_UUID}"
  rm -rf "$EXT_DST"
  cp -a "${SRC_DIR}/gnome-extension/${EXT_UUID}" "$EXT_DST"
  chown -R "${TARGET_UID}:${TARGET_GID}" "$EXT_DST"
fi

echo "==> Installing /usr/local/sbin/mbp-gpu-helper and /usr/local/bin/dgpu"
install -o root -g root -m 0755 "${SRC_DIR}/helper/mbp-gpu-helper" /usr/local/sbin/mbp-gpu-helper
install -o root -g root -m 0755 "${SRC_DIR}/bin/dgpu" /usr/local/bin/dgpu

echo "==> Installing Polkit policy & rule for user '${TARGET_USER}'"
install -o root -g root -m 0644 \
  "${SRC_DIR}/helper/org.mbp.gpu-switcher.policy" \
  /usr/share/polkit-1/actions/org.mbp.gpu-switcher.policy
sed "s/@TARGET_USER@/${TARGET_USER}/g" "${SRC_DIR}/helper/50-mbp-gpu-switcher.rules.in" \
  > /etc/polkit-1/rules.d/50-mbp-gpu-switcher.rules
chown root:root /etc/polkit-1/rules.d/50-mbp-gpu-switcher.rules
chmod 0644 /etc/polkit-1/rules.d/50-mbp-gpu-switcher.rules

echo "==> Persisting initial mode (auto) if unset"
mkdir -p /var/lib/mbp-gpu /run/mbp-gpu
chmod 0755 /var/lib/mbp-gpu /run/mbp-gpu
[[ -f /var/lib/mbp-gpu/mode ]] || { echo "auto" > /var/lib/mbp-gpu/mode; chmod 0644 /var/lib/mbp-gpu/mode; }
[[ -f /var/lib/mbp-gpu/dpm_policy ]] || { echo "auto" > /var/lib/mbp-gpu/dpm_policy; chmod 0644 /var/lib/mbp-gpu/dpm_policy; }

echo "==> Installing boot unit /etc/systemd/system/macbook-dgpu-off.service"
install -o root -g root -m 0644 \
  "${SRC_DIR}/helper/macbook-dgpu-off.service" \
  /etc/systemd/system/macbook-dgpu-off.service

if [[ "$WITH_SLEEP_HOOK" -eq 1 ]]; then
  echo "==> Installing optional suspend/resume hook /usr/lib/systemd/system-sleep/mbp-gpu-switcher"
  mkdir -p /usr/lib/systemd/system-sleep
  install -o root -g root -m 0755 \
    "${SRC_DIR}/helper/mbp-gpu-sleep-hook.sh" \
    /usr/lib/systemd/system-sleep/mbp-gpu-switcher
fi

if [[ "$WITH_FAN_CTL" -eq 1 ]]; then
  echo "==> Installing optional GPU+VRM+CPU fan controller (mbp-fan-ctl.service)"
  if systemctl is-enabled mbpfan.service >/dev/null 2>&1; then
    touch "${BACKUP_DIR}/mbpfan.was-enabled"
  fi
  systemctl disable --now mbpfan.service >/dev/null 2>&1 || true
  install -o root -g root -m 0755 \
    "${SRC_DIR}/fan-ctl/mbp-fan-ctl" /usr/local/sbin/mbp-fan-ctl
  install -o root -g root -m 0644 \
    "${SRC_DIR}/fan-ctl/mbp-fan-ctl.service" /etc/systemd/system/mbp-fan-ctl.service
fi

systemctl daemon-reload
systemctl enable macbook-dgpu-off.service >/dev/null 2>&1 || true
if [[ "$WITH_FAN_CTL" -eq 1 ]]; then
  systemctl enable --now mbp-fan-ctl.service >/dev/null 2>&1 || true
fi

echo "==> Initializing live helper state"
/usr/local/sbin/mbp-gpu-helper status

if [[ -S "/run/user/${TARGET_UID}/bus" ]]; then
  echo "==> Enabling & restarting user mbp-gpu-sync.service"
  su -s /bin/bash "$TARGET_USER" -c \
    "XDG_RUNTIME_DIR=/run/user/${TARGET_UID} DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/${TARGET_UID}/bus systemctl --user daemon-reload && XDG_RUNTIME_DIR=/run/user/${TARGET_UID} DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/${TARGET_UID}/bus systemctl --user enable --now mbp-gpu-sync.service && XDG_RUNTIME_DIR=/run/user/${TARGET_UID} DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/${TARGET_UID}/bus systemctl --user restart mbp-gpu-sync.service" \
    2>/dev/null || true
fi

echo ""
echo "==> Done! Backup saved at ${BACKUP_DIR}"
echo "    On GNOME Wayland, log out & back in once, then run:"
echo "      gnome-extensions enable ${EXT_UUID}"
echo "    Rollback anytime with:"
echo "      sudo bash ${SRC_DIR}/rollback.sh"
