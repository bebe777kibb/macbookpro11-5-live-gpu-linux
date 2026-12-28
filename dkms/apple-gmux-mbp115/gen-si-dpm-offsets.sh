#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Generate si_dpm_offsets.h from target kernel's amdgpu BTF (zero hardcoded offsets).
# Passes --btf_base when reading module ELF files so cross-kernel dkms autoinstall works.
# Gracefully emits GMUX_SI_DPM_HAS_OFFSETS 0 if pahole or BTF is unavailable.
set -eu

OUT="${1:-si_dpm_offsets.h}"
KVER="${2:-$(uname -r)}"
TMP_KO=""

cleanup() {
	[ -n "$TMP_KO" ] && [ -f "$TMP_KO" ] && rm -f "$TMP_KO"
	return 0
}
trap cleanup EXIT

emit_disabled() {
	cat >"$OUT" <<EOF
/* Auto-generated: BTF unavailable for ${KVER} ($1) */
#ifndef _GMUX_SI_DPM_OFFSETS_H
#define _GMUX_SI_DPM_OFFSETS_H
#define GMUX_SI_DPM_HAS_OFFSETS 0
#endif
EOF
	exit 0
}

command -v pahole >/dev/null 2>&1 || emit_disabled "no pahole"

BTF=""
BASE_BTF=""
if [ "$KVER" = "$(uname -r)" ] && [ -r /sys/kernel/btf/amdgpu ]; then
	BTF="/sys/kernel/btf/amdgpu"
else
	MOD_DIR="/lib/modules/${KVER}/kernel/drivers/gpu/drm/amd/amdgpu"
	if [ -r "/lib/modules/${KVER}/build/vmlinux" ]; then
		BASE_BTF="/lib/modules/${KVER}/build/vmlinux"
	elif [ "$KVER" = "$(uname -r)" ] && [ -r /sys/kernel/btf/vmlinux ]; then
		BASE_BTF="/sys/kernel/btf/vmlinux"
	fi
	[ -n "$BASE_BTF" ] || emit_disabled "no base vmlinux BTF"

	if [ -r "${MOD_DIR}/amdgpu.ko" ]; then
		BTF="${MOD_DIR}/amdgpu.ko"
	elif [ -r "${MOD_DIR}/amdgpu.ko.zst" ] && command -v zstd >/dev/null 2>&1; then
		TMP_KO="$(mktemp "${TMPDIR:-/tmp}/gmux-amdgpu.XXXXXX.ko")"
		zstd -dcq "${MOD_DIR}/amdgpu.ko.zst" >"$TMP_KO" || emit_disabled "zstd failed"
		BTF="$TMP_KO"
	elif [ -r "${MOD_DIR}/amdgpu.ko.xz" ] && command -v xz >/dev/null 2>&1; then
		TMP_KO="$(mktemp "${TMPDIR:-/tmp}/gmux-amdgpu.XXXXXX.ko")"
		xz -dc "${MOD_DIR}/amdgpu.ko.xz" >"$TMP_KO" || emit_disabled "xz failed"
		BTF="$TMP_KO"
	elif [ -r "${MOD_DIR}/amdgpu.ko.gz" ] && command -v gzip >/dev/null 2>&1; then
		TMP_KO="$(mktemp "${TMPDIR:-/tmp}/gmux-amdgpu.XXXXXX.ko")"
		gzip -dc "${MOD_DIR}/amdgpu.ko.gz" >"$TMP_KO" || emit_disabled "gzip failed"
		BTF="$TMP_KO"
	fi
fi

[ -n "$BTF" ] || emit_disabled "no amdgpu BTF"

field_off() {
	st="$1"
	fld="$2"
	if [ -n "$BASE_BTF" ]; then
		pahole --btf_base="$BASE_BTF" -C "$st" "$BTF" 2>/dev/null
	else
		pahole -C "$st" "$BTF" 2>/dev/null
	fi | awk -v f="${fld};" '
		/^\t[^\t]/ {
			for (i = 1; i <= NF; i++) {
				if ($i == f) {
					for (j = i + 1; j <= NF; j++) {
						if ($j == "/*") {
							print $(j + 1)
							exit 0
						}
					}
				}
			}
		}
	'
}

OFF_PDEV="$(field_off amdgpu_device pdev)"
OFF_DDEV="$(field_off amdgpu_device ddev)"
OFF_PM="$(field_off amdgpu_device pm)"
OFF_PM_DPM_EN="$(field_off amdgpu_pm dpm_enabled)"
OFF_PM_DPM="$(field_off amdgpu_pm dpm)"
OFF_PM_DISP="$(field_off amdgpu_pm pm_display_cfg)"
OFF_PM_AC="$(field_off amdgpu_pm ac_power)"
OFF_DPM_CAPS="$(field_off amdgpu_dpm platform_caps)"
OFF_DPM_DYN="$(field_off amdgpu_dpm dyn_state)"
OFF_DYN_DC="$(field_off amdgpu_dpm_dynamic_state max_clock_voltage_on_dc)"
OFF_DYN_AC="$(field_off amdgpu_dpm_dynamic_state max_clock_voltage_on_ac)"
OFF_DISP_NUM="$(field_off amd_pp_display_configuration num_display)"

for v in "$OFF_PDEV" "$OFF_DDEV" "$OFF_PM" "$OFF_PM_DPM_EN" "$OFF_PM_DPM" \
         "$OFF_PM_DISP" "$OFF_PM_AC" "$OFF_DPM_CAPS" "$OFF_DPM_DYN" \
         "$OFF_DYN_DC" "$OFF_DYN_AC" "$OFF_DISP_NUM"; do
	case "$v" in
		''|*[!0-9]*) emit_disabled "missing field in BTF" ;;
	esac
done

TOTAL_DPM_EN=$((OFF_PM + OFF_PM_DPM_EN))
TOTAL_DPM=$((OFF_PM + OFF_PM_DPM))
TOTAL_CAPS=$((TOTAL_DPM + OFF_DPM_CAPS))
TOTAL_DYN=$((TOTAL_DPM + OFF_DPM_DYN))
TOTAL_DC=$((TOTAL_DYN + OFF_DYN_DC))
TOTAL_AC=$((TOTAL_DYN + OFF_DYN_AC))
TOTAL_NUM_DISP=$((OFF_PM + OFF_PM_DISP + OFF_DISP_NUM))
TOTAL_AC_PWR=$((OFF_PM + OFF_PM_AC))

# Sanity: dc and ac limits are adjacent 12-byte structs
[ $((TOTAL_AC - TOTAL_DC)) -eq 12 ] || emit_disabled "unexpected dc/ac delta"

cat >"$OUT" <<EOF
/* Auto-generated from ${BTF} for kernel ${KVER} */
#ifndef _GMUX_SI_DPM_OFFSETS_H
#define _GMUX_SI_DPM_OFFSETS_H
#define GMUX_SI_DPM_HAS_OFFSETS		1
#define GMUX_AMD_OFF_PDEV		${OFF_PDEV}U
#define GMUX_AMD_OFF_DDEV		${OFF_DDEV}U
#define GMUX_AMD_OFF_DPM_ENABLED	${TOTAL_DPM_EN}U
#define GMUX_AMD_OFF_PLATFORM_CAPS	${TOTAL_CAPS}U
#define GMUX_AMD_OFF_MAX_DC		${TOTAL_DC}U
#define GMUX_AMD_OFF_MAX_AC		${TOTAL_AC}U
#define GMUX_AMD_OFF_NUM_DISPLAY	${TOTAL_NUM_DISP}U
#define GMUX_AMD_OFF_AC_POWER		${TOTAL_AC_PWR}U
#endif
EOF
