# AGENTS.md — Instructions for AI Coding Agents

If you are an AI agent helping a user diagnose, install, fix, or port **macbookpro11-5-live-gpu-linux** (`v2.2.0`) on their MacBook Pro, read [`skills/macbook-gpu-port/SKILL.md`](skills/macbook-gpu-port/SKILL.md) first and follow it strictly.

## Quick Rules
- **Safety first (D-sleep trap):** Never unbind `snd_hda_intel` (`0000:01:00.1` or equivalent) while the dGPU is in `D3cold` / `0xffffffff` — it hangs shutdown/reboot in uninterruptible `D`-sleep.
- **Never wake `D3cold` via sysfs:** Never read `/sys/bus/pci/devices/<dgpu>/current_link_speed` while `power/runtime_status != active` — `current_link_speed_show()` calls `pci_config_pm_runtime_get()` and wakes the GPU out of `0W` `D3cold`.
- **Always measure before patching:** Run `sudo bash tools/probe-gmux-power.sh --report --power-off-after` (safe, zero `vgaswitcheroo` / driver calls).
- **Do not weaken the DMI quirk guard** globally. Keep `MacBookPro11,5` unchanged; add new models as separate `dmi_system_id` entries only after verifying 3+ live cycles and S3 sleep/resume on that exact hardware.
- **Privacy & hygiene:** Never include real emails, usernames, `/home/<user>`, hostnames, serial numbers, UUIDs, or private IPs in Issues or PRs. Run `bash tools/audit-pii.sh` before committing.
- **Check patch and DKMS consistency:** `patches/0001` + `0002` + `0003` must stay byte-for-byte consistent with `dkms/apple-gmux-mbp115/apple-gmux.c`.
- **Keep PRs tiny and low-friction:** The maintainer reviews batches roughly every 1–3 months.

## Validation Commands
```bash
bash -n tools/*.sh gpu-switcher/*.sh gpu-switcher/bin/dgpu gpu-switcher/helper/mbp-gpu-sleep-hook.sh
sh -n dkms/apple-gmux-mbp115/gen-si-dpm-offsets.sh
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m py_compile \
  gpu-switcher/helper/mbp-gpu-helper \
  gpu-switcher/bin/mbp-gpu-sync \
  gpu-switcher/bin/gpu-run \
  gpu-switcher/fan-ctl/mbp-fan-ctl \
  tools/mbp-gpu-test.py
bash tools/audit-pii.sh
```
