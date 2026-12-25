#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Optional systemd-sleep hook: /usr/lib/systemd/system-sleep/mbp-gpu-switcher
# Preserves dGPU state across S3 suspend/resume (Apple EFI often powers dGPU back on).
set -euo pipefail

HELPER="/usr/local/sbin/mbp-gpu-helper"
FLAG="/run/macbook-sleep-dgpu-was-off"
SW="/sys/kernel/debug/vgaswitcheroo/switch"

[[ -x "$HELPER" ]] || exit 0

case "${1:-}" in
  pre)
    "$HELPER" pre-suspend >/dev/null 2>&1 || {
      if [[ -r "$SW" ]] && grep -qE '^[0-9]+:DIS: :Off:' "$SW"; then
        touch "$FLAG"
      else
        rm -f "$FLAG"
      fi
    }
    ;;
  post)
    "$HELPER" resume-apply >/dev/null 2>&1 || true
    ;;
esac
