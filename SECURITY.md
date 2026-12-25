# Security Policy

## Scope
This project includes:
- Out-of-tree Linux kernel modules (`apple-gmux-mbp115`, `mbp115-ddi4`) running in kernel space.
- A privileged root helper (`/usr/local/sbin/mbp-gpu-helper`) invoked via Polkit (`org.mbp.gpu-switcher.helper`).
- A per-user Polkit rule scoped strictly to the single desktop user selected at install time and strictly to `/usr/local/sbin/mbp-gpu-helper`.

## Reporting a Vulnerability
If you find a privilege escalation, command injection, unsafe symlink handling, or kernel safety bug:
- Please open a **private** GitHub Security Advisory (via the repository's **Security → Advisories → Report a vulnerability** page) rather than a public Issue.
- Include exact reproduction steps and the affected component/version, without personal data.
