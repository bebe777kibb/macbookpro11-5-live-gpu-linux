#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# audit-pii.sh - Scan repository files for accidental personal data, secrets, or local paths.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FAIL=0

check() {
  local label="$1"
  local pattern="$2"
  local matches
  matches="$(grep -rnIE \
    --exclude-dir=.git \
    --exclude=audit-pii.sh \
    "$pattern" "$REPO_ROOT" || true)"
  if [[ -n "$matches" ]]; then
    echo "[WARN] $label:"
    echo "$matches"
    FAIL=1
  fi
}

echo "==> Running PII / secret / local-path audit on ${REPO_ROOT}"

# Hardcoded local user home paths (ignore generic documentation placeholders)
HOME_HITS="$(grep -rnIE \
  --exclude-dir=.git \
  --exclude=audit-pii.sh \
  '(/home/[a-zA-Z0-9._-]+|/Users/[a-zA-Z0-9._-]+)' "$REPO_ROOT" \
  | grep -vE '/home/(user|youruser|<user>|example)' || true)"
if [[ -n "$HOME_HITS" ]]; then
  echo "[WARN] Hardcoded home path:"
  echo "$HOME_HITS"
  FAIL=1
fi

# Private tokens & SSH keys
check "Potential secret/token" '(ghp_[A-Za-z0-9]{20,}|gho_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|BEGIN (RSA|OPENSSH|EC|PGP) PRIVATE KEY)'

# Non-allowed email addresses (allow noreply, kernel copyright/mailing lists, and example domains)
EMAIL_HITS="$(grep -rnIE \
  --exclude-dir=.git \
  --exclude=audit-pii.sh \
  '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}' "$REPO_ROOT" \
  | grep -vE '(@users\.noreply\.github\.com|@canonical\.com|@meetr\.de|@wunner\.de|orlandoch\.dev@gmail\.com|@vger\.kernel\.org|@lists\.freedesktop\.org|@mbp115-live-gpu|@example\.com)' || true)"
if [[ -n "$EMAIL_HITS" ]]; then
  echo "[WARN] Unexpected email address:"
  echo "$EMAIL_HITS"
  FAIL=1
fi

# Private LAN / Tailscale IPv4 addresses
check "Private/Tailscale IPv4" '(^|[^0-9])(100\.(6[4-9]|[7-9][0-9]|1[0-1][0-9]|12[0-7])\.[0-9]{1,3}\.[0-9]{1,3}|192\.168\.[0-9]{1,3}\.[0-9]{1,3}|10\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3})([^0-9]|$)'

# Build artifacts accidentally left inside repo
ARTIFACTS="$(find "$REPO_ROOT" -not -path '*/.git/*' \( -name '*.ko' -o -name '*.o' -o -name '*.cmd' -o -name '*.mod*' -o -name '*.pyc' -o -name '__pycache__' \) || true)"
if [[ -n "$ARTIFACTS" ]]; then
  echo "[WARN] Build artifacts found:"
  echo "$ARTIFACTS"
  FAIL=1
fi

# Check current user's login name & hostname dynamically (skipped in generic CI runners)
CUR_USER="$(id -un 2>/dev/null || true)"
if [[ -n "$CUR_USER" && "$CUR_USER" != "root" && "$CUR_USER" != "runner" ]]; then
  if grep -rnIF --exclude-dir=.git --exclude=audit-pii.sh "$CUR_USER" "$REPO_ROOT" >/dev/null 2>&1; then
    echo "[WARN] Current username appeared in files:"
    grep -rnIF --exclude-dir=.git --exclude=audit-pii.sh "$CUR_USER" "$REPO_ROOT" || true
    FAIL=1
  fi
fi

CUR_HOST="$(uname -n 2>/dev/null || true)"
if [[ -n "$CUR_HOST" && "$CUR_HOST" != "localhost" && "${#CUR_HOST}" -ge 4 && ! "$CUR_HOST" =~ ^(runner|fv-az) ]]; then
  if grep -rnIF --exclude-dir=.git --exclude=audit-pii.sh "$CUR_HOST" "$REPO_ROOT" >/dev/null 2>&1; then
    echo "[WARN] Current hostname appeared in files:"
    grep -rnIF --exclude-dir=.git --exclude=audit-pii.sh "$CUR_HOST" "$REPO_ROOT" || true
    FAIL=1
  fi
fi

if [[ "$FAIL" -eq 0 ]]; then
  echo "[PASS] No PII, secrets, hardcoded user paths, or build artifacts detected."
else
  echo "[FAIL] Review items above before committing or pushing."
  exit 1
fi
