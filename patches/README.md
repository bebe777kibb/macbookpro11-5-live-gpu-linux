# Kernel Patches (`apple-gmux.c`)

These three patches are intentionally split so the minimal hardware race + S3 PCI restore fix (`0001`) stays clean and independently submittable to upstream Linux (`platform-driver-x86@vger.kernel.org`):

- **`0001-apple-gmux-wait-dgpu-pci-ready.patch`** — Core upstream-ready fix (`+226` lines): DMI-guarded `gmux_dgpu_wait_quirks[]` table (currently only `MacBookPro11,5` enabled). Skips `0x01` if already alive (`0x03` + valid PCI ID), caches pristine `pci_saved_state` for both dGPU and companion audio before power-off, polls until PCI config responds + sleeps `settle_ms` (`30 ms`), and reloads/restores pristine PCI state after S3 so `pci_pm_suspend_noirq()` `0xffffffff` garbage cannot trigger `CORBRP=65535` or post-S3 `ring gfx timeout`.
- **`0002-apple-gmux-force-igd.patch`** — Optional `force_igd` module parameter + `vga_set_default_device()` + `pci_dev_put()`, based on `t2linux/linux-t2-patches` (`2009-apple-gmux-allow-switching-to-igpu-at-probe.patch`). Skip this if your distro kernel already carries `force_igd`.
- **`0003-apple-gmux-runpm-px-hotplug-wake.patch`** — `v2.0.0` native macOS-style runtime PM & external display auto-wake layer:
  - `runpm_px=1`: one-shot `kprobe` on `amdgpu_pci_probe` setting `AMD_IS_PX` (enables native `AMDGPU_RUNPM_PX` `DynOff ↔ DynPwr`, `D3cold 0W` idle without recompiling `amdgpu.ko`).
  - `hotplug_wake=1` (`0644`): catches `GMUX_INTERRUPT_STATUS_HOTPLUG` (`0x08`), emits `GMUX_EVENT=HOTPLUG`, wakes dGPU via `pm_runtime_get_sync()`, and emits symmetric forced `drm_kms_helper_hotplug_event()` when CRTC state disagrees.
  - Self-adapting `kretprobe` on `amdgpu_display_crtc_set_config()` (drops leaked `+1` `pm_runtime` ref under `amdgpu.dc=0`; automatic no-op on future fixed kernels) + `gmux_dpms_sanitize_work_fn` (`system_percpu_wq` on Linux ≥ 6.18, `RPM_RESUMING` retry, post-S3 DPMS sanitize).
  - `runpm_autosuspend_ms=3000` (`0644`) + fix for `t2linux` `force_igd` external mux initialization when `!external_switchable`.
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
