# MacBookPro11,5 Live GPU Switching & S3 Sleep Fix on Linux (Mid 2015 MacBook Pro 15" — Iris Pro 5200 + AMD R9 M370X)

**English** · [Русский](README.ru.md) · [中文](README.zh-CN.md) · [Español](README.es.md)

**True zero-reboot, macOS-style live discrete GPU power-cycling (`0W ↔ ON`), clean S3 deep sleep/resume, and on-demand PRIME switching on MacBook Pro (Retina, 15-inch, Mid 2015, `A1398`, `MacBookPro11,5`: Intel Iris Pro 5200 + AMD Radeon R9 M370X 2GB / Venus XT) under Linux (Arch Linux, CachyOS, Omarchy, Fedora, Ubuntu).**

For years, Arch/CachyOS/Linux threads reported that once you ran `echo OFF > /sys/kernel/debug/vgaswitcheroo/switch` (or `dgpu-off`) on a `MacBookPro11,5`, waking the AMD R9 M370X back up without a reboot (`0xbb/gpu-switch`) was impossible — and even after S3 deep sleep, the discrete GPU would hang on its first 3D frame. This repository documents **all three measured root causes**, ships the **DMI-guarded `apple-gmux` fix** (`+226` lines with DMI quirk table & S3 PCI saved-state restore, patch + DKMS), includes the **`mbp115-ddi4`** black-screen workaround, a **safe universal timing probe** for other MacBook Pros, a **portable live switcher stack (`gpu-run`, `DRI_PRIME`, compatible alongside `switcheroo-control`) + GNOME 50/51 Quick Settings extension**, and an **installable AI-agent skill** so owners of other MacBook Pros can safely test and contribute support.

> **Important scope note:** This solution keeps the **internal Retina eDP panel on Intel Iris Pro 5200** (`force_igd=1` + `mbp115-ddi4`) and dynamically power-cycles the **AMD R9 M370X** (`OFF ↔ ON` with zero reboot) for `gpu-run`, `DRI_PRIME`, and external displays. It does **not** live-mux the built-in display panel away from `i915` while a Wayland compositor is running.

> **Disclaimer (`GPL-2.0-only`, AS-IS):** Tested **only** on a single `MacBookPro11,5` (`Linux 7.4.0-3-cachyos`, GNOME Shell `51.2` Wayland). Out-of-tree kernel modules carry risk — always keep a stock fallback kernel in your bootloader menu. See [`DISCLAIMER.md`](DISCLAIMER.md).

---

## Measured Live Results (`MacBookPro11,5`)

| Metric | Before (stock `apple-gmux`) | After (`apple-gmux-mbp115`) |
| --- | --- | --- |
| Hardware PCIe Gen 3 x8 link ready (`01:00.0` + `01:00.1`) | Race condition (~6 ms GPE return while link dead) | **`53 ms`** (`gpu=0x68211002 aud=0xaab01002`) |
| Full live `OFF → ON` (GART + UVD + VCE + OpenGL 4.6 ACO) | 20 s `atombios` hang → crash / broken `card2` | **`~1.36 s`** (zero reboot) |
| Full live `ON → OFF` (`discrete → auto`, `D3hot`/`D3cold`, `0W`) | Fine until next wake | **`~0.76 s`** (immediate) |
| S3 `deep` sleep in `Auto` (`Off`) → wake → wake AMD → `glxinfo -B` | `CORBRP = 65535`, `BAR0 = 0xffffc004`, `ring gfx timeout` | **0 errors, OpenGL 4.6 ACO `2048MB`** (`01:00.1` restored cleanly) |
| S3 `deep` sleep in `AMD` (`ON`, w/ `pre-suspend`) → wake → `glxinfo -B` | `ring gfx test failed (-110)` / `GPU Recovery Failed: -110` | **0 errors, OpenGL 4.6 ACO `2048MB`** (`IRQ 68`: `147 → 204`) |
| `gpu-run glxinfo -B` | `MESA: error: amdgpu: Cannot create addrlib` | `AMD Radeon R9 M370X (radeonsi, verde, ACO)`, `2048MB`, `53–57°C` idle |
| Daemon local `refresh` (0 `pkexec` calls) | — | **`0.69–0.98 ms`** |
| Repeated `discrete → auto → integrated` cycles | `ring sdma1 timeout` / `ASIC reset failed -22` | **0 errors** |

---

## Exact Errors Fixed (Search Index)

If you hit any of these errors in `dmesg` or journal logs on a dual-GPU MacBook Pro (`A1398`, `MacBookPro11,5`, `i7-4870HQ` / `i7-4980HQ`, `1002:6821`, `1002:aab0`, `apple-gmux`, `vga_switcheroo`, `vgaswitcheroo`) running Arch Linux, CachyOS, Omarchy, Fedora, Ubuntu, or another distro, you are in the right place:

- `Unable to change power state from D3cold to D0, device inaccessible`
- `Unable to change power state from D3hot to D0, device inaccessible`
- `[drm:atom_op_jump [amdgpu]] *ERROR* atombios stuck in loop for more than 20secs aborting`
- `amdgpu asic init failed` / `ring gfx test failed (-110)`
- `MESA: error: amdgpu: Cannot create addrlib.`
- `ring sdma1 timeout` / `ASIC reset failed -22`
- `snd_hda_intel 0000:01:00.1: CORB reset timeout#2, CORBRP = 65535`
- `Cache Line Size: 1020 bytes` / `MaxPayload 16384 bytes` on `01:00.1` after S3 resume
- `Failed to open gpu '/dev/dri/card2'`
- `MODE_CLOCK_HIGH` (black internal `2880x1800@60Hz` Retina screen on Intel `i915` — fixed by `mbp115-ddi4`)

---

## Root Causes (Proven via `dmesg`, `lspci -vv -xxx`, and `apple_gmux` debugfs)

1. **Power-on PCIe readiness race:** When `vgaswitcheroo` powers the dGPU `OFF`, the upstream bridge `0000:00:01.0` reports `lnksta=0x1081` (`DLLLA=0`), and both `0000:01:00.0` (GPU) and `0000:01:00.1` (HDMI audio) return `0xffffffff`. Stock `apple-gmux.c` (`gmux_set_discrete_state`) writes `0x01 → 0x03` to `GMUX_PORT_DISCRETE_POWER` (`0x50`) and returns after the ACPI GPE (~6 ms), **without waiting** for the power rail and PCIe Gen 3 link (**39–55 ms**). `amdgpu_switcheroo_set_state(ON)` calls `pci_set_power_state(D0)` against `0xffffffff`, cascading into the 20 s `atombios` hang, `ring gfx test failed (-110)`, broken `addrlib`, and an `sdma1` reset storm.
2. **Double-cycle trap:** Re-writing `0x01` to gmux port `0x50` while the dGPU is already alive (`0x03`) **drops it back to `0xffffffff`**.
3. **S3 `0xffffffff` PCI config corruption on companion HDMI audio (`01:00.1`):** During S3 deep sleep while the dGPU is powered off (`0xffffffff`), `pci_pm_suspend_noirq()` can overwrite `01:00.1`'s `saved_config_space` with `0xffffffff` garbage (`BAR0=0xffffc004`, `Cache Line Size: 1020 bytes` (`0xff`), `DevCtl MaxPayload=16384 / MaxReadReq=16384`, `LnkCtl ExtSynch+`, `ParErr+ / SERR+`). After S3 wake, restoring that garbage causes `snd_hda_intel` `CORB reset timeout#2, CORBRP = 65535`, PCIe `FatalErr+` / `UnsupReq+` on the shared Venus XT die, and **`amdgpu` `ring gfx timeout` (`signaled seq=14, emitted seq=18`) → `GPU Recovery Failed: -110`** on the very first 3D frame.
   - **Fix inside `apple-gmux-mbp115`:** Caches pristine `pci_saved_state` for both `01:00.0` and `01:00.1` via `pci_store_saved_state()` before the first power-off, and reloads/restores the clean snapshot after S3 (or if corrupted) **before** `amdgpu` and `snd_hda_intel` touch the endpoints.

> [!CAUTION]
> **NEVER unbind `snd_hda_intel` (`0000:01:00.1`) while the dGPU is in `D3cold` / `0xffffffff`!**
> `azx_remove()` enters uninterruptible `D`-sleep trying to runtime-resume a powered-off device, hanging shutdown/reboot until a forced power-off.

---

## How This Compares to Other 2026 Projects

| Project / Patch Series | Target Hardware | Approach | Key Difference vs `macbookpro11-5-live-gpu-linux` |
| --- | --- | --- | --- |
| **`macbookpro11-5-live-gpu-linux`** (this repo) | `MacBookPro11,5` (`Iris Pro 5200` + `R9 M370X`) | `apple-gmux` PCIe wake-wait + S3 PCI restore fix + `mbp115-ddi4` + `gpu-switcher` (GNOME 50/51) | **Zero-reboot `OFF ↔ ON` (`53 ms` PCI ready, `~1.36 s` full `ON`, `~0.76 s` `OFF`) + full S3 sleep/resume in both `Auto/Off` and `AMD/On` modes**, keeping the internal panel on `i915` |
| [`0xbb/gpu-switch`](https://github.com/0xbb/gpu-switch) | Dual-GPU Intel MacBook Pros (`11,3`, `11,5`, etc.) | Writes `gpu-power-prefs` EFI NVRAM variable | Next-boot only (requires reboot to switch; writes NVRAM) |
| [`mangelajo/macbook-linux-fixes`](https://github.com/mangelajo/macbook-linux-fixes) | `MacBookPro11,5` (Fedora, KDE Plasma 6) | `gpu-switch` EFI var + `dgpu-off.service` + sleep fixes + KDE tray widget | Next-boot GPU switching only; dGPU stays off until reboot |
| [`bbatchelder/macbookpro11-5-intel-efi`](https://github.com/bbatchelder/macbookpro11-5-intel-efi) | `MacBookPro11,5` (`8086:0d26`, `gmux 4.0.20`) | EFI helper switching eDP to Intel & setting 4 lanes (`0x81 → 0x91`) pre-Linux | Boot-time EFI handoff only; does not manage runtime dGPU power cycling |
| [`onuraksoy3/pop-mbp11-3-dgpu`](https://github.com/onuraksoy3/pop-mbp11-3-dgpu) | `MacBookPro11,3` (`NVIDIA GT 750M`, Pop!_OS COSMIC) | `rEFInd` + `gpu-switch` + patched kernel for `nouveau` on-demand wake | Different generation & GPU stack (`NVIDIA`/`nouveau`, not AMD GCN 1.0 `amdgpu`) |
| `MacBookPro15,1` `apple-gmux` hybrid series (Andre Eikmeyer / T2) | `MacBookPro15,1` (T2 MMIO `gmux`) | T2 MMIO power-cycle patches for `apple-gmux`, `amdgpu`, `snd_hda_intel` | T2 MMIO hardware; `11,5` uses indexed I/O `gmux` v4.0.20 |
| Linux commit `5b56ede88031` | `MacBookPro11,5` (`SI` / `R9 M370X`) | `drm/amdgpu: reset SI ASIC on MacBookPros with VRAM at 0` | Addresses S3 resume reset when `amdgpu` handles `SI`; does not fix the `apple-gmux` `vgaswitcheroo OFF → ON` PCIe readiness race (and on `7.4.0-3-cachyos`, sleeping with dGPU `ON` can still hit `-110` unless powered off via `pre-suspend`) |

---

## Tested Compatibility Matrix

| Model | GPU Pair | gmux Type | Status |
| --- | --- | --- | --- |
| **`MacBookPro11,5`** (Mid 2015 15", `A1398`) | Iris Pro 5200 (`8086:0d26`) + R9 M370X (`1002:6821`) | `indexed` v4.0.20 | **Verified working** on Core `i7-4870HQ` (`Linux 7.4.0-3-cachyos`, BIOS `489.0.0.0.0`, Mesa `26.3.3`, GNOME `51.2`); same GPU/gmux board as the BTO `i7-4980HQ` variant |
| `MacBookPro10,1` / `11,3` | Intel HD 4000 / Iris Pro + NVIDIA GT 650M / 750M | `indexed` | **Untested** — help wanted (run `probe-gmux-power.sh --report`) |
| `MacBookPro13,3` / `14,3` | Intel HD 530 / 630 + AMD Radeon Pro 450–560 | `indexed` | **Untested** — help wanted (run `probe-gmux-power.sh --report`) |
| `MacBookPro15,1+` (T2) | Intel UHD 630 + AMD Radeon Pro | `T2` MMIO | **Out of scope** — see [t2linux](https://github.com/t2linux/linux-t2-patches) |
| Apple Silicon (`M1`+) | Unified SoC | None | **Not applicable** |

Reference test system stack: **Intel Core i7-4870HQ** *(2.5 GHz standard dual-GPU `MacBookPro11,5`; the 2.8 GHz BTO Core `i7-4980HQ` variant shares the exact same logic board, Iris Pro 5200, R9 M370X, and `gmux` v4.0.20)*, 16 GB RAM, `apple_gmux` I/O `0x0700–0x07fe`, fallback kernel `linux-cachyos-lts 6.18.68-1`, `LIBVA_DRIVER_NAME=i965`, cmdline `apple_gmux.force_igd=1 intel_iommu=off amdgpu.dc=0`, initramfs `MODULES=(apple-gmux mbp115_ddi4 i915)` + `softdep i915 pre: apple-gmux mbp115_ddi4`.

---

## Repository Layout

- **`patches/0001-apple-gmux-wait-dgpu-pci-ready.patch`** — Minimal DMI-guarded kernel fix (split for upstream submission to `platform-driver-x86@vger.kernel.org`).
- **`patches/0002-apple-gmux-force-igd.patch`** — Optional `force_igd` + `vga_set_default_device()` patch (credits `t2linux/linux-t2-patches`).
- **`dkms/apple-gmux-mbp115/`** — DKMS module matching `0001` + `0002` byte-for-byte, with auto-detected `clang LLVM=1` support.
- **`dkms/mbp115-ddi4/`** — DKMS early `DDI_A_4_LANES` workaround (`0x64000` bit 4) preventing the black `2880x1800@60Hz` Retina screen before `i915` loads.
- **`tools/probe-gmux-power.sh`** — Safe universal timing probe (auto-detects dGPU BDF/bridge/audio, zero driver unbinds) with anonymized **`--report`** mode.
- **`gpu-switcher/`** — Portable user + root live switcher stack:
  - `mbp-gpu-helper` (v3, `flock`, atomic JSON, dynamic PCI/DRM/AC discovery)
  - `mbp-gpu-sync` (event-driven daemon, `<1 ms` local `refresh`, 0 `pkexec` spam)
  - `gpu-run` (wakes dGPU live for one command, leaves `LIBVA_DRIVER_NAME` intact)
  - `dgpu` CLI (`status|on|off|auto|integrated|discrete|check-displays|run`)
  - Polkit policy + single-user rule template + systemd units + optional sleep hook
  - GNOME 50/51 Quick Settings extension (`gpu-switcher@mbp115-live-gpu`)
- **`skills/macbook-gpu-port/SKILL.md`** — Installable **AI-agent skill** (plus `AGENTS.md`, `CLAUDE.md`, `llms.txt`).

---

## Quick Start (`MacBookPro11,5`)

### 1. Measure Safely First (zero driver changes)
```bash
sudo bash tools/probe-gmux-power.sh --report --power-off-after
```

### 2. Optional: Fix Black Screen on Intel (`MODE_CLOCK_HIGH`)
If booting with `force_igd=1` gives a black internal Retina panel on your kernel:
```bash
sudo bash tools/install-ddi4-dkms.sh
```
Add `softdep i915 pre: apple-gmux mbp115_ddi4` in `/etc/modprobe.d/mbp115-gpu.conf`, include `apple-gmux mbp115_ddi4 i915` in your initramfs, and rebuild initramfs.

### 3. Install the Live Switch Fix (`apple-gmux-mbp115` DKMS)
Make sure kernel headers are installed **and** a fallback kernel exists in your bootloader menu:
```bash
sudo bash tools/install-gmux-dkms.sh
```
> **Note for non-Arch/CachyOS distros:** `dkms/apple-gmux-mbp115/apple-gmux.c` is based on Linux `7.4`. On significantly older/newer kernels, apply `patches/0001-apple-gmux-wait-dgpu-pci-ready.patch` (and optionally `0002`) to your own kernel's `apple-gmux.c`. Also, if R9 M370X (GCN 1.0 `SI`) binds to `radeon` instead of `amdgpu`, add `radeon.si_support=0 amdgpu.si_support=1` to your kernel cmdline.

Reboot and verify live wake:
```bash
sudo sh -c 'echo ON > /sys/kernel/debug/vgaswitcheroo/switch && dmesg | grep gmux-wait | tail -n 5'
sudo sh -c 'echo OFF > /sys/kernel/debug/vgaswitcheroo/switch'
```

### 4. Install the Live Switcher Stack + GNOME 50/51 Extension (Optional)
```bash
sudo bash gpu-switcher/install.sh              # add --with-sleep-hook if S3 resume wakes dGPU
```
On GNOME Wayland, log out & back in once, then enable:
```bash
gnome-extensions enable gpu-switcher@mbp115-live-gpu
```

### Rollback Anytime
```bash
sudo bash gpu-switcher/rollback.sh --remove-user
sudo bash tools/rollback-gmux-dkms.sh
sudo bash tools/rollback-ddi4-dkms.sh
```

---

## S3 Suspend & Resume Behavior (Both `Auto/Off` and `AMD/On` Verified!)

- **dGPU `Off` (`auto` / `integrated`) across S3 sleep:** Verified clean on `MacBookPro11,5` (`~0.01–0.08%/h` drain in S3 `deep`). On subsequent wake to `AMD`, `apple-gmux-mbp115` waits `53 ms`, reloads/restores the pristine PCI config state for `01:00.0` and `01:00.1` (`Cache Line Size: 256 bytes`, `ParErr-`, `SERR-`, `BAR0=0xb0c60000`), **zero `CORB reset timeout`**, and `glxinfo -B` runs OpenGL 4.6 ACO (`2048MB`) cleanly.
- **dGPU `On` (`discrete`) across S3 sleep:** With `gpu-switcher/install.sh --with-sleep-hook` (`/usr/lib/systemd/system-sleep/mbp-gpu-switcher`), `mbp-gpu-helper pre-suspend` powers the dGPU `OFF` cleanly before S3 (avoiding `amdgpu pci_pm_resume() -> ring gfx test failed (-110)`), and `resume-apply` wakes it cleanly after resume via `apple-gmux-mbp115` (`53 ms` PCI ready, pristine `01:00.0` / `01:00.1` restored, `UVD` + `VCE` OK, **zero `CORB` / `ring gfx` errors**, `glxinfo -B` OpenGL 4.6 ACO `2048MB`, `IRQ 68: 147 → 204`, clean switch back to `auto` / `0W`).

---

## Known Benign Quirks (`MacBookPro11,5`, `amdgpu.dc=0`)
- `gpu_busy_percent` returns `Operation not supported` under `amdgpu.dc=0` — the extension displays temperature (`°C`), VRAM (`used/total MB`), `sclk` (`MHz`), DPM level, external displays, and active apps instead.
- A known upstream `WARNING: amdgpu_irq_put` in `dce_v6_0_hw_fini` may appear on `ON → OFF`; it is harmless and does not affect stability or subsequent wakes.
- After S3 resume, `sysfs power_state` can briefly read `D0` while the card is actually powered off — `mbp-gpu-helper` and `mbp-gpu-sync` check `vgaswitcheroo != off` **and** `power_state == D0` **and** `current_link_speed != Unknown`.
- Out-of-tree DKMS modules print a `tainting kernel` / signature warning if not MOK-signed; harmless with Secure Boot disabled.

---

## Test on Other MacBook Pros (with or without an AI Agent!)

Have a `MacBookPro10,1`, `11,3`, `13,3`, or `14,3`? Run the safe probe and open a **Hardware Report** Issue:
```bash
sudo bash tools/probe-gmux-power.sh --report --power-off-after
```

**Using an AI coding agent** (Antigravity, OpenCode, Claude Code, Codex, Cursor)?
- Point it at this repo — it automatically picks up [`AGENTS.md`](AGENTS.md) / [`CLAUDE.md`](CLAUDE.md).
- Or copy [`skills/macbook-gpu-port/SKILL.md`](skills/macbook-gpu-port/SKILL.md) into your agent's skills directory and ask:
  > *"Use `macbook-gpu-port` to safely measure my MacBook Pro's `gmux` wake timing and help me draft a hardware report or minimal PR."*

PRs and Issues are reviewed **in batches roughly every 1–3 months** — see [`CONTRIBUTING.md`](CONTRIBUTING.md).

---

## Credits & License
Licensed under **`GPL-2.0-only`** — see [`LICENSE`](LICENSE).

This project builds on upstream Linux `apple-gmux.c` and community patches by:
- **Seth Forshee** (Canonical Ltd.)
- **Andreas Heider**
- **Lukas Wunner**
- **Orlando Chamberlain** / [`t2linux/linux-t2-patches`](https://github.com/t2linux/linux-t2-patches) (`2009-apple-gmux-allow-switching-to-igpu-at-probe.patch`)
- **Kerem Karabay** (upstream `apple-gmux` / T2 MMIO work)

See [`patches/README.md`](patches/README.md) for how to help submit `0001-apple-gmux-wait-dgpu-pci-ready.patch` to `platform-driver-x86@vger.kernel.org`.

## Support (Optional)
No donation link is enabled yet (see the commented template in [`.github/FUNDING.yml`](.github/FUNDING.yml)). If this project saves you hours, a star or an anonymized hardware report from another MacBook Pro helps the most! Any future optional tips are strictly gratitude — never a support SLA.
