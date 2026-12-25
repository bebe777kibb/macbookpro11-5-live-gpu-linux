# Kernel Patches (`apple-gmux.c`)

These two patches are split intentionally so the hardware race fix (`0001`) stays clean and independently submittable to upstream Linux (`platform-driver-x86@vger.kernel.org`).

- **`0001-apple-gmux-wait-dgpu-pci-ready.patch`** — Core fix (`+226` lines): DMI-guarded `gmux_dgpu_wait_quirks[]` table (currently only `MacBookPro11,5` enabled). Skips `0x01` if already alive (`0x03` + valid PCI ID), caches pristine `pci_saved_state` for both dGPU and companion audio before power-off, polls until PCI config responds + sleeps `settle_ms` (`30 ms`), and reloads/restores pristine PCI state after S3 so `pci_pm_suspend_noirq()` `0xffffffff` garbage cannot trigger `CORBRP=65535` or post-S3 `ring gfx timeout`.
- **`0002-apple-gmux-force-igd.patch`** — Optional `force_igd` module parameter + `vga_set_default_device()` + `pci_dev_put()`, based on `t2linux/linux-t2-patches` (`2009-apple-gmux-allow-switching-to-igpu-at-probe.patch`). Skip this if your distro kernel (e.g. CachyOS / t2linux) already carries `force_igd`.

## Base Version & Applying
Generated against the Linux `7.4` `drivers/platform/x86/apple-gmux.c` layout (CachyOS `7.4.0-3-cachyos`). On other kernel trees, verify hunks carefully:

```bash
git apply --check patches/0001-apple-gmux-wait-dgpu-pci-ready.patch
# Optional (only if your tree lacks force_igd):
git apply --check patches/0002-apple-gmux-force-igd.patch
```

## Upstream Submission Notes (`platform-driver-x86`)
Before emailing `patches/0001-apple-gmux-wait-dgpu-pci-ready.patch` upstream:
1. Run `scripts/checkpatch.pl` from your kernel tree.
2. Rebase onto `pdx86/for-next` (`drivers/platform/x86/apple-gmux.c`).
3. Consider adding a second verified MacBook Pro entry (if community hardware reports confirm the same race) and include exact `dmesg` before/after excerpts in the commit message.
4. Send with `git send-email` to `platform-driver-x86@vger.kernel.org` and CC the `apple-gmux` maintainers from `scripts/get_maintainer.pl`.
