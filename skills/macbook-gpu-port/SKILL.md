---
name: macbook-gpu-port
description: >-
  Safely diagnose, configure, test, and port zero-reboot dual-GPU live switching
  (apple-gmux PCIe wake-wait fix, mbp115-ddi4, and gpu-switcher) on dual-GPU
  Intel MacBook Pros running Linux. Use when setting up macbookpro11-5-live-gpu-linux,
  measuring gmux power-on timing, fixing atombios/D3cold wake failures, or
  preparing an anonymized GitHub hardware report or minimal PR for another
  MacBook Pro model.
---

# MacBook Pro Live Dual-GPU Setup & Porting Skill

Use this skill whenever a user asks you to install, debug, tune, or port
`macbookpro11-5-live-gpu-linux` on a dual-GPU Intel MacBook Pro running Linux.

## Hard Safety Rules (NEVER violate)
1. **NEVER unbind `snd_hda_intel` on the dGPU audio function (e.g. `0000:01:00.1`) while the dGPU is in `D3cold` / `0xffffffff`.** `azx_remove()` enters uninterruptible `D`-sleep trying to runtime-resume a powered-off device, hanging shutdown/reboot until forced power-off.
2. **NEVER overwrite the user's only working kernel without a fallback kernel** in the bootloader menu and a verified rollback path (`tools/rollback-gmux-dkms.sh`, `gpu-switcher/rollback.sh`).
3. **NEVER bypass or disable the DMI quirk guard (`gmux_dgpu_wait_quirks[]`) silently for all hardware.** Only add a specific `DMI_PRODUCT_NAME` entry after measuring it on that physical laptop.
4. **NEVER re-write `0x01` to `GMUX_PORT_DISCRETE_POWER` (`0x50`) when the dGPU is already alive (`0x03` + valid PCI ID):** doing so drops power back to `0xffffffff`.
5. **NEVER commit or post personal data:** no real email, username, `/home/<user>`, hostname, serial number, UUID, MAC, or private IP. Always run `bash tools/audit-pii.sh` before any commit or PR.
6. **Do NOT apply this fix to Apple Silicon Macs.** For **T2 MacBook Pros (`MacBookPro15,1+`)**, check `t2linux` (`apple-gmux` MMIO path) first before assuming indexed I/O behavior.

## Step 1: Collect Read-Only Baseline
Run without touching drivers or switching power yet:
```bash
cat /sys/class/dmi/id/product_name /sys/class/dmi/id/bios_version
uname -r
cat /proc/cmdline
lspci -nn | grep -iE 'vga|3d|display|audio'
dmesg | grep -iE 'gmux|atombios|ring gfx|sdma1|addrlib|MODE_CLOCK_HIGH' | tail -n 30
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
This script does **not** touch `vgaswitcheroo`, `amdgpu`, `nouveau`, or `snd_hda_intel`. It writes only `0x01 → 0x03` to gmux port `0x50` (skipping if already ON) and measures:
- Whether the upstream bridge raises `DLLLA=1`
- How many milliseconds the dGPU and sibling audio function take to stop returning `0xffffffff`
- If it fails to appear, retry once with `--retrain` to check whether a PCIe Link Retrain (`LNKCTL` bit 5) is needed.

## Step 3: Choose the Right Path

### A. Verified Model (`MacBookPro11,5`)
1. Confirm kernel headers match `uname -r`.
2. If screen stays black on Intel (`MODE_CLOCK_HIGH`), install `tools/install-ddi4-dkms.sh` and set early load order (`softdep i915 pre: apple-gmux mbp115_ddi4`).
3. Install `tools/install-gmux-dkms.sh` (or apply `patches/0001-*.patch` + optionally `patches/0002-*.patch` if building your own kernel — **preferred** when kernel version differs substantially from Linux 7.4).
4. Keep a fallback kernel in the bootloader, reboot, and test live cycles:
   ```bash
   sudo sh -c 'echo ON > /sys/kernel/debug/vgaswitcheroo/switch && dmesg | grep gmux-wait | tail -n 5'
   sudo sh -c 'echo OFF > /sys/kernel/debug/vgaswitcheroo/switch'
   ```
5. Optionally install the full switcher stack: `sudo bash gpu-switcher/install.sh` (add `--with-sleep-hook` if S3 resume re-enables the dGPU).

### B. Untested Model (e.g. `MacBookPro10,1`, `11,3`, `13,3`, `14,3`)
1. Record the `--report` output from Step 2.
2. Check if the model uses a different `vendor`, PCI `bus:slot.fn`, audio function (`aud_fn = -1` if absent), `timeout_ms` (recommend ~3× measured wake time, minimum 1000 ms), or `settle_ms` (30–50 ms).
3. Test locally by adding a single new `struct gmux_dgpu_wait_quirk` + `DMI_MATCH` entry in `dkms/apple-gmux-mbp115/apple-gmux.c` (and the matching hunk in `patches/0001-apple-gmux-wait-dgpu-pci-ready.patch`).
4. **Always** verify:
   - At least 3 full live `OFF → ON` and `ON → OFF` cycles with `dmesg` clean of `atombios stuck`, `ring gfx test failed (-110)`, `sdma1 timeout`, `Cannot create addrlib`, and `CORB reset timeout`.
   - Clean 3D render check (`DRI_PRIME=pci-0000_01_00_0 glxinfo -B` or `gpu-run glxinfo -B`).
   - Clean S3 suspend/resume in **both** `Off` and `On` modes: check `lspci -vv -s <audio_bdf>` after wake for `0xffffffff` corruption (`Cache Line Size: 1020 bytes`, `MaxPayload 16384`, `ExtSynch+`, `ParErr+`/`SERR+`) and run `glxinfo -B` on the dGPU after wake.
   - Clean reboot/shutdown (no hang).

## Step 4: Report Back or Draft a Minimal PR
- **If it failed or you only ran the probe:** help the user open a **Hardware Report** Issue using `.github/ISSUE_TEMPLATE/hardware-report.yml` with the anonymized `--report` block.
- **If you verified a new model end-to-end:** draft a **minimal** PR containing:
  1. Only the new `gmux_dgpu_wait_quirk` + `DMI_MATCH` entry (plus compatibility table row in `README.md`).
  2. Measured `OFF → ON` / `ON → OFF` timings and kernel version in the PR description.
  3. Zero changes to unrelated files or other models' entries.
  4. A passing run of `bash tools/audit-pii.sh`.

Note: the maintainer reviews Issues and PRs periodically (roughly every 1–3 months). Keep PRs small, focused, and well-evidenced so they are fast to review and safe to merge.
