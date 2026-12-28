# Kernel Patches (`apple-gmux.c`)

These three patches are intentionally split so the minimal hardware race + S3 PCI restore fix (`0001`) stays clean and independently submittable to upstream Linux (`platform-driver-x86@vger.kernel.org`):

- **`0001-apple-gmux-wait-dgpu-pci-ready.patch`** — Core upstream-ready fix (`+226` lines): DMI-guarded `gmux_dgpu_wait_quirks[]` table (currently only `MacBookPro11,5` enabled). Skips `0x01` if already alive (`0x03` + valid PCI ID), caches pristine `pci_saved_state` for both dGPU and companion audio before power-off, polls until PCI config responds + sleeps `settle_ms` (`30 ms`), and reloads/restores pristine PCI state after S3 so `pci_pm_suspend_noirq()` `0xffffffff` garbage cannot trigger `CORBRP=65535` or post-S3 `ring gfx timeout`.
- **`0002-apple-gmux-force-igd.patch`** — Optional `force_igd` module parameter + `vga_set_default_device()` + `pci_dev_put()`, based on `t2linux/linux-t2-patches` (`2009-apple-gmux-allow-switching-to-igpu-at-probe.patch`). Skip this if your distro kernel already carries `force_igd`.
- **`0003-apple-gmux-runpm-px-hotplug-wake.patch`** — `v2.2.0` native macOS-style runtime PM, `dc=1` open-race guard, BTF-offset `si_dpm` fixes, sub-1s external display auto-wake, and latency optimization layer:
  - `runpm_px=1`: boot-only `kprobe` on `amdgpu_pci_probe` setting `AMD_IS_PX` (enables native `AMDGPU_RUNPM_PX` `DynOff ↔ DynPwr`, `D3cold 0W` idle without recompiling `amdgpu.ko`).
  - `skip_dgpu_codecs=1` (`0444`): boot-only `kprobe` on `amdgpu_device_ip_block_add` (disarmed at `MODULE_STATE_LIVE`, triple-guarded by DMI + exact dGPU probe task + `copy_from_kernel_nofault()` verification of `(type, major, minor)` and `"uvd_v3_1"`/`"vce_v1_0"`) skips legacy AMD video codecs (Intel `i965` handles VA-API), saving `~660 ms` per wake/boot and eliminating `VCE busy` with zero kernel taint or GRUB edits (override: `apple_gmux.skip_dgpu_codecs=0`).
  - `disable_muxed_edp=1` (`0644`): sets `polled=0` and `force=DRM_FORCE_OFF` on inactive `card2-eDP-2` under both `dc=0` and `dc=1` while the internal panel is muxed to Intel (legacy `DPMS_OFF` guarded by `!is_atomic`; auto-restored on `gmux_switchto(DIS)`), eliminating `~540 ms` spin-waits on `dc=0` and unlocking `D3cold` (`0W`) on `dc=1`.
  - `DRM_SWITCH_POWER_CHANGING` open-race guard (`v2.2.0`, zero offsets): clears `DRM_SWITCH_POWER_CHANGING (2) → DRM_SWITCH_POWER_DYNAMIC_OFF (3)` during `RPM_RESUMING`/`RPM_SUSPENDING` across `gmux_set_discrete_state(ON)`, `amdgpu_device_resume`, and `amdgpu_device_prepare`, plus a `kretprobe` on `amdgpu_pmops_runtime_suspend` restoring `ON` on failed suspend.
  - `si_dpm` AC/DC flicker & post-S3 `305/305 MHz` fixes (`v2.2.0`, build-time BTF offsets via `gen-si-dpm-offsets.sh`): `si_dpm_fix_dc_mclk=1` keeps `MCLK`/`vddci` at AC limits while `num_display > 0` (`si_dpm_fix_dc_sclk=0` default); `si_dpm_s3_ac_resync=1` (guarded against `CONFIG_CFI`/`CONFIG_CFI_CLANG`) calls `amdgpu_pm_acpi_event_handler()` after S3 resume while `RPM_ACTIVE`.
  - Hardened `gmux_remove()` shutdown order and `gmux_px_applied` reset on `MODULE_STATE_GOING`.
  - `hotplug_wake=1` (`0644`) + `probe_displays` (`0200`): catches `GMUX_INTERRUPT_STATUS_HOTPLUG` (`0x08`), emits `GMUX_EVENT=HOTPLUG`, wakes dGPU via `pm_runtime_get_sync()` with `0 ms` initial delay + progressive retries, prevents `mode_config.mutex` contention with `gmux_dpms_sanitize` via `hotplug_in_progress`, and allows on-demand kernel DRM probing via `probe_displays=1`.
  - Race-free self-adapting `kretprobe` on `amdgpu_display_crtc_set_config()` paired with `drm_crtc_helper_set_config()` post-helper sampling + sticky `gmux_disp_leak_confirmed` latch (shrinks measurement window from `~150 ms` to `~150 ns`, and `0 ns` once confirmed on the loaded `amdgpu.ko`, fixing permanent `usage_count` leaks when a concurrent OpenGL/3D app renders on AMD during monitor unplug; still an automatic no-op on future fixed kernels) + `gmux_dpms_sanitize_work_fn` (`system_percpu_wq` on Linux ≥ 6.18, active-CRTC check fixing zombie connectors on rapid `DP-3 ↔ DP-4` swaps, `RPM_RESUMING` retry, post-S3 DPMS sanitize).
  - `runpm_autosuspend_ms=2000` (`0644`) + fix for `t2linux` `force_igd` external mux initialization when `!external_switchable`.
  - Applying `0001` + `0002` + `0003` matches `dkms/apple-gmux-mbp115/apple-gmux.c` byte-for-byte.

## Base Version & Applying
Generated against the Linux `7.4` `drivers/platform/x86/apple-gmux.c` layout (CachyOS `7.4.0-3-cachyos`, also compile-verified with 0 warnings on `6.18.68-1-cachyos-lts`). On other kernel trees, verify hunks carefully:

```bash
git apply --check patches/0001-apple-gmux-wait-dgpu-pci-ready.patch
# Optional (only if your tree lacks force_igd):
git apply --check patches/0002-apple-gmux-force-igd.patch
# Optional (v2.0.0 native D3cold + Thunderbolt/HDMI HPD auto-wake):
git apply --check patches/0003-apple-gmux-runpm-px-hotplug-wake.patch
```

## Upstream Submission Notes (`platform-driver-x86` & `amd-gfx`)
1. **`0001-apple-gmux-wait-dgpu-pci-ready.patch` (`platform-driver-x86@vger.kernel.org`):** Run `scripts/checkpatch.pl`, rebase onto `pdx86/for-next`, include before/after `dmesg` excerpts, and send via `git send-email`.
2. **Two upstream `amdgpu.dc=0` kernel bugs worth fixing in `drivers/gpu/drm/amd/amdgpu/` (`amd-gfx@lists.freedesktop.org`):**
   - `amdgpu_display_crtc_set_config()` clearing `have_disp_power_ref` without dropping the held display `pm_runtime` reference when the last CRTC disables.
   - Disconnected connectors defaulting to `DRM_MODE_DPMS_ON` after probe/runtime-resume/S3, causing `amdgpu_pmops_runtime_checks()` to return `-EBUSY`.
