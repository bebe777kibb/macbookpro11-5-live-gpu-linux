# Disclaimer & Liability Notice

This project is distributed under the **GNU General Public License v2.0 only (`GPL-2.0-only`)** — see [`LICENSE`](LICENSE).

## No Warranty ("AS IS")
- All kernel patches, DKMS modules (`apple-gmux-mbp115`, `mbp115-ddi4`), scripts, Polkit rules, systemd units, and the GNOME Shell extension are provided **"AS IS"**, **without warranty of any kind**, express or implied, including fitness for a particular purpose, stability, data safety, or hardware safety.
- Out-of-tree kernel modules run in kernel space (`ring 0`) and modify PCI/power-mux behavior. **Always keep a stock fallback kernel in your bootloader menu** and verify rollback scripts before rebooting.
- **Tested scope:** Verified **only** on a single physical **Apple `MacBookPro11,5` (Mid 2015 15" Retina, BIOS `489.0.0.0.0`)** running CachyOS (`Linux 7.4.0-3-cachyos`, GNOME Shell `51.2` Wayland). Every other MacBook Pro model, BIOS revision, Linux distribution, kernel version, and desktop environment is **untested**.
- **You are solely responsible** for checking, compiling, testing, and using any code from this repository on your own hardware. Neither the repository maintainer nor contributors assume any liability for hardware damage, data loss, unbootable systems, or downtime.

## Critical Safety Note
Never unbind `snd_hda_intel` on the discrete GPU's HDMI/DP audio function (e.g., `0000:01:00.1`) while the GPU is powered off (`D3cold` / `0xffffffff`). Doing so puts `azx_remove()` into uninterruptible `D`-sleep and hangs shutdown/reboot until forced power-off.

## Trademarks
"Apple", "MacBook Pro", "Iris Pro", "AMD", "Radeon", "NVIDIA", "GeForce", and "GNOME" are trademarks of their respective owners. This independent community project is not affiliated with or endorsed by Apple, Intel, AMD, NVIDIA, or any Linux distribution.
