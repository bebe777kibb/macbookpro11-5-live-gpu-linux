# AGENTS.md — Instructions for AI Coding Agents

If you are an AI agent helping a user diagnose, install, fix, or port **macbookpro11-5-live-gpu-linux** on their MacBook Pro, read [`skills/macbook-gpu-port/SKILL.md`](skills/macbook-gpu-port/SKILL.md) first and follow it strictly.

## Quick Rules
- **Safety first:** Never unbind `snd_hda_intel` (`0000:01:00.1` or equivalent) while the dGPU is in `D3cold` / `0xffffffff` — it hangs shutdown/reboot in uninterruptible `D`-sleep.
- **Always measure before patching:** Run `sudo bash tools/probe-gmux-power.sh --report --power-off-after` (safe, zero `vgaswitcheroo` / driver calls).
- **Do not weaken the DMI quirk guard** globally. Keep `MacBookPro11,5` unchanged; add new models as separate `dmi_system_id` entries only after verifying 3+ live `OFF -> ON -> OFF` cycles on that exact hardware.
- **Privacy & hygiene:** Never include real emails, usernames, `/home/<user>`, hostnames, serial numbers, UUIDs, or private IPs in Issues or PRs. Run `bash tools/audit-pii.sh` before committing.
- **Check both patch and DKMS consistency:** Any edit to the wait logic in `dkms/apple-gmux-mbp115/apple-gmux.c` should match `patches/0001-apple-gmux-wait-dgpu-pci-ready.patch`.
- **Keep PRs tiny and low-friction:** The maintainer reviews batches roughly every 1–3 months.

## Validation Commands
```bash
bash -n tools/*.sh gpu-switcher/*.sh gpu-switcher/bin/dgpu gpu-switcher/helper/mbp-gpu-sleep-hook.sh
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m py_compile gpu-switcher/helper/mbp-gpu-helper gpu-switcher/bin/mbp-gpu-sync gpu-switcher/bin/gpu-run
bash tools/audit-pii.sh
```
