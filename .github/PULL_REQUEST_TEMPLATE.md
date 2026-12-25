## Summary
<!-- Briefly describe what this PR changes and why. Keep PRs small and focused. -->

## Hardware Tested
- **DMI Product:** `MacBookProX,Y`
- **BIOS:**
- **Distro & Kernel:**
- **dGPU & Driver:** (e.g. `1002:6821` / `amdgpu`)
- **Measured `OFF -> ON` / `ON -> OFF`:** (e.g. `53 ms` PCI ready, `~1.2 s` full ON, `~0.7 s` OFF)

## Checklist
- [ ] Tested 3+ live `OFF -> ON -> OFF` cycles on real hardware (no `atombios stuck`, `ring gfx -110`, `sdma1 timeout`, or `addrlib` errors)
- [ ] Clean shutdown/reboot verified (no `snd_hda_intel` unbind in `D3cold`)
- [ ] Did **not** remove or weaken the DMI guard for untested models
- [ ] If touching `gmux` wait logic, kept `dkms/apple-gmux-mbp115/apple-gmux.c` and `patches/0001-apple-gmux-wait-dgpu-pci-ready.patch` in sync
- [ ] Passed `bash tools/audit-pii.sh` (zero personal data, paths, emails, tokens, or build artifacts)
- [ ] Passed syntax checks (`bash -n`, `python3 -m py_compile`)
