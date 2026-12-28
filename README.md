# MacBookPro11,5 Live GPU Switching, Thunderbolt Auto-Wake & S3/Thermal Fix on Linux (Mid 2015 MacBook Pro 15" — Iris Pro 5200 + AMD R9 M370X)

**English** · [Русский](README.ru.md) · [中文](README.zh-CN.md) · [Español](README.es.md)

**True macOS-style, zero-reboot hybrid discrete GPU switching (`D3cold 0W ↔ active D0`), automatic Thunderbolt 2 / MiniDP / HDMI external monitor hotplug wake, clean S3 deep sleep/resume, and SMC `BD_PROCHOT` thermal fix on MacBook Pro (Retina, 15-inch, Mid 2015, `A1398`, `MacBookPro11,5`: Intel Iris Pro 5200 + AMD Radeon R9 M370X 2GB / Venus XT) under Linux (Arch Linux, CachyOS, Omarchy, Fedora, Ubuntu).**

### What's New in `v2.2.1`
- **Full `amdgpu.dc=1` hybrid support (`D3cold 0W` + zero open-race crashes, `apple-gmux-mbp115` `2.2.1`):**
  - **Eliminates `DRM_SWITCH_POWER_CHANGING` open-race on `dc=1` hotplug (zero `amdgpu` offsets):** Clears `DRM_SWITCH_POWER_CHANGING (2) → DRM_SWITCH_POWER_DYNAMIC_OFF (3)` during `RPM_RESUMING`/`RPM_SUSPENDING` across `gmux_set_discrete_state(ON)`, `amdgpu_device_resume`, and `amdgpu_device_prepare`, so `drm_open_helper()` reaches `pm_runtime_get_sync()` instead of failing with `-EINVAL` (fixes black external monitors / `Failed to reopen '/dev/dri/card2': InvalidArgs`). A `kretprobe` on `amdgpu_pmops_runtime_suspend` restores `DRM_SWITCH_POWER_ON (0)` if `prepare`/`suspend` fails.
  - **`disable_muxed_edp=1` now works under both `dc=0` and `dc=1`:** Keeps `card2-eDP-2` suppressed when the internal panel is on Intel (legacy `DPMS_OFF` write stays guarded by `!is_atomic`), unlocking `D3cold` (`0W`) under `amdgpu.dc=1`.
- **Upstream `si_dpm` AC↔DC flicker & post-S3 `305/305 MHz` lockup fixes (BTF-generated offsets):**
  - New `gen-si-dpm-offsets.sh` extracts exact `amdgpu_device` offsets via `pahole --btf_base` at build time (supports `.ko`/`.zst`/`.xz`/`.gz`; degrades gracefully if `pahole`/BTF is missing). Verified compiling cleanly on both `7.4.0-6-cachyos` (`LLVM=1`) and `6.18.68-1-cachyos-lts` (`gcc`).
  - `si_dpm_fix_dc_mclk=1` (`0644`): keeps `MCLK=112500` (`vddci=900 mV`, `vddc>=900 mV`) across AC↔DC while `num_display > 0` (`si_dpm_fix_dc_sclk=0` default). Paired with `mbp-gpu-helper` keeping `power_dpm_state=balanced` on `AC=0` when external displays are connected — **eliminates MagSafe plug/unplug flicker** (verified live: `zero flicker`).
  - `si_dpm_s3_ac_resync=1` (`0644`, guarded against `CONFIG_CFI`/`CONFIG_CFI_CLANG`): calls `amdgpu_pm_acpi_event_handler()` after S3 resume while `RPM_ACTIVE`, preventing post-S3 `305/305 MHz` lockups (post-S3 `AC=1` verified back at `80000/112500`).
- **Hardened module lifecycle & unified global test suite (`tools/mbp-gpu-test.py`):**
  - Hardened `gmux_remove()` shutdown order, `gmux_px_applied` reset on `MODULE_STATE_GOING`, and clean `(int)` return check in `gmux_rt_susp_ret`.
  - Added **`tools/mbp-gpu-test.py`** (`--quick`, `--hw`, `--visual`, `--overview`, `--all`, `--manual-swipe`): one portable, zero-hardcoding Python + OpenGL 3.3/GLES 3.0 verification & FPS pacing suite anyone can run (multi-monitor scenes, real 3-finger Overview swipe recording via `tracefs`, `D3cold` blocker diagnostics, and GitHub-ready `.md` + `.json` reports).
- **Honest status on animations & Issue `#1`:**
  - Switching to `amdgpu.dc=1` with `v2.2.1` makes day-to-day UI, windowed apps, and smooth scrolling noticeably smoother (measured on triple-display `eDP-1 + LG 4K + Mi 2K` on battery `AC=0`: `57.8–59.3 FPS` on `900×600` GSK cards, `52.4–53.3 FPS` fullscreen motion+shadows and `45.9–57.1 FPS` smooth scrolling on external monitors).
  - **Still being researched ([Issue `#1`](https://github.com/bebe777kibb/macbookpro11-5-live-gpu-linux/issues/1)):** Heavy full-screen and complex system animations across multiple monitors (like **GNOME Overview**, especially with Blur my Shell enabled) still drop to **`~20–28 FPS` (Blur ON) / `~28–38 FPS` (Blur OFF)** on battery in `Auto (0W)` hybrid mode due to the cross-GPU `i915 → AMD` scanout copy cost. Research continues for a clean, portable solution that preserves `0W` idle.

<details>
<summary>Previously in <code>v2.1.1</code> (Race-Free PM Refcount Guard)</summary>
- **Race-free `amdgpu_display_crtc_set_config()` `pm_runtime` refcount guard (`apple-gmux-mbp115` `2.1.1`):**
  - **Root cause fixed:** In `v2.0.0–v2.1.0`, the self-adapting `kretprobe` compared `usage_count` across the full `~150 ms` `amdgpu_display_crtc_set_config()` call. If another OpenGL/3D process rendering on AMD (e.g. a GPU-accelerated terminal, game, or `gpu-run` app) finished an ioctl and dropped a short-lived `pm_runtime` ref mid-modeset during monitor unplug, `cnt_after < cnt_before` produced a false negative and skipped releasing upstream `amdgpu`'s leaked display ref — pinning AMD in `D0` even after closing all apps or switching to Intel-only mode until reboot.
  - **Fix:** Paired `amdgpu_display_crtc_set_config()` with a lightweight `kretprobe` on `drm_crtc_helper_set_config()` so `post_cnt` is sampled immediately after the helper returns (`~150 ms → ~150 ns` window), added a sticky `gmux_disp_leak_confirmed` latch for the loaded `amdgpu.ko` (`0 ns` race window on all subsequent unplugs, reset on `MODULE_STATE_GOING`, still a no-op on future fixed kernels), and added an early-bail guard if `pm_runtime_get_sync() < 0` exits before the helper runs.
  - **Also verified live on 4K@60Hz (`LG HDR 4K`, `DP-4`):** `0.75–0.88 s` cold `0W` wake to Mutter GBM (`0.65–0.74 s` kernel HPD), `74–75 ms` unplug detection, clean return to `D3cold` (`0W`) in `2.7–2.9 s`.

</details>

<details>
<summary>Previously in <code>v2.1.0</code> (Sub-1s Wake & Native Intel Prompt)</summary>

- **Sub-1-second Thunderbolt 2 / MiniDP wake (`0.92 s` from `0W` `D3cold`) & 6.2× faster `amdgpu` boot (`0.19 s`):**
  - **Muxed-away `card2-eDP-2` spin-wait fix (`disable_muxed_edp=1`):** When the internal Retina panel is on Intel (`force_igd=1`), silences DRM HPD/connector probing on the dGPU's inactive `eDP-2` (`polled=0`, `DRM_FORCE_OFF`; auto-restores on `gmux_switchto(DIS)`), eliminating `amdgpu_atombios_encoder_set_edp_panel_power()`'s `300 ms` `mdelay(1)` spin-wait + `~240 ms` AUX timeout on every wake, hotplug, and compositor `GETCONNECTOR`.
  - **Safe legacy `UVD`/`VCE` codec skip (`skip_dgpu_codecs=1`, zero kernel taint, zero GRUB edits):** Boot-only `kprobe` on `amdgpu_device_ip_block_add` (disarmed at `MODULE_STATE_LIVE`, triple-guarded by DMI + exact dGPU probe task + `copy_from_kernel_nofault()` checking both `(type, major, minor)` and `"uvd_v3_1"`/`"vce_v1_0"`) skips legacy AMD video codecs since Intel `i965` handles VA-API — saving `~660 ms` on every wake & boot and eliminating `VCE busy` warnings (re-enable anytime via `apple_gmux.skip_dgpu_codecs=0`).
  - **Zero-collision HPD path + `2000 ms` autosuspend:** Removed dead `150 ms` pre-probe sleep, prevented `gmux_dpms_sanitize` from contending with `gmux_hotplug_work_fn` over `mode_config.mutex`, refined PCIe polling (`usleep_range(3000, 5000)` → `46–51 ms` ready), and tuned `runpm_autosuspend_ms=2000` (cutting ~1 s off every power-off with 3× headroom over Mutter teardown).
- **Native OS External Display Notification in Intel-only Mode (`mbp-gpu-sync` + `probe_displays`):**
  - Plugging a Thunderbolt / MiniDP / HDMI cable while strictly in **Intel (`0W`)** mode shows a native desktop notification (`org.freedesktop.Notifications` — follows GNOME/KDE/Hyprland theme, auto-localized in **English, Russian, Chinese, Spanish**) with one-click **`Switch to Auto & Enable`** (single atomic `pkexec set-mode auto --probe` → kernel `probe_displays=1` → **`0.98 s`** to live monitor) and **`Ignore`** (clean plug/unplug state machine — no duplicate prompt on unplug, auto-dismisses if unplugged while visible).
- **Zombie Connector Fix for Rapid `DP-3 ↔ DP-4` Port Swaps:** `gmux_dpms_sanitize_work_fn` now checks for an actively enabled CRTC rather than only `!conn->encoder`, guaranteeing `D3cold` (`0W`) even when moving a Thunderbolt cable rapidly between ports mid-teardown.

</details>

<details>
<summary>Previously in <code>v2.0.0</code> (Foundation)</summary>

- **Native kernel `AMDGPU_RUNPM_PX` (`D3cold 0W`, `DynOff ↔ DynPwr`) without recompiling `amdgpu.ko`** + hardware `GMUX_INTERRUPT_STATUS_HOTPLUG` auto-wake (`hotplug_wake=1`).
- **Zero-`pkexec` `gpu-run` offload**, **Boot/GDM `TakeDevice` grace**, self-adapting `amdgpu_display_crtc_set_config()` `pm_runtime` refcount leak guard, and **optional GPU + VRM + CPU fan controller (`--with-fan-ctl` → `mbp-fan-ctl`)** fixing Apple SMC `BD_PROCHOT` (`800 MHz` CPU / `200 MHz` iGPU throttle).

</details>

> **Scope note:** The internal Retina eDP panel stays on **Intel Iris Pro 5200** (`force_igd=1` + `mbp115-ddi4`), while **AMD Radeon R9 M370X** dynamically sleeps in `D3cold` (`0W`) and wakes live with zero reboot for external displays (Thunderbolt 2 / MiniDP / HDMI), `gpu-run`, and `DRI_PRIME`. It does not live-mux the built-in panel away from `i915` while Wayland is running.
>
> **Disclaimer (`GPL-2.0-only`, AS-IS):** Verified **only** on a single physical `MacBookPro11,5` (**Intel Core i7-4870HQ**, `Linux 7.4.0-3-cachyos`, GNOME Shell `51.2` Wayland; the BTO **Core i7-4980HQ** `MacBookPro11,5` shares the exact same logic board, Iris Pro 5200, R9 M370X, and `gmux` v4.0.20). Out-of-tree kernel modules carry risk — always keep a stock fallback kernel in your bootloader menu. See [`DISCLAIMER.md`](DISCLAIMER.md).

---

## Measured Live Results (`MacBookPro11,5`, `v2.2.1`)

### `v2.2.0` Verification Highlights (`7.4.0-6-cachyos`, `amdgpu.dc=1`)
- **Cold `gpu-run glxinfo -B` from `D3cold` (`0W`, zero `pkexec`):** `918 ms` → `R9 M370X (2048MB, radeonsi/ACO)`
- **Hotplug wake (dual external `LG 4K + Mi 2K`):** `46 ms` PCIe ready, `0` `Failed to reopen` / `InvalidArgs` / `SIGSEGV`
- **MagSafe `AC↔DC` flicker guard (`si_dpm_fix_dc_mclk=1` + `balanced` on `AC=0`):** `AC=1` `80000/112500` · `AC=0` `30500/112500` (`vddci=900 mV`) · **zero flicker**
- **S3 `deep` sleep & AC/DC resync:** `19 s` open-lid RTC sleep (bounce guard active), `gmux-runpm: resynced amdgpu AC/DC DPM state after S3`, post-S3 `AC=1` `80000/112500`, closed-lid wake clean
- **Build check:** `0` warnings / `0` errors on both `7.4.0-6-cachyos` (`LLVM=1` + BTF) and `6.18.68-1-cachyos-lts` (`gcc` + BTF)
- **Animation pacing (triple-display `eDP-1 + LG 4K + Mi 2K`, `AC=0` battery, `amdgpu.dc=1`):**
  - `900×600` inner GSK cards: **`57.8–59.3 FPS`** (`p95 = 16.8 ms`, `2–5` drops)
  - External fullscreen motion+shadows: **`52.4–53.3 FPS`** (`eDP-1`: `40.2 FPS`)
  - External smooth scroll: **`45.9–57.1 FPS`** (`eDP-1`: `42.4 FPS`)
  - GNOME Overview (heavy multi-screen system animation, `AC=0`): **`20.0–28.2 FPS` (Blur ON)** / **`27.7–38.0 FPS` (Blur OFF)** *(still under investigation in Issue `#1`)*

### Speedup Comparison (`v2.0.0` → `v2.1.1+`, measured via `journalctl -o short-precise`)

| Scenario | `v2.0.0` | `v2.1.1` | Improvement |
| --- | --- | --- | --- |
| `amdgpu` driver initialization at boot | `1.18 s` | **`0.19 s`** | **6.2× faster** |
| Thunderbolt 2 / MiniDP plug-in from `0W` (`Auto` → Mutter GBM) | `~3.0 s` | **`0.75–0.92 s`** (`0.65–0.77 s` kernel HPD) | **3× faster** |
| Intel-only prompt **`Switch to Auto & Enable`** → Mutter GBM | `3.21 s` *(two `pkexec`)* | **`0.98 s`** *(1 click, 1 `pkexec`)* | **3.3× faster** |
| Kernel cable unplug detection (`gmux-hotplug`) | `589 ms` | **`31–75 ms`** | **8–19× faster** |
| Return to `D3cold` (`0W`) after CRTC off / `gpu-run` | `~3.6–5.0 s` | **`2.0–2.8 s`** | **~1.5–2× faster** |
| Cold `gpu-run glxinfo -B` from `D3cold` (`0W`, zero `pkexec`) | `1.19–1.34 s` | **`0.87 s`** (`46–51 ms` PCI ready) | **~1.4–1.5× faster** |
| Rapid `DP-3 ↔ DP-4` swap or unplug under active AMD 3D load | Could leak PM ref / stay `D0` | **`D3cold` (`0W`) reliably (0 ns latched race window)** | **Fixed** |
| `VCE busy` kernel warnings on wake | Present | **0** *(override: `skip_dgpu_codecs=0`)* | **Eliminated** |

### Overall Before vs. After (Stock Linux vs. `v2.1.1`)

| Metric | Before (stock `apple-gmux` + `mbpfan`) | After (`v2.1.1`: `apple-gmux-mbp115` + `mbp-fan-ctl`) |
| --- | --- | --- |
| Hardware PCIe Gen 3 x8 link ready (`01:00.0` + `01:00.1`) | Race (~6 ms GPE while link dead) | **`46–51 ms`** (`gpu=0x68211002 aud=0xaab01002`) |
| Idle dGPU state with GNOME 51 Wayland holding `card2` | Stuck `D0` (~8–12W) or `OFF` broke external monitors | **`D3cold` (`0W`, `DynOff`)** — `5004/5000 ms` zero-wake verified |
| Thunderbolt 2 / MiniDP plug-in from `0W` (`D3cold`) | Black screen / no auto-wake | **`0.75–0.92 s`** to Mutter GBM → `3840×2160 @ 60 Hz` & `2560×1440 @ 164.96 Hz` (DP 1.2 HBR2) |
| Intel-only mode external cable plug-in | Silent failure (manual mode switch + replug needed) | **Native OS banner (`en`/`ru`/`zh`/`es`)** → 1-click **`0.98 s`** wake or `Ignore` |
| `gpu-run glxinfo -B` from cold `0W` (zero `pkexec`) | `atombios` hang / `Cannot create addrlib` | **`0.87 s`** → `R9 M370X (2048MB, OpenGL 4.6 ACO)` → `0W` in `2.2 s` |
| CPU clock under active AMD dGPU load | Clamped **`800 MHz`** (SMC `BD_PROCHOT`, iGPU `200 MHz`) | **`3700 MHz`** turbo (`PROCHOT_NOW=0`), silent `2160/2000 RPM` on Intel idle |
| Overnight S3 `deep` sleep (`6.5 h` real-world test) | `CORBRP=65535`, `ring gfx -110`, hot lid on TB2 | **`−0.47%` battery (`~0.07%/h`)**, **0 spurious wakes**, **0 errors** |
| Live mode switching (`Auto ↔ Intel ↔ AMD`) | Required reboot (`0xbb/gpu-switch`) | **Instant live**, zero reboot |

---

## Exact Errors & Symptoms Fixed (Search Index)

If you hit any of these in `dmesg`, `journalctl`, or daily use on a dual-GPU MacBook Pro (`A1398`, `MacBookPro11,5`, `i7-4870HQ` / `i7-4980HQ`, `1002:6821`, `1002:aab0`, `apple-gmux`, `vga_switcheroo`, `vgaswitcheroo`) under Arch Linux, CachyOS, Omarchy, Fedora, or Ubuntu:

- `Unable to change power state from D3cold to D0, device inaccessible` / `D3hot to D0`
- `[drm:atom_op_jump [amdgpu]] *ERROR* atombios stuck in loop for more than 20secs aborting`
- `amdgpu asic init failed` / `ring gfx test failed (-110)` / `GPU Recovery Failed: -110`
- `MESA: error: amdgpu: Cannot create addrlib.`
- `ring sdma1 timeout` / `ASIC reset failed -22`
- `snd_hda_intel 0000:01:00.1: CORB reset timeout#2, CORBRP = 65535`
- `Cache Line Size: 1020 bytes` / `MaxPayload 16384 bytes` on `01:00.1` after S3 resume
- `Failed to open gpu '/dev/dri/card2': Invalid argument` (blank external Thunderbolt/MiniDP/HDMI monitor)
- External Thunderbolt / MiniDP display does not auto-wake when AMD dGPU is off (`vgaswitcheroo OFF`)
- AMD dGPU stuck in `D0` / refuses runtime suspend (`amdgpu_pmops_runtime_checks` `-EBUSY`, `amdgpu_display_crtc_set_config` refcount leak, `SOUND_POWER_SAVE_ON_PRF=0`, or `current_link_speed` wake loop)
- Severe lag / CPU stuck at `800 MHz` (`798 MHz`) & Intel iGPU at `200 MHz` while AMD GPU is active (**Apple SMC `BD_PROCHOT`** triggered by CPU-only `mbpfan`)
- MacBook Pro heats up in sleep with lid closed and Thunderbolt monitor connected (`PEG1` wakeup)
- `MODE_CLOCK_HIGH` (black internal `2880x1800@60Hz` Retina screen on Intel `i915` — fixed by `mbp115-ddi4`)

---

## Root Causes Solved (Proven by `dmesg`, `lspci`, `ftrace`, and Intel Haswell MSRs)

1. **Power-on PCIe readiness race (`apple-gmux.c`):** Stock `gmux_set_discrete_state()` writes `0x01 → 0x03` to `GMUX_PORT_DISCRETE_POWER` (`0x50`) and returns after ACPI GPE (~6 ms), while the PCIe Gen 3 link + `01:00.0` + `01:00.1` take **39–55 ms** to appear. `amdgpu` calls `pci_set_power_state(D0)` against `0xffffffff` → 20 s `atombios` hang → broken `card2`. Also re-writing `0x01` while already `0x03` drops power back to `0xffffffff`.
2. **S3 `0xffffffff` PCI config corruption on companion audio (`01:00.1`):** Entering S3 with dGPU powered off lets `pci_pm_suspend_noirq()` save `0xffffffff` garbage into `01:00.1` (`BAR0=0xffffc004`, `CLS=0xff`, `MaxPayload=16384`, `ExtSynch+`, `ParErr+`). Restoring it after wake triggers `CORBRP=65535`, PCIe `FatalErr+`, and `amdgpu ring gfx timeout`. Fixed by caching pristine `pci_saved_state` for both `01:00.0` and `01:00.1` before first power-off and restoring it before drivers touch the endpoints.
3. **External displays broken by static `vgaswitcheroo OFF`:** Booting with `echo OFF` stops Mutter from opening `/dev/dri/card2` at login, and synthetic `udev` hacks freeze Wayland. Fixed by `runpm_px=1` (one-shot `kprobe` on `amdgpu_pci_probe` setting `AMD_IS_PX` with zero `amdgpu.ko` recompilation) + `hotplug_wake=1` (catches `GMUX_INTERRUPT_STATUS_HOTPLUG` on ACPI `gpe16` and wakes AMD via `pm_runtime_get_sync()`). Also fixes the `t2linux` `force_igd` bug that flipped `GMUX_PORT_SWITCH_EXTERNAL (0x40)` to `IGD` instead of `DIS`.
4. **Two upstream `amdgpu.dc=0` runtime PM bugs (Linux 6.7–7.4+):**
   - `amdgpu_display_crtc_set_config()` leaks `usage_count += 1` when disabling the last CRTC → fixed by a race-free self-adapting `kretprobe` paired with `drm_crtc_helper_set_config()` post-helper sampling + sticky `gmux_disp_leak_confirmed` latch (safe even under concurrent OpenGL/3D AMD load during unplug; automatically becomes a no-op once upstream fixes it).
   - Newly initialized / post-resume / post-S3 disconnected connectors default to `DRM_MODE_DPMS_ON`, causing `amdgpu_pmops_runtime_checks()` to return `-EBUSY` → fixed by `gmux_dpms_sanitize_work_fn` (with `RPM_RESUMING` retry and `system_percpu_wq` on Linux ≥ 6.18).
5. **Hidden `D3cold` blockers in userspace & TLP:**
   - TLP `SOUND_POWER_SAVE_ON_PRF=0` pins `01:00.1` audio `active` on AC, blocking `01:00.0` via PCI `devlink` → fixed by `ensure_hda_power_save()` + `SOUND_POWER_SAVE_ON_PRF=1`.
   - Reading `/sys/bus/pci/devices/0000:01:00.0/current_link_speed` calls `pci_config_pm_runtime_get()`, waking a `D3cold` GPU back to `D0`! Both `mbp-gpu-helper` and `mbp-gpu-sync` guard all sysfs reads when suspended/idle.
   - `runpm_autosuspend_ms=2000` stays 3× above `gnome-shell`'s `~645 ms` GBM teardown while cutting ~1 s off every power-off.
6. **Hidden `~1.2–1.7 s` wake latency in upstream `amdgpu` (`eDP-2` spin-wait + legacy `UVD`/`VCE`):**
   - With the internal Retina panel on Intel (`eDP-1`), `amdgpu_connector_dp_detect()` on inactive `card2-eDP-2` spins `for (i=0; i<300; i++) mdelay(1)` in `amdgpu_atombios_encoder_set_edp_panel_power()` + `~240 ms` DPCD AUX timeout (`~540 ms` per probe, hit 2–3× per wake) → eliminated by `disable_muxed_edp=1`.
   - `uvd_v3_1` (`~380 ms`) + `vce_v1_0` (`~283 ms` + `VCE busy` warning) spin in `mdelay(10)`/`mdelay(100)` on every wake even though Intel `i965` handles VA-API → safely skipped on the quirked dGPU via `skip_dgpu_codecs=1` (override with `apple_gmux.skip_dgpu_codecs=0`).
7. **Boot/GDM `TakeDevice(/dev/dri/card2)` `-EINVAL` race:** Letting AMD enter `D3cold` on the GDM login screen races with VT-switch on login. `boot-apply` keeps `power/control="on"` through Plymouth/GDM (with a 60 s unattended fallback timer) until `mbp-gpu-sync` calls `session-ready` after the desktop owns `card2`.
8. **Apple SMC `BD_PROCHOT` (`800 MHz` CPU / `200 MHz` iGPU lag under AMD load):** Proven via Haswell MSRs `0x690` / `0x6B0` / `0x19C` / `0x1B1`: stock CPU-only `mbpfan` locks `applesmc` fans in manual mode at `2160 RPM` while AMD heats `TG0D` (`67°C`), `TG0P` (`59.2°C`), and `Th2H` (`54°C`), tripping Apple SMC's hardware `BD_PROCHOT` failsafe. `mbp-fan-ctl` monitors `coretemp` + `applesmc` GPU/VRM/heatsink diodes (never poking `amdgpu` PCI/hwmon → zero `D3cold` wakes) and ramps smoothly before `TG0P` approaches `59°C`.

> [!CAUTION]
> - **NEVER unbind `snd_hda_intel` (`0000:01:00.1`) while the dGPU is in `D3cold` / `0xffffffff`** — `azx_remove()` hangs shutdown/reboot in uninterruptible `D`-sleep.
> - **NEVER read `0000:01:00.0/current_link_speed` while `runtime_status != active`** — the kernel wakes the GPU out of `D3cold` on every read.

---

## How This Compares to Other 2026 Projects

| Project / Patch Series | Target Hardware | Approach | Key Difference vs `macbookpro11-5-live-gpu-linux` `v2.1.1` |
| --- | --- | --- | --- |
| **`macbookpro11-5-live-gpu-linux`** (`v2.2.1`) | `MacBookPro11,5` (`Iris Pro 5200` + `R9 M370X`) | Native `AMDGPU_RUNPM_PX` (`D3cold 0W`) + `dc=1` open-race guard + BTF `si_dpm` AC/DC & S3 fixes + sub-1s HPD auto-wake + `eDP-2`/codec skip + PCIe wake-wait + S3 PCI restore + `mbp115-ddi4` + `mbp-fan-ctl` + `mbp-gpu-test.py` | **True macOS-style zero-reboot hybrid (`D3cold 0W ↔ active D0`), `dc=1` & `dc=0` supported, zero MagSafe flicker, `0.75–0.92 s` wake, `0.07%/h` cold S3, and SMC `BD_PROCHOT` thermal fix** |
| [`0xbb/gpu-switch`](https://github.com/0xbb/gpu-switch) | Dual-GPU Intel MacBook Pros | Writes `gpu-power-prefs` EFI NVRAM variable | Next-boot only (requires reboot to switch) |
| [`mangelajo/macbook-linux-fixes`](https://github.com/mangelajo/macbook-linux-fixes) | `MacBookPro11,5` (Fedora, KDE Plasma 6) | `gpu-switch` EFI var + `dgpu-off.service` + sleep fixes + KDE tray widget | Next-boot switching only; dGPU stays off until reboot |
| [`bbatchelder/macbookpro11-5-intel-efi`](https://github.com/bbatchelder/macbookpro11-5-intel-efi) | `MacBookPro11,5` | EFI helper switching eDP to Intel & setting 4 lanes (`0x81 → 0x91`) pre-Linux | Boot-time EFI handoff only |
| Linux commit `5b56ede88031` | `MacBookPro11,5` (`SI` / `R9 M370X`) | `drm/amdgpu: reset SI ASIC on MacBookPros with VRAM at 0` | Does not fix `apple-gmux` PCIe wake race, `AMDGPU_RUNPM_PX`, HPD auto-wake, or `amdgpu.dc=0` runtime PM refcount/DPMS bugs |

---

## Tested Compatibility Matrix

| Model | GPU Pair | gmux Type | Status |
| --- | --- | --- | --- |
| **`MacBookPro11,5`** (Mid 2015 15", `A1398`) | Iris Pro 5200 (`8086:0d26`) + R9 M370X (`1002:6821`) | `indexed` v4.0.20 | **Verified working** on Core `i7-4870HQ` (`Linux 7.4.0-3-cachyos`, BIOS `489.0.0.0.0`, Mesa `26.3.3`, GNOME `51.2`); same logic board/GPU/gmux as BTO `i7-4980HQ` |
| `MacBookPro10,1` / `11,3` | Intel HD 4000 / Iris Pro + NVIDIA GT 650M / 750M | `indexed` | **Untested** — help wanted (`probe-gmux-power.sh --report`) |
| `MacBookPro13,3` / `14,3` | Intel HD 530 / 630 + AMD Radeon Pro 450–560 | `indexed` | **Untested** — help wanted (`probe-gmux-power.sh --report`) |
| `MacBookPro15,1+` (T2) | Intel UHD 630 + AMD Radeon Pro | `T2` MMIO | **Out of scope** — see [t2linux](https://github.com/t2linux/linux-t2-patches) |
| Apple Silicon (`M1`+) | Unified SoC | None | **Not applicable** |

Reference stack: **Intel Core i7-4870HQ** *(identical board to BTO `i7-4980HQ`)*, 16 GB RAM, `apple_gmux` I/O `0x0700–0x07fe`, fallback kernel `linux-cachyos-lts 6.18.68-1`, `LIBVA_DRIVER_NAME=i965`, cmdline `apple_gmux.force_igd=1 intel_iommu=off amdgpu.dc=0`, initramfs `MODULES=(apple-gmux mbp115_ddi4 i915)` + `softdep i915 pre: apple-gmux mbp115_ddi4`.

---

## Repository Layout

- **`patches/0001-apple-gmux-wait-dgpu-pci-ready.patch`** — Minimal upstream-submittable DMI-guarded PCIe wake-wait + S3 PCI restore fix (`platform-driver-x86@vger.kernel.org`).
- **`patches/0002-apple-gmux-force-igd.patch`** — Optional `force_igd` + `vga_set_default_device()` patch (credits `t2linux/linux-t2-patches`).
- **`patches/0003-apple-gmux-runpm-px-hotplug-wake.patch`** — Native `AMDGPU_RUNPM_PX` (`D3cold 0W`), sub-1s HPD auto-wake + `probe_displays`, muxed `eDP-2` spin-wait fix, safe `UVD`/`VCE` skip, `amdgpu.dc=0` refcount/DPMS guards, and `force_igd` external mux fix (`0001 + 0002 + 0003` matches `dkms/apple-gmux-mbp115/apple-gmux.c` byte-for-byte).
- **`dkms/apple-gmux-mbp115/`** — DKMS v2.2.1 module (`AUTOINSTALL="yes"`, auto-detected `clang LLVM=1`, BTF offset generator `gen-si-dpm-offsets.sh`).
- **`dkms/mbp115-ddi4/`** — DKMS early `DDI_A_4_LANES` workaround (`0x64000` bit 4) for `MODE_CLOCK_HIGH`.
- **`tools/mbp-gpu-test.py`** — Unified, portable verification, multi-monitor OpenGL benchmark & Overview (`--manual-swipe`) suite (`--quick`, `--hw`, `--visual`, `--overview`, `--all`) outputting anonymized `.md` + `.json` reports.
- **`tools/probe-gmux-power.sh`** — Safe universal timing probe (zero driver unbinds) with anonymized `--report` mode.
- **`gpu-switcher/`** — Portable user + root live switcher stack:
  - `helper/mbp-gpu-helper` (v4, `AMDGPU_RUNPM_PX` + GDM grace + classic fallback, dynamic PCI/DRM/AC/audio discovery)
  - `bin/mbp-gpu-sync` (event-driven daemon, `AF_NETLINK` `GMUX_EVENT=HOTPLUG`/`POWER`, `<1 ms` local refresh, 0 `pkexec` spam)
  - `bin/gpu-run` (zero-`pkexec` native runtime-PM wake for one command)
  - `bin/dgpu` CLI (`status|on|off|auto|integrated|discrete|check-displays|run`)
  - `fan-ctl/mbp-fan-ctl` + `mbp-fan-ctl.service` (optional GPU + VRM + CPU aware fan controller preventing SMC `BD_PROCHOT`)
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
If booting with `force_igd=1` gives a black internal Retina panel:
```bash
sudo bash tools/install-ddi4-dkms.sh
```
Add `softdep i915 pre: apple-gmux mbp115_ddi4` in `/etc/modprobe.d/mbp115-gpu.conf`, include `apple-gmux mbp115_ddi4 i915` in your initramfs, and rebuild initramfs.

### 3. Install `apple-gmux-mbp115` DKMS (`v2.2.1`)
Make sure kernel headers are installed **and** a stock fallback kernel exists in your bootloader menu:
```bash
sudo bash tools/install-gmux-dkms.sh
```
*(Upgrading from `v2.2.0`, `v2.1.1`, `v2.1`, `v2.0`, or `v1.0` is automatic. `pahole` is recommended for BTF `si_dpm` offset extraction; if unavailable, the module compiles and degrades gracefully. On distros where R9 M370X binds to `radeon`, add `radeon.si_support=0 amdgpu.si_support=1` to your kernel cmdline. `amdgpu.dc=1` is now supported cleanly in `v2.2.1`, and `amdgpu.dc=0` remains supported.)*

### 4. Install the Live Switcher Stack, Sleep Hook & Optional Fan Controller
```bash
# Recommended on MacBookPro11,5 (adds S3 sleep hook + GPU/VRM-aware mbp-fan-ctl):
sudo bash gpu-switcher/install.sh --with-sleep-hook --with-fan-ctl
```
On GNOME Wayland, log out & back in once (or reboot to load the new DKMS module), then enable:
```bash
gnome-extensions enable gpu-switcher@mbp115-live-gpu
```

### 5. Recommended Companion Settings (TLP, Sleep & External Monitors)
- **If you use TLP:** set `SOUND_POWER_SAVE_ON_PRF=1` (matching `BAL`/`SAV`) and `RUNTIME_PM_DENYLIST="01:00.0 01:00.1"` in `/etc/tlp.d/` so `01:00.1` audio never blocks `01:00.0` `D3cold` on AC.
- **Prevent closed-lid heating with Thunderbolt monitors:** disable `PEG1` (Thunderbolt 2 NHI), `PEG0`, `RP03`, `RP04`, `XHC1`, and `ARPT` in `/proc/acpi/wakeup` (keeping `LID0` and `EC`), and allow clamshell mode only when **both** external display and AC power are connected.
- **High-refresh DisplayPort 1.2 monitors:** Thunderbolt 2 / MiniDP on R9 M370X is DP 1.2 (HBR2, `720.00 MHz` / `17.28 Gbps` ceiling), supporting up to `2560×1440 @ 165 Hz` (`699.5 MHz`) natively; `180 Hz` (`720.2 MHz`) exceeds DP 1.2 hardware limits.

### Verify After Reboot (Unified Global Suite)
```bash
# Fast non-interactive check (works with or without sudo):
python3 tools/mbp-gpu-test.py --quick

# Full interactive hardware + multi-monitor OpenGL + Overview suite (saves .md + .json):
sudo python3 tools/mbp-gpu-test.py --all
```

### Rollback Anytime
```bash
sudo bash gpu-switcher/rollback.sh --remove-user
sudo bash tools/rollback-gmux-dkms.sh
sudo bash tools/rollback-ddi4-dkms.sh
```

---

## Known Benign Quirks (`MacBookPro11,5`, `amdgpu.dc=0`)
- `gpu_busy_percent` returns `Operation not supported` under `amdgpu.dc=0` — the extension displays temperature (`°C`), VRAM (`used/total MB`), `sclk` (`MHz`), DPM level, external displays, and active apps instead.
- A known upstream `WARNING: amdgpu_irq_put` in `dce_v6_0_hw_fini` (unused `AMDGPU_HPD_5`) appears in `dmesg` on `runtime_suspend` / S3 suspend; it is completely harmless.
- Out-of-tree DKMS modules print an unsigned/taint notice if not MOK-signed; harmless with Secure Boot disabled.

---

## Test on Other MacBook Pros (with or without an AI Agent!)

Have a `MacBookPro10,1`, `11,3`, `13,3`, or `14,3`? Run the safe probe and open a **Hardware Report** Issue:
```bash
sudo bash tools/probe-gmux-power.sh --report --power-off-after
```

**Using an AI coding agent** (Antigravity, OpenCode, Claude Code, Codex, Cursor)?
- Point it at this repo — it automatically reads [`AGENTS.md`](AGENTS.md) / [`CLAUDE.md`](CLAUDE.md).
- Or install [`skills/macbook-gpu-port/SKILL.md`](skills/macbook-gpu-port/SKILL.md) and ask:
  > *"Use `macbook-gpu-port` to safely measure my MacBook Pro's `gmux` wake timing and help me draft a hardware report or minimal PR."*

PRs and Issues are reviewed **in batches roughly every 1–3 months** — see [`CONTRIBUTING.md`](CONTRIBUTING.md).

---

## Credits & License
Licensed under **`GPL-2.0-only`** — see [`LICENSE`](LICENSE).

Builds on upstream Linux `apple-gmux.c` and community work by **Seth Forshee** (Canonical Ltd.), **Andreas Heider**, **Lukas Wunner**, **Orlando Chamberlain** / [`t2linux/linux-t2-patches`](https://github.com/t2linux/linux-t2-patches), and **Kerem Karabay**. See [`patches/README.md`](patches/README.md) for upstream submission notes (`platform-driver-x86@vger.kernel.org`).

## Support (Optional)
No donation link is enabled yet (see [`.github/FUNDING.yml`](.github/FUNDING.yml)). A star or an anonymized hardware report from another MacBook Pro helps the most!
