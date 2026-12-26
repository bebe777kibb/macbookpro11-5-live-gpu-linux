# Contributing

Thank you for helping test and improve live dual-GPU switching on Intel MacBook Pros!

## Honest Maintenance Expectations
This project is maintained by a single `MacBookPro11,5` owner in spare time as a community resource:
- I **cannot** physically test other MacBook Pro models (`10,1`, `11,3`, `13,3`, `14,3`, T2) or every Linux distribution.
- Issues and Pull Requests are reviewed **in batches roughly every 1–3 months** — please be patient, and keep PRs small, focused, and clearly tested so they are fast to verify and merge.
- Everything is provided **AS-IS** under `GPL-2.0-only` (see [`DISCLAIMER.md`](DISCLAIMER.md)).

## Fastest Ways to Help
1. **Submit a Hardware Report** from any dual-GPU Intel MacBook Pro:
   ```bash
   sudo bash tools/probe-gmux-power.sh --report --power-off-after
   ```
   Paste the anonymized block into the **Hardware Report** Issue template.
2. **Add a Verified Model Entry** (6-line quirk):
   - Follow [`skills/macbook-gpu-port/SKILL.md`](skills/macbook-gpu-port/SKILL.md) (works for both humans and AI coding agents).
   - Keep `dkms/apple-gmux-mbp115/apple-gmux.c` and `patches/0001-apple-gmux-wait-dgpu-pci-ready.patch` in sync.
   - Update the compatibility matrix in `README.md`.
3. **Improve Distro Portability** (Fedora/dracut, Ubuntu/Debian/update-initramfs, other terminals/desktop environments, `amdgpu` vs `radeon`/`nouveau` notes).
4. **Help Upstream the Fix** to Linux `platform-driver-x86@vger.kernel.org` — see [`patches/README.md`](patches/README.md).

## Before Opening a PR
```bash
bash -n tools/*.sh gpu-switcher/*.sh gpu-switcher/bin/dgpu gpu-switcher/helper/mbp-gpu-sleep-hook.sh
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m py_compile \
  gpu-switcher/helper/mbp-gpu-helper \
  gpu-switcher/bin/mbp-gpu-sync \
  gpu-switcher/bin/gpu-run \
  gpu-switcher/fan-ctl/mbp-fan-ctl
bash tools/audit-pii.sh
```

Never submit PRs that:
- weaken or remove the DMI guard for untested hardware,
- unbind `snd_hda_intel` while the dGPU is in `D3cold` / `0xffffffff`,
- read `current_link_speed` on a suspended (`runtime_status != active`) dGPU, or
- include personal data (emails, usernames, `/home/<user>`, hostnames, serial numbers, UUIDs, or private IPs).

By submitting a Pull Request, you agree that your contribution is licensed under **`GPL-2.0-only`**.
