#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# probe-gmux-power.sh - Universal SAFE hardware probe for apple_gmux power-on & PCIe link timing.
#
# Does NOT touch:
#   - snd_hda_intel/unbind  (ZERO D-state hang risk!)
#   - amdgpu/nouveau unbind (ZERO hang risk!)
#   - vgaswitcheroo/switch  (ZERO atombios 20s hang / sdma1 reset storm!)
#
# Auto-detects the discrete (non-Intel) GPU PCI BDF, its audio sibling function,
# and its upstream PCIe root port bridge. Uses apple_gmux debugfs port 0x50
# (GMUX_PORT_DISCRETE_POWER) to measure how many ms the PCIe link and GPU config
# space take to become ready after power-on.
#
# Usage:
#   sudo bash tools/probe-gmux-power.sh [--report] [--retrain] [--power-off-after]
#
# Privacy: --report prints an anonymized Markdown block (NO serial, UUID, hostname,
# username, IP, or MAC address) ready to paste into a GitHub hardware-report Issue.

set -euo pipefail

REPORT=0
RETRAIN=0
OFF_AFTER=0
for arg in "$@"; do
  case "$arg" in
    --report) REPORT=1 ;;
    --retrain) RETRAIN=1 ;;
    --power-off-after) OFF_AFTER=1 ;;
    -h|--help)
      sed -n '2,20p' "$0"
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

GMUX_PORT="/sys/kernel/debug/apple_gmux/selected_port"
GMUX_DATA="/sys/kernel/debug/apple_gmux/selected_port_data"
SW="/sys/kernel/debug/vgaswitcheroo/switch"

if [[ ! -w "$GMUX_PORT" || ! -w "$GMUX_DATA" ]]; then
  echo "ERROR: apple_gmux debugfs not available ($GMUX_PORT)." >&2
  echo "Make sure debugfs is mounted and the apple_gmux kernel module is loaded." >&2
  exit 1
fi

# Auto-detect discrete (non-Intel) display controller PCI BDF
GPU=""
for dev in /sys/bus/pci/devices/*; do
  [[ -r "$dev/class" && -r "$dev/vendor" ]] || continue
  cls="$(tr '[:upper:]' '[:lower:]' < "$dev/class")"
  ven="$(tr '[:upper:]' '[:lower:]' < "$dev/vendor")"
  if [[ "$cls" == 0x0300* || "$cls" == 0x0302* ]] && [[ "$ven" != "0x8086" ]]; then
    GPU="$(basename "$dev")"
    break
  fi
done
if [[ -z "$GPU" ]]; then
  echo "ERROR: Could not auto-detect discrete GPU PCI device." >&2
  exit 1
fi

# Auto-detect upstream PCIe bridge and sibling audio function
BR=""
if [[ -L "/sys/bus/pci/devices/$GPU" ]]; then
  parent_dir="$(dirname "$(readlink -f "/sys/bus/pci/devices/$GPU")")"
  parent_name="$(basename "$parent_dir")"
  if [[ "$parent_name" =~ ^[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]$ ]]; then
    BR="$parent_name"
  fi
fi

BASE_BDF="${GPU%.*}"
AUD=""
for fn in 1 2 3; do
  cand="/sys/bus/pci/devices/${BASE_BDF}.${fn}"
  if [[ -r "$cand/class" ]]; then
    acls="$(tr '[:upper:]' '[:lower:]' < "$cand/class")"
    if [[ "$acls" == 0x0403* ]]; then
      AUD="${BASE_BDF}.${fn}"
      break
    fi
  fi
done

EXPECTED_VENDOR="$(tr '[:upper:]' '[:lower:]' < "/sys/bus/pci/devices/$GPU/vendor" | sed 's/^0x//')"
EXPECTED_DEVICE="$(tr '[:upper:]' '[:lower:]' < "/sys/bus/pci/devices/$GPU/device" | sed 's/^0x//')"
EXPECTED_DRIVER="$(basename "$(readlink -f "/sys/bus/pci/devices/$GPU/driver" 2>/dev/null || echo none)")"
DMI_PRODUCT="$(cat /sys/class/dmi/id/product_name 2>/dev/null || echo unknown)"
BIOS_VER="$(cat /sys/class/dmi/id/bios_version 2>/dev/null || echo unknown)"
KERNEL_VER="$(uname -r)"
DISTRO="$(grep -m1 '^PRETTY_NAME=' /etc/os-release 2>/dev/null | cut -d= -f2- | tr -d '"' || echo unknown)"
GMUX_INFO="$(dmesg 2>/dev/null | grep -m1 'Found gmux version' | sed 's/^\[[^]]*\] //' || echo unknown)"

read_gmux_u8() {
  local port="$1"
  echo "$port" > "$GMUX_PORT"
  od -An -tx1 -N1 "$GMUX_DATA" | tr -d ' \n'
}

write_gmux_u8() {
  local port="$1" val="$2"
  echo "$port" > "$GMUX_PORT"
  printf "\\x$(printf '%02x' "$val")" > "$GMUX_DATA"
}

is_valid_pci_id() {
  local val="${1,,}"
  [[ "$val" =~ ^[0-9a-f]{8}$ && "$val" != "ffffffff" && "$val" != "00000000" ]]
}

read_lnksta() {
  if [[ -n "$BR" ]]; then
    setpci -s "$BR" CAP_EXP+12.w 2>/dev/null || echo err
  else
    echo n/a
  fi
}

dump_pci() {
  local label="$1"
  local lnksta vid_did aud_vid="absent" dllla="?"
  lnksta="$(read_lnksta)"
  vid_did="$(setpci -s "$GPU" 0.l 2>/dev/null || echo err)"
  [[ -n "$AUD" ]] && aud_vid="$(setpci -s "$AUD" 0.l 2>/dev/null || echo err)"
  if [[ "$lnksta" =~ ^[0-9a-fA-F]+$ ]]; then
    if (( (0x$lnksta & 0x2000) != 0 )); then dllla=1; else dllla=0; fi
  fi
  printf "[%-16s] gmux(0x50)=0x%s  lnksta=0x%s(DLLLA=%s)  gpu=%s  aud=%s\n" \
    "$label" "$(read_gmux_u8 80)" "$lnksta" "$dllla" "$vid_did" "$aud_vid"
}

OUT_LOG=""
emit() {
  echo "$*"
  OUT_LOG+="$*"$'\n'
}

emit "=== Hardware Context (anonymized) ==="
emit "DMI Product : $DMI_PRODUCT"
emit "BIOS        : $BIOS_VER"
emit "Kernel      : $KERNEL_VER"
emit "Distro      : $DISTRO"
emit "gmux        : $GMUX_INFO"
emit "Bridge      : ${BR:-none}"
emit "dGPU        : $GPU (sysfs ${EXPECTED_VENDOR}:${EXPECTED_DEVICE}, driver=${EXPECTED_DRIVER})"
emit "dGPU Audio  : ${AUD:-none}"
emit ""
emit "=== vgaswitcheroo ==="
SW_TEXT="$(cat "$SW" 2>&1 || true)"
emit "$SW_TEXT"
emit "=== gmux registers (read-only) ==="
emit "  port 0x11 (GET_DISPLAY)  = 0x$(read_gmux_u8 17)"
emit "  port 0x41 (GET_EXTERNAL) = 0x$(read_gmux_u8 65)"
emit "  port 0x50 (DISCRETE_PWR) = 0x$(read_gmux_u8 80)"
emit "  port 0x16 (INT_STATUS)   = 0x$(read_gmux_u8 22)"
emit "  port 0x14 (INT_ENABLE)   = 0x$(read_gmux_u8 20)"
emit ""
emit "=== Baseline ==="
emit "$(dump_pci "BEFORE")"

INITIAL_PWR="0x$(read_gmux_u8 80)"
INITIAL_VID="$(setpci -s "$GPU" 0.l 2>/dev/null || echo err)"
SKIP_CYCLE=0
if [[ "$INITIAL_PWR" == "0x03" ]] && is_valid_pci_id "$INITIAL_VID"; then
  emit ""
  emit "NOTE: dGPU is already powered ON (gmux(0x50)=0x03, gpu=$INITIAL_VID)."
  emit "      Skipping 0x01 write so we do NOT unexpectedly drop power."
  SKIP_CYCLE=1
fi

found=0
ready_ms="n/a"
final_gpu="$INITIAL_VID"
final_aud="absent"
[[ -n "$AUD" ]] && final_aud="$(setpci -s "$AUD" 0.l 2>/dev/null || echo err)"

if [[ "$SKIP_CYCLE" -eq 0 ]]; then
  emit ""
  emit "=== Writing gmux port 0x50: 0x01 -> 0x03 (NO vgaswitcheroo / NO driver bind) ==="
  write_gmux_u8 80 1
  sleep 0.02
  emit "$(dump_pci "AFTER 0x01")"
  write_gmux_u8 80 3

  t0=$(date +%s%3N)
  last_sig=""
  for i in $(seq 1 80); do
    lnksta="$(read_lnksta)"
    vid_did="$(setpci -s "$GPU" 0.l 2>/dev/null || echo err)"
    aud_vid="ok"
    [[ -n "$AUD" ]] && aud_vid="$(setpci -s "$AUD" 0.l 2>/dev/null || echo err)"
    dllla="?"
    if [[ "$lnksta" =~ ^[0-9a-fA-F]+$ ]]; then
      if (( (0x$lnksta & 0x2000) != 0 )); then dllla=1; else dllla=0; fi
    fi
    sig="${lnksta}:${vid_did}:${aud_vid}"
    if [[ "$sig" != "$last_sig" ]]; then
      now=$(date +%s%3N)
      emit "$(printf "  +%4dms (iter %2d): gmux(0x50)=0x%s  lnksta=0x%s(DLLLA=%s)  gpu=%s  aud=%s" \
        "$((now - t0))" "$i" "$(read_gmux_u8 80)" "$lnksta" "$dllla" "$vid_did" "$aud_vid")"
      last_sig="$sig"
    fi
    if is_valid_pci_id "$vid_did" && { [[ -z "$AUD" ]] || is_valid_pci_id "$aud_vid"; }; then
      now=$(date +%s%3N)
      ready_ms="$((now - t0))"
      final_gpu="$vid_did"
      final_aud="$aud_vid"
      found=1
      break
    fi
    sleep 0.025
  done

  if [[ "$found" -eq 0 && "$RETRAIN" -eq 1 && -n "$BR" ]]; then
    emit ""
    emit "=== Pulsing PCIe Retrain Link (LNKCTL bit 5) on $BR ==="
    lnkctl="$(setpci -s "$BR" CAP_EXP+10.w)"
    new_ctl="$(printf '%04x' $(( 0x$lnkctl | 0x0020 )))"
    emit "  LNKCTL 0x$lnkctl -> 0x$new_ctl"
    setpci -s "$BR" CAP_EXP+10.w="$new_ctl"
    for i in $(seq 1 60); do
      lnksta="$(read_lnksta)"
      vid_did="$(setpci -s "$GPU" 0.l 2>/dev/null || echo err)"
      aud_vid="ok"
      [[ -n "$AUD" ]] && aud_vid="$(setpci -s "$AUD" 0.l 2>/dev/null || echo err)"
      dllla="?"
      if [[ "$lnksta" =~ ^[0-9a-fA-F]+$ ]]; then
        if (( (0x$lnksta & 0x2000) != 0 )); then dllla=1; else dllla=0; fi
      fi
      sig="${lnksta}:${vid_did}:${aud_vid}"
      if [[ "$sig" != "$last_sig" ]]; then
        now=$(date +%s%3N)
        emit "$(printf "  +%4dms (retrain %2d): lnksta=0x%s(DLLLA=%s)  gpu=%s  aud=%s" \
          "$((now - t0))" "$i" "$lnksta" "$dllla" "$vid_did" "$aud_vid")"
        last_sig="$sig"
      fi
      if is_valid_pci_id "$vid_did" && { [[ -z "$AUD" ]] || is_valid_pci_id "$aud_vid"; }; then
        now=$(date +%s%3N)
        ready_ms="$((now - t0))"
        final_gpu="$vid_did"
        final_aud="$aud_vid"
        found=1
        break
      fi
      sleep 0.025
    done
  fi
fi

emit ""
emit "$(dump_pci "RESULT")"

if [[ "$OFF_AFTER" -eq 1 && "$SKIP_CYCLE" -eq 0 ]]; then
  emit ""
  emit "=== Powering gmux port 0x50 back OFF (0x01 -> 0x00) ==="
  write_gmux_u8 80 1
  sleep 0.02
  write_gmux_u8 80 0
  sleep 0.1
  emit "$(dump_pci "AFTER OFF")"
fi

emit ""
if [[ "$SKIP_CYCLE" -eq 1 ]]; then
  emit "INFO: dGPU was already powered ON ($final_gpu). Re-run after powering it OFF to measure cold wake timing."
elif [[ "$found" -eq 1 ]]; then
  emit "SUCCESS: dGPU ($final_gpu) and audio (${final_aud}) responded in ~${ready_ms} ms!"
else
  emit "INFO: dGPU did not respond with gmux 0x50 alone (safe — zero drivers touched)."
fi

if [[ "$REPORT" -eq 1 ]]; then
  echo ""
  echo "=== Anonymized GitHub Issue Block (copy & paste) ==="
  cat <<EOF
\`\`\`markdown
### Hardware Report (${DMI_PRODUCT})
- **DMI Product:** \`${DMI_PRODUCT}\`
- **BIOS:** \`${BIOS_VER}\`
- **Distro:** \`${DISTRO}\`
- **Kernel:** \`${KERNEL_VER}\`
- **gmux:** \`${GMUX_INFO}\`
- **Bridge / dGPU / Audio:** \`${BR:-none}\` / \`${GPU}\` (\`${EXPECTED_VENDOR}:${EXPECTED_DEVICE}\`, driver \`${EXPECTED_DRIVER}\`) / \`${AUD:-none}\`
- **Cold wake ready time:** \`${ready_ms} ms\` (gpu=\`${final_gpu}\`, aud=\`${final_aud}\`)
- **Result:** $(if [[ "$SKIP_CYCLE" -eq 1 ]]; then echo "already_on"; elif [[ "$found" -eq 1 ]]; then echo "SUCCESS"; else echo "NO_RESPONSE"; fi)

<details><summary>Full probe log</summary>

\`\`\`text
${OUT_LOG}\`\`\`
</details>
\`\`\`
EOF
fi
