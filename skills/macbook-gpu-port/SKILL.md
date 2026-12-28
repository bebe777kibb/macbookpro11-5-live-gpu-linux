---
name: macbook-gpu-port
description: >-
  Safely diagnose, configure, test, and port zero-reboot dual-GPU live switching
  (apple-gmux v2 D3cold + HPD auto-wake, mbp115-ddi4, mbp-fan-ctl, gpu-switcher)
  on dual-GPU Intel MacBook Pros running Linux. Use when setting up
  macbookpro11-5-live-gpu-linux, fixing atombios/D3cold/BD_PROCHOT issues, or
  preparing an anonymized GitHub hardware report or minimal PR.
---

# MacBook Pro Live Dual-GPU Setup & Porting Skill (`v2.2.1`)

Use this skill whenever a user asks you to install, debug, tune, or port
`macbookpro11-5-live-gpu-linux` on a dual-GPU Intel MacBook Pro running Linux.

## Hard Safety Rules (NEVER violate)
1. **NEVER unbind `snd_hda_intel` on the dGPU audio function (e.g. `0000:01:00.1`) while the dGPU is in `D3cold` / `0xffffffff`.** `azx_remove()` enters uninterruptible `D`-sleep trying to runtime-resume a powered-off device, hanging shutdown/reboot until forced power-off.
2. **NEVER read `/sys/bus/pci/devices/<dgpu>/current_link_speed` while `power/runtime_status != active`.** `current_link_speed_show()` calls `pci_config_pm_runtime_get()`, which immediately wakes a `D3cold` GPU back into `D0` and causes an infinite sleep/wake loop.
3. **NEVER overwrite the user's only working kernel without a fallback kernel** in the bootloader menu and a verified rollback path (`tools/rollback-gmux-dkms.sh`, `gpu-switcher/rollback.sh`).
4. **NEVER bypass or disable the DMI quirk guard (`gmux_dgpu_wait_quirks[]`) silently for all hardware.** Only add a specific `DMI_PRODUCT_NAME` entry after measuring it on that physical laptop.
5. **NEVER re-write `0x01` to `GMUX_PORT_DISCRETE_POWER` (`0x50`) when the dGPU is already alive (`0x03` + valid PCI ID):** doing so drops power back to `0xffffffff`.
6. **NEVER disable `BD_PROCHOT` blindly via MSR writes without active GPU/VRM cooling** — fix the root cause with `mbp-fan-ctl` (`--with-fan-ctl`).
7. **NEVER commit or post personal data:** no real email, username, `/home/<user>`, hostname, serial number, UUID, MAC, or private IP. Always run `bash tools/audit-pii.sh` before any commit or PR.
8. **Do NOT apply this fix to Apple Silicon Macs.** For **T2 MacBook Pros (`MacBookPro15,1+`)**, check `t2linux` (`apple-gmux` MMIO path) first before assuming indexed I/O behavior.

## Step 1: Collect Read-Only Baseline
Run without touching drivers or switching power yet:
```bash
cat /sys/class/dmi/id/product_name /sys/class/dmi/id/bios_version
uname -r
cat /proc/cmdline
lspci -nn | grep -iE 'vga|3d|display|audio'
dmesg | grep -iE 'gmux|atombios|ring gfx|sdma1|addrlib|MODE_CLOCK_HIGH|PROCHOT' | tail -n 30
```
- Identify:
  - DMI product (e.g. `MacBookPro11,5`, `11,3`, `13,3`, `14,3`, `10,1`)
  - gmux type (`classic`, `indexed`, or `T2` MMIO)
  - dGPU vendor/device (`1002:*` AMD vs `10de:*` NVIDIA) and active driver (`amdgpu`, `radeon`, `nouveau`, `nvidia`)
  - If AMD GCN 1.0/1.1 (`SI`/`CIK`, e.g. R9 M370X `1002:6821`) is bound to `radeon` instead of `amdgpu`, note that kernel cmdline `radeon.si_support=0 amdgpu.si_support=1` (or `cik_support` for CIK) switches it to `amdgpu` on distros where `radeon` is default.

## Step 2: Run the Safe Hardware Timing Probe
Only after confirming `apple_gmux` debugfs is available, run:
```bash
sudo bash tools/probe-gmux-power.sh --report --power-off-after
```
This script does **not** touch `vgaswitcheroo`, `amdgpu`, `nouveau`, or `snd_hda_intel`. It measures:
- Whether the upstream bridge raises `DLLLA=1`
- How many milliseconds the dGPU and sibling audio function take to stop returning `0xffffffff`
- If it fails to appear, retry once with `--retrain` to check whether PCIe Link Retrain (`LNKCTL` bit 5) is needed.

## Step 3: Choose the Right Path

### A. Verified Model (`MacBookPro11,5`)
1. Confirm kernel headers match `uname -r`.
2. If screen stays black on Intel (`MODE_CLOCK_HIGH`), install `tools/install-ddi4-dkms.sh` and set early load order (`softdep i915 pre: apple-gmux mbp115_ddi4`).
3. Install `tools/install-gmux-dkms.sh` (installs `v2.2.1` and auto-removes legacy `v2.2.0`/`v2.1.1`/`v2.1`/`v2.0`/`v1.0`; or apply `patches/0001`–`0003` when building your own kernel far from Linux 7.4). Note: `skip_dgpu_codecs=1` skips legacy `uvd_v3_1`/`vce_v1_0` on the quirked dGPU (iGPU `i965` handles VA-API; override with `apple_gmux.skip_dgpu_codecs=0`). `amdgpu.dc=1` is supported cleanly with `v2.2.1`.
4. Install the live switcher stack, S3 sleep hook, and GPU+VRM fan controller:
   ```bash
   sudo bash gpu-switcher/install.sh --with-sleep-hook --with-fan-ctl
   ```
5. Companion checks:
   - If using TLP: set `SOUND_POWER_SAVE_ON_PRF=1` and `RUNTIME_PM_DENYLIST="01:00.0 01:00.1"` so `01:00.1` audio does not block `01:00.0` `D3cold` on AC.
   - To stop closed-lid heating with Thunderbolt monitors: disable `PEG1`, `PEG0`, `RP03`, `RP04`, `XHC1`, `ARPT` in `/proc/acpi/wakeup` (keep `LID0`, `EC`).
6. Keep a fallback kernel in the bootloader, reboot, and verify:
   ```bash
   cat /sys/bus/pci/devices/0000:01:00.0/power_state /sys/bus/pci/devices/0000:01:00.0/power/runtime_status
   gpu-run glxinfo -B | grep -E 'Device:|Video memory:|OpenGL version'
   dmesg | grep -E 'gmux-(wait|runpm|hotplug)' | tail -n 15
   ```

### B. Untested Model (e.g. `MacBookPro10,1`, `11,3`, `13,3`, `14,3`)
1. Record the `--report` output from Step 2.
2. Check if the model uses a different `vendor`, PCI `bus:slot.fn`, audio function (`aud_fn = -1` if absent), `timeout_ms` (~3× measured wake time, min 1000 ms), or `settle_ms` (30–50 ms).
   - Note: `runpm_px=1` in `0003` specifically targets `amdgpu` (`amdgpu_pci_probe` / `amdgpu_display_crtc_set_config`); on NVIDIA models (`10,1` / `11,3`), test with `apple_gmux.runpm_px=0` first!
3. Test locally by adding a single new `struct gmux_dgpu_wait_quirk` + `DMI_MATCH` entry in `dkms/apple-gmux-mbp115/apple-gmux.c` (and the matching hunk in `patches/0001-apple-gmux-wait-dgpu-pci-ready.patch`).
4. **Always** verify:
   - At least 3 full live wake/sleep cycles with `dmesg` clean of `atombios stuck`, `ring gfx test failed (-110)`, `sdma1 timeout`, `Cannot create addrlib`, and `CORB reset timeout`.
   - Clean 3D render check (`gpu-run glxinfo -B`).
   - Clean external display hotplug wake & return to `D3cold` (`0W`) if `runpm_px=1`.
   - Clean S3 suspend/resume in both `Auto` (`D3cold`/`Off`) and `AMD` (`On`) modes, checking `01:00.1` for `0xffffffff` corruption (`CLS=1020`, `MaxPayload=16384`).
   - Clean reboot/shutdown (no hang) and CPU boost (no `BD_PROCHOT` 800 MHz clamp).

## Step 4: Report Back or Draft a Minimal PR
- **If it failed or you only ran the probe:** help the user open a **Hardware Report** Issue using `.github/ISSUE_TEMPLATE/hardware-report.yml` with the anonymized `--report` block.
- **If you verified a new model end-to-end:** draft a **minimal** PR containing:
  1. Only the new `gmux_dgpu_wait_quirk` + `DMI_MATCH` entry (plus compatibility table row in `README.md`).
  2. Measured wake/sleep timings and kernel version in the PR description.
  3. Zero changes to unrelated files or other models' entries.
  4. A passing run of `bash tools/audit-pii.sh`.

Note: the maintainer reviews Issues and PRs periodically (roughly every 1–3 months). Keep PRs small, focused, and well-evidenced so they are fast to review and safe to merge.
