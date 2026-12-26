#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# rollback.sh - Remove gpu-switcher root files and restore backed-up configs.
# Pass --remove-user to also disable/remove user daemon, launcher, and extension.
set -euo pipefail

BACKUP_DIR="/var/backups/mbp-gpu-switcher-latest"
REMOVE_USER=0
EXT_UUID="gpu-switcher@mbp115-live-gpu"

for arg in "$@"; do
  case "$arg" in
    --remove-user) REMOVE_USER=1 ;;
    *)
      if [[ -d "$arg" ]]; then
        BACKUP_DIR="$arg"
      else
        echo "Usage: sudo bash $0 [--remove-user] [backup_dir]" >&2
        exit 2
      fi
      ;;
  esac
done

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run with sudo: sudo bash $0 $*" >&2
  exit 1
fi

echo "==> Removing helper, fan controller, CLI, units, and Polkit files"
systemctl disable macbook-dgpu-off.service >/dev/null 2>&1 || true
systemctl disable --now mbp-fan-ctl.service >/dev/null 2>&1 || true
rm -f /usr/local/sbin/mbp-gpu-helper \
      /usr/local/sbin/mbp-fan-ctl \
      /usr/local/bin/dgpu \
      /usr/share/polkit-1/actions/org.mbp.gpu-switcher.policy \
      /etc/polkit-1/rules.d/50-mbp-gpu-switcher.rules \
      /etc/systemd/system/macbook-dgpu-off.service \
      /etc/systemd/system/mbp-fan-ctl.service \
      /usr/lib/systemd/system-sleep/mbp-gpu-switcher
rm -rf /run/mbp-gpu

if [[ -d "$BACKUP_DIR" ]]; then
  echo "==> Restoring backed-up files from ${BACKUP_DIR}"
  for rel in \
    etc/systemd/system/macbook-dgpu-off.service \
    etc/systemd/system/mbp-fan-ctl.service \
    usr/lib/systemd/system-sleep/mbp-gpu-switcher \
    usr/local/sbin/mbp-gpu-helper \
    usr/local/sbin/mbp-fan-ctl \
    usr/local/bin/dgpu \
    usr/share/polkit-1/actions/org.mbp.gpu-switcher.policy \
    etc/polkit-1/rules.d/50-mbp-gpu-switcher.rules; do
    if [[ -f "${BACKUP_DIR}/${rel}" ]]; then
      cp -a "${BACKUP_DIR}/${rel}" "/${rel}"
      echo "    restored /${rel}"
    fi
  done
  if [[ -f "${BACKUP_DIR}/mbpfan.was-enabled" ]]; then
    systemctl enable --now mbpfan.service >/dev/null 2>&1 || true
    echo "    re-enabled mbpfan.service"
  fi
fi

if [[ "$REMOVE_USER" -eq 1 && -n "${SUDO_USER:-}" && "$SUDO_USER" != "root" ]]; then
  TARGET_USER="$SUDO_USER"
  TARGET_UID="$(id -u "$TARGET_USER")"
  TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
  if [[ -S "/run/user/${TARGET_UID}/bus" ]]; then
    su -s /bin/bash "$TARGET_USER" -c \
      "XDG_RUNTIME_DIR=/run/user/${TARGET_UID} DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/${TARGET_UID}/bus systemctl --user disable --now mbp-gpu-sync.service" \
      2>/dev/null || true
  fi
  rm -f "${TARGET_HOME}/.local/bin/mbp-gpu-sync" \
        "${TARGET_HOME}/.local/bin/gpu-run" \
        "${TARGET_HOME}/.config/systemd/user/mbp-gpu-sync.service"
  rm -rf "${TARGET_HOME}/.local/share/gnome-shell/extensions/${EXT_UUID}"
  echo "==> Removed user files for ${TARGET_USER} (kept ~/.config/mbp-gpu-switcher/config.json)"
fi

systemctl daemon-reload
echo "==> Rollback complete."
