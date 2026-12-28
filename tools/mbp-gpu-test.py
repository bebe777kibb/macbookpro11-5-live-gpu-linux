#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""
mbp-gpu-test.py - Unified hardware verification, studio-grade multi-monitor
OpenGL FPS benchmark & real Overview ("3-finger swipe") suite for dual-GPU
MacBook Pro Linux setups (macbookpro11-5-live-gpu-linux).

Modes:
  --quick     Non-interactive system, DKMS, services, 3D offload & log audit
              (default; works with or without sudo).
  --visual    Multi-monitor OpenGL 3.3 / GLES 3.0 motion-design benchmark:
                1. Precision Sweep (pure black + 4 directions: R->L, L->R, B->T, T->B)
                2. Dual-Axis Kinetic Cross (simultaneous H+V bars, ghost trail & reticle)
                3. Spectral Color & Gradient Flow (rotating gamut flow + studio calibration)
                4. 3D Kinetic Chronometer (detailed skeleton gears, gimbal bezel, orbits)
              Tested across: Single Fullscreen -> Multi-Monitor Pairs & All ->
              Framed 900x600 & Real Floating Window -> Overview (Blur ON/OFF).
  --overview  Real Overview / Exposé ("3-finger swipe up/down to see all
              windows") compositor FPS benchmark via kernel tracefs
              (drm_vblank_event_delivered), with Blur ON/OFF & dGPU auto/high.
              Add --manual-swipe to record your actual 3-finger gesture!
  --hw        Interactive hardware tests: D3cold (0W) idle -> cold hotplug wake,
              MagSafe AC<->DC DPM flicker guard, and S3 deep sleep + resync.
  --all       Run --quick + --hw + --visual + --overview into one GitHub report.

Safety invariants:
  - NEVER reads current_link_speed while power/runtime_status != active.
  - NEVER reads AMD hwmon, power_dpm_*, or amdgpu_pm_info while suspended.
  - NEVER unbinds snd_hda_intel (e.g. 0000:01:00.1) in D3cold.
  - Always restores DPM force level, LID0 wakeup, Overview, Blur, and tracefs.
  - Saved .md and .json reports contain zero PII (no username, hostname, /home,
    monitor serials, UUIDs, or private IPs).
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import datetime
import fcntl
import itertools
import json
import math
import os
import pwd
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

SUITE_VERSION = "2.2.1"

# =========================================================================
# Internationalization & Terminal Formatting
# =========================================================================

def detect_lang(override: str | None) -> str:
    if override in ("en", "ru"):
        return override
    loc = os.environ.get("LC_ALL") or os.environ.get("LANG") or "en"
    return "ru" if loc.lower().startswith("ru") else "en"


LANG = "en"


def tr(en: str, ru: str) -> str:
    return ru if LANG == "ru" else en


USE_COLOR = sys.stdout.isatty()
C_RST = "\033[0m" if USE_COLOR else ""
C_BLD = "\033[1m" if USE_COLOR else ""
C_DIM = "\033[2m" if USE_COLOR else ""
C_GRN = "\033[32m" if USE_COLOR else ""
C_YLW = "\033[33m" if USE_COLOR else ""
C_RED = "\033[31m" if USE_COLOR else ""
C_CYN = "\033[36m" if USE_COLOR else ""


def hdr(title: str) -> None:
    print(f"\n{C_BLD}{C_CYN}{title}{C_RST}", flush=True)


def grade_pct(pct: float) -> str:
    if pct >= 97.0:
        return "LOCKED"
    if pct >= 88.0:
        return "SMOOTH"
    if pct >= 70.0:
        return "DROPS"
    return "BOTTLENECK"


# =========================================================================
# Safe Sysfs / Hardware Auto-Discovery (Zero Hardcoded Card / BDF / ADP1)
# =========================================================================

def read_text(path: Path | str, default: str = "") -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return default


def write_sysfs(path: Path | str, value: str) -> bool:
    try:
        Path(path).write_text(value + "\n", encoding="utf-8")
        return True
    except OSError:
        return False


def find_gpu_bdf(want: str) -> str:
    root = Path("/sys/bus/pci/devices")
    if not root.exists():
        return ""
    for dev in sorted(root.iterdir()):
        cls = read_text(dev / "class").lower()
        ven = read_text(dev / "vendor").lower()
        if not cls.startswith(("0x0300", "0x0302")):
            continue
        if want == "igpu" and ven == "0x8086":
            return dev.name
        if want == "dgpu" and ven not in ("", "0x8086"):
            return dev.name
    return ""


def find_audio_sibling(dgpu_bdf: str) -> str:
    if not dgpu_bdf or "." not in dgpu_bdf:
        return ""
    base = dgpu_bdf.rsplit(".", 1)[0]
    for fn in ("1", "2", "3"):
        cand = Path(f"/sys/bus/pci/devices/{base}.{fn}")
        if cand.exists() and read_text(cand / "class").lower().startswith("0x0403"):
            return cand.name
    return ""


def find_drm_nodes(bdf: str) -> tuple[str, str]:
    if not bdf:
        return "", ""
    card, render = "", ""
    drm_sub = Path(f"/sys/bus/pci/devices/{bdf}/drm")
    if drm_sub.exists():
        for entry in sorted(drm_sub.iterdir()):
            n = entry.name
            if n.startswith("card") and "-" not in n:
                card = n
            elif n.startswith("renderD"):
                render = n
    return card, render


def get_ac_online() -> str:
    ps = Path("/sys/class/power_supply")
    if ps.exists():
        for p in sorted(ps.iterdir()):
            if read_text(p / "type").lower() == "mains":
                return read_text(p / "online", "?")
    return "?"


def get_lid_state() -> str:
    lid_root = Path("/proc/acpi/button/lid")
    if lid_root.exists():
        for p in sorted(lid_root.glob("*/state")):
            parts = read_text(p).split()
            if len(parts) >= 2:
                return parts[1]
    return "?"


def parse_pm_field(line: str, key: str) -> int | None:
    m = re.search(rf"\b{re.escape(key)}:\s*(\d+)", line)
    return int(m.group(1)) if m else None


class HardwareCtx:
    def __init__(self) -> None:
        self.is_root = os.geteuid() == 0
        self.igpu_bdf = find_gpu_bdf("igpu")
        self.dgpu_bdf = find_gpu_bdf("dgpu")
        self.dgpu_sys = Path(f"/sys/bus/pci/devices/{self.dgpu_bdf}") if self.dgpu_bdf else None
        self.audio_bdf = find_audio_sibling(self.dgpu_bdf)
        self.audio_sys = Path(f"/sys/bus/pci/devices/{self.audio_bdf}") if self.audio_bdf else None
        self.igpu_card, _ = find_drm_nodes(self.igpu_bdf)
        self.dgpu_card, self.dgpu_render = find_drm_nodes(self.dgpu_bdf)
        self.igpu_num = self.igpu_card.removeprefix("card")
        self.dgpu_num = self.dgpu_card.removeprefix("card")
        self.pm_info: Path | None = None
        if self.is_root and self.dgpu_num:
            cand = Path(f"/sys/kernel/debug/dri/{self.dgpu_num}/amdgpu_pm_info")
            if cand.exists():
                self.pm_info = cand

        if self.is_root:
            self.run_user = os.environ.get("SUDO_USER", "")
        else:
            self.run_user = pwd.getpwuid(os.getuid()).pw_name
        self.run_uid: int | None = None
        self.run_home: Path | None = None
        if self.run_user and self.run_user != "root":
            try:
                pw = pwd.getpwnam(self.run_user)
                self.run_uid = pw.pw_uid
                self.run_home = Path(pw.pw_dir)
            except KeyError:
                pass

        self.de = "unknown"
        self.comp_pid: int | None = None
        self.display = ""
        self.wayland_display = ""
        self.xauthority = ""
        self._detect_desktop()

    def _detect_desktop(self) -> None:
        if not self.run_user or self.run_uid is None:
            return
        for proc_name, de_name in (
            ("gnome-shell", "gnome"),
            ("kwin_wayland", "kde"),
            ("kwin_x11", "kde"),
            ("Hyprland", "hyprland"),
            ("sway", "sway"),
        ):
            r = subprocess.run(
                ["pgrep", "-u", self.run_user, "-x", proc_name],
                capture_output=True, text=True, check=False,
            )
            pids = [int(x) for x in r.stdout.split() if x.isdigit()]
            if pids:
                self.comp_pid = pids[-1]
                self.de = de_name
                break

        if self.comp_pid:
            try:
                raw = Path(f"/proc/{self.comp_pid}/environ").read_bytes()
                for item in raw.split(b"\x00"):
                    k, sep, v = item.decode("utf-8", errors="ignore").partition("=")
                    if not sep:
                        continue
                    if k == "DISPLAY":
                        self.display = v
                    elif k == "WAYLAND_DISPLAY":
                        self.wayland_display = v
                    elif k == "XAUTHORITY":
                        self.xauthority = v
            except OSError:
                pass

        if not self.display:
            self.display = os.environ.get("DISPLAY", "")
        if not self.wayland_display:
            self.wayland_display = os.environ.get("WAYLAND_DISPLAY", "")
        if not self.display and Path("/tmp/.X11-unix").exists():
            socks = sorted(Path("/tmp/.X11-unix").glob("X*"))
            if socks:
                self.display = ":" + socks[0].name.removeprefix("X")
        if not self.xauthority and self.run_uid is not None:
            mfs = sorted(Path(f"/run/user/{self.run_uid}").glob(".mutter-Xwaylandauth.*"))
            if mfs:
                self.xauthority = str(mfs[0])

    def dgpu_rs(self) -> str:
        return read_text(self.dgpu_sys / "power" / "runtime_status", "unknown") if self.dgpu_sys else "absent"

    def dgpu_ps(self) -> str:
        return read_text(self.dgpu_sys / "power_state", "unknown") if self.dgpu_sys else "absent"

    def dgpu_active(self) -> bool:
        return self.dgpu_rs() == "active"

    def audio_rs(self) -> str:
        return read_text(self.audio_sys / "power" / "runtime_status", "na") if self.audio_sys else "na"

    def read_pm_line(self) -> str:
        if not self.pm_info or not self.dgpu_active():
            return ""
        for ln in read_text(self.pm_info).splitlines():
            if ln.startswith("power level "):
                return ln.strip()
        return ""

    def get_ext_connectors(self) -> list[dict]:
        out: list[dict] = []
        if not self.dgpu_card:
            return out
        for d in sorted(Path("/sys/class/drm").glob(f"{self.dgpu_card}-*")):
            if not (d / "status").is_file() or "eDP" in d.name:
                continue
            modes = read_text(d / "modes").splitlines()
            out.append({
                "name": d.name,
                "status": read_text(d / "status", "unknown"),
                "enabled": read_text(d / "enabled", "unknown"),
                "top_mode": modes[0] if modes else "-",
            })
        return out

    def find_busy_render_pids(self) -> list[str]:
        if not self.dgpu_render:
            return []
        target = f"/dev/dri/{self.dgpu_render}"
        busy: list[str] = []
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                for fd in (entry / "fd").iterdir():
                    try:
                        if os.readlink(fd) == target:
                            busy.append(f"{read_text(entry / 'comm', '?')}({entry.name})")
                            break
                    except OSError:
                        continue
            except OSError:
                continue
        return busy

    def find_gpu_run(self) -> str:
        if self.run_home:
            cand = self.run_home / ".local" / "bin" / "gpu-run"
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
        return shutil.which("gpu-run") or ""

    def run_as_user(
        self,
        cmd: list[str],
        extra_env: dict[str, str] | None = None,
        timeout: float | None = None,
        capture: bool = True,
    ) -> subprocess.CompletedProcess:
        env_pairs: dict[str, str] = {}
        if self.run_uid is not None:
            env_pairs["XDG_RUNTIME_DIR"] = f"/run/user/{self.run_uid}"
            env_pairs["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path=/run/user/{self.run_uid}/bus"
        if self.display:
            env_pairs["DISPLAY"] = self.display
        if self.wayland_display:
            env_pairs["WAYLAND_DISPLAY"] = self.wayland_display
        if self.xauthority:
            env_pairs["XAUTHORITY"] = self.xauthority
        if extra_env:
            env_pairs.update(extra_env)

        if self.is_root and self.run_user and self.run_user != "root":
            full = ["runuser", "-u", self.run_user, "--", "env"]
            full += [f"{k}={v}" for k, v in env_pairs.items()] + cmd
            return subprocess.run(full, capture_output=capture, text=True, timeout=timeout, check=False)
        env = os.environ.copy()
        env.update(env_pairs)
        return subprocess.run(cmd, env=env, capture_output=capture, text=True, timeout=timeout, check=False)


# =========================================================================
# OpenGL 3.3 Core / GLES 3.0 Studio Visual Benchmark Engine
# =========================================================================

SCENES = [
    ("sweep_4dir",  "Precision Sweep (4-Dir)",     "Свип-полоса (→← · ←→ · ↑ · ↓)"),
    ("cross_2d",    "Dual-Axis Kinetic Cross",     "Кинетическое перекрестие (H+V)"),
    ("gradient",    "Spectral Color Gradient",     "Цветопередача и градиент"),
    ("chronometer", "3D Kinetic Chronometer",      "3D-механизм (турбийон и гироскоп)"),
]

GL_COLOR_BUFFER_BIT = 0x00004000
GL_DEPTH_BUFFER_BIT = 0x00000100
GL_DEPTH_TEST = 0x0B71
GL_TRIANGLES = 0x0004
GL_UNSIGNED_INT = 0x1405
GL_FLOAT = 0x1406
GL_FALSE = 0
GL_ARRAY_BUFFER = 0x8892
GL_ELEMENT_ARRAY_BUFFER = 0x8893
GL_STATIC_DRAW = 0x88E4
GL_FRAGMENT_SHADER = 0x8B30
GL_VERTEX_SHADER = 0x8B31
GL_COMPILE_STATUS = 0x8B81
GL_LINK_STATUS = 0x8B82
GL_RENDERER = 0x1F01
GL_VERSION = 0x1F02


class GLWrapper:
    """Zero-dependency ctypes OpenGL 3.3 Core / GLES 3.0 wrapper."""

    def __init__(self, use_es: bool) -> None:
        lib_name = ctypes.util.find_library("GLESv2" if use_es else "GL")
        if not lib_name:
            lib_name = "libGLESv2.so.2" if use_es else "libGL.so.1"
        self.lib = ctypes.CDLL(lib_name)
        self.use_es = use_es
        self._bind()

    def _fn(self, name: str, argtypes: list, restype=None):
        f = getattr(self.lib, name)
        f.argtypes = argtypes
        f.restype = restype
        return f

    def _bind(self) -> None:
        c_u, c_i, c_f, c_vp = ctypes.c_uint, ctypes.c_int, ctypes.c_float, ctypes.c_void_p
        c_up, c_ip, c_fp = ctypes.POINTER(c_u), ctypes.POINTER(c_i), ctypes.POINTER(c_f)
        self.glViewport = self._fn("glViewport", [c_i, c_i, c_i, c_i])
        self.glClearColor = self._fn("glClearColor", [c_f, c_f, c_f, c_f])
        self.glClear = self._fn("glClear", [c_u])
        self.glEnable = self._fn("glEnable", [c_u])
        self.glDisable = self._fn("glDisable", [c_u])
        self.glGetString = self._fn("glGetString", [c_u], ctypes.c_char_p)
        self.glCreateShader = self._fn("glCreateShader", [c_u], c_u)
        self.glShaderSource = self._fn("glShaderSource", [c_u, c_i, ctypes.POINTER(ctypes.c_char_p), c_ip])
        self.glCompileShader = self._fn("glCompileShader", [c_u])
        self.glGetShaderiv = self._fn("glGetShaderiv", [c_u, c_u, c_ip])
        self.glGetShaderInfoLog = self._fn("glGetShaderInfoLog", [c_u, c_i, c_ip, ctypes.c_char_p])
        self.glDeleteShader = self._fn("glDeleteShader", [c_u])
        self.glCreateProgram = self._fn("glCreateProgram", [], c_u)
        self.glAttachShader = self._fn("glAttachShader", [c_u, c_u])
        self.glLinkProgram = self._fn("glLinkProgram", [c_u])
        self.glGetProgramiv = self._fn("glGetProgramiv", [c_u, c_u, c_ip])
        self.glGetProgramInfoLog = self._fn("glGetProgramInfoLog", [c_u, c_i, c_ip, ctypes.c_char_p])
        self.glUseProgram = self._fn("glUseProgram", [c_u])
        self.glDeleteProgram = self._fn("glDeleteProgram", [c_u])
        self.glGetUniformLocation = self._fn("glGetUniformLocation", [c_u, ctypes.c_char_p], c_i)
        self.glUniform1f = self._fn("glUniform1f", [c_i, c_f])
        self.glUniform1i = self._fn("glUniform1i", [c_i, c_i])
        self.glUniform2f = self._fn("glUniform2f", [c_i, c_f, c_f])
        self.glUniform3f = self._fn("glUniform3f", [c_i, c_f, c_f, c_f])
        self.glUniform4f = self._fn("glUniform4f", [c_i, c_f, c_f, c_f, c_f])
        self.glUniformMatrix4fv = self._fn("glUniformMatrix4fv", [c_i, c_i, ctypes.c_ubyte, c_fp])
        self.glGenVertexArrays = self._fn("glGenVertexArrays", [c_i, c_up])
        self.glBindVertexArray = self._fn("glBindVertexArray", [c_u])
        self.glDeleteVertexArrays = self._fn("glDeleteVertexArrays", [c_i, c_up])
        self.glGenBuffers = self._fn("glGenBuffers", [c_i, c_up])
        self.glBindBuffer = self._fn("glBindBuffer", [c_u, c_u])
        self.glBufferData = self._fn("glBufferData", [c_u, ctypes.c_ssize_t, c_vp, c_u])
        self.glDeleteBuffers = self._fn("glDeleteBuffers", [c_i, c_up])
        self.glEnableVertexAttribArray = self._fn("glEnableVertexAttribArray", [c_u])
        self.glVertexAttribPointer = self._fn("glVertexAttribPointer", [c_u, c_i, c_u, ctypes.c_ubyte, c_i, c_vp])
        self.glDrawArrays = self._fn("glDrawArrays", [c_u, c_i, c_i])
        self.glDrawElements = self._fn("glDrawElements", [c_u, c_i, c_u, c_vp])

    def compile_program(self, vs_src: str, fs_src: str) -> int:
        hdr_s = "#version 300 es\nprecision highp float;\n" if self.use_es else "#version 330 core\n"
        vs = self._compile(GL_VERTEX_SHADER, hdr_s + vs_src)
        fs = self._compile(GL_FRAGMENT_SHADER, hdr_s + fs_src)
        prog = self.glCreateProgram()
        self.glAttachShader(prog, vs)
        self.glAttachShader(prog, fs)
        self.glLinkProgram(prog)
        ok = ctypes.c_int(0)
        self.glGetProgramiv(prog, GL_LINK_STATUS, ctypes.byref(ok))
        self.glDeleteShader(vs)
        self.glDeleteShader(fs)
        if not ok.value:
            buf = ctypes.create_string_buffer(1024)
            self.glGetProgramInfoLog(prog, 1024, None, buf)
            raise RuntimeError(f"GL link error: {buf.value.decode(errors='ignore')}")
        return prog

    def _compile(self, stype: int, src: str) -> int:
        sh = self.glCreateShader(stype)
        b = src.encode("utf-8")
        arr = (ctypes.c_char_p * 1)(b)
        self.glShaderSource(sh, 1, arr, None)
        self.glCompileShader(sh)
        ok = ctypes.c_int(0)
        self.glGetShaderiv(sh, GL_COMPILE_STATUS, ctypes.byref(ok))
        if not ok.value:
            buf = ctypes.create_string_buffer(1024)
            self.glGetShaderInfoLog(sh, 1024, None, buf)
            raise RuntimeError(f"GL shader compile error: {buf.value.decode(errors='ignore')}")
        return sh


QUAD_VS = """
out vec2 v_uv;
void main() {
    vec2 p = vec2((gl_VertexID == 1) ? 3.0 : -1.0, (gl_VertexID == 2) ? 3.0 : -1.0);
    v_uv = p * 0.5 + 0.5;
    gl_Position = vec4(p, 0.0, 1.0);
}
"""

QUAD_FS = """
in vec2 v_uv;
out vec4 fragColor;
uniform vec2 u_res;
uniform float u_time;
uniform float u_dur;
uniform int u_mode;
uniform vec4 u_box;

float hash12(vec2 p) {
    vec3 p3 = fract(vec3(p.xyx) * 0.1031);
    p3 += dot(p3, p3.yzx + 33.33);
    return fract((p3.x + p3.y) * p3.z);
}

vec3 spectral_palette(float x) {
    vec3 a = vec3(0.46, 0.48, 0.52);
    vec3 b = vec3(0.48, 0.45, 0.46);
    vec3 c = vec3(1.00, 1.00, 1.00);
    vec3 d = vec3(0.00, 0.28, 0.62);
    return clamp(a + b * cos(6.2831853 * (c * x + d)), 0.0, 1.0);
}

vec3 draw_bar_1d(vec3 bg, float coord, float pos, float span_px, float dir_sign,
                 vec3 core_col, vec3 glow_col, float hw_px) {
    float diff = coord - pos;
    if (diff > 0.5) diff -= 1.0;
    if (diff < -0.5) diff += 1.0;
    float d_px = abs(diff) * span_px;

    float behind = -diff * dir_sign;
    if (behind < 0.0) behind += 1.0;
    float trail = exp(-behind * 14.0) * smoothstep(0.35, 0.0, behind) * 0.34;
    float g1 = smoothstep(3.0, 1.0, abs(behind - 0.032) * span_px) * 0.22;
    float g2 = smoothstep(2.5, 0.8, abs(behind - 0.064) * span_px) * 0.10;

    float bar = smoothstep(hw_px + 1.2, hw_px - 1.2, d_px);
    float glow = exp(-d_px * 0.022) * 0.36;
    float slit = smoothstep(2.0, 0.7, d_px);

    vec3 out_c = bg + glow_col * (glow + trail + g1 + g2);
    vec3 bar_c = mix(core_col, vec3(0.03, 0.04, 0.06), slit * 0.88);
    return mix(out_c, bar_c, bar);
}

void main() {
    vec2 uv = v_uv;
    bool framed = (u_box.x > 0.001 || u_box.y > 0.001);

    if (framed) {
        if (uv.x < u_box.x || uv.x > u_box.z || uv.y < u_box.y || uv.y > u_box.w) {
            vec2 d = max(max(u_box.xy - uv, uv - u_box.zw), vec2(0.0)) * u_res;
            float sh = exp(-length(d) * 0.038) * 0.24;
            fragColor = vec4(vec3(0.022, 0.025, 0.032) * (1.0 - sh), 1.0);
            return;
        }
        uv = (uv - u_box.xy) / (u_box.zw - u_box.xy);
    }

    vec2 size = (u_box.zw - u_box.xy) * u_res;
    vec2 px = uv * size;
    vec3 col = vec3(0.0);

    if (u_mode == 0) {
        float seg_dur = max(u_dur * 0.25, 0.5);
        int seg = clamp(int(floor(u_time / seg_dur)), 0, 3);
        float lt = mod(u_time, seg_dur);
        float fade = smoothstep(0.0, 0.14, lt) * smoothstep(seg_dur, seg_dur - 0.14, lt);

        if (uv.y < 0.035 || uv.y > 0.965) {
            float tk = smoothstep(1.2, 0.0, abs(mod(px.x, 40.0) - 20.0));
            float big = smoothstep(1.6, 0.0, abs(mod(px.x, 200.0) - 100.0));
            col += vec3(0.16, 0.22, 0.30) * (tk * 0.45 + big * 0.75);
        }
        if (uv.x < 0.022 || uv.x > 0.978) {
            float tk = smoothstep(1.2, 0.0, abs(mod(px.y, 40.0) - 20.0));
            float big = smoothstep(1.6, 0.0, abs(mod(px.y, 200.0) - 100.0));
            col += vec3(0.16, 0.22, 0.30) * (tk * 0.45 + big * 0.75);
        }

        float mid_x = smoothstep(1.0, 0.0, abs(px.x - size.x * 0.5)) * 0.05;
        float mid_y = smoothstep(1.0, 0.0, abs(px.y - size.y * 0.5)) * 0.05;
        col += vec3(0.45, 0.65, 0.95) * (mid_x + mid_y);

        float speed = 0.72;
        float hw = max(14.0, min(size.x, size.y) * 0.015);
        vec3 white_bar = vec3(0.96, 0.98, 1.00);

        if (seg == 0) {
            col = draw_bar_1d(col, uv.x, 1.0 - fract(lt * speed), size.x, -1.0, white_bar, vec3(0.24, 0.68, 1.00), hw);
        } else if (seg == 1) {
            col = draw_bar_1d(col, uv.x, fract(lt * speed), size.x, 1.0, white_bar, vec3(0.32, 0.86, 0.98), hw);
        } else if (seg == 2) {
            col = draw_bar_1d(col, uv.y, fract(lt * speed), size.y, 1.0, white_bar, vec3(0.46, 0.62, 1.00), hw);
        } else {
            col = draw_bar_1d(col, uv.y, 1.0 - fract(lt * speed), size.y, -1.0, white_bar, vec3(0.28, 0.82, 0.76), hw);
        }
        col *= mix(0.25, 1.0, fade);

    } else if (u_mode == 1) {
        float gx = smoothstep(1.0, 0.0, abs(mod(px.x, 96.0) - 48.0)) * 0.032;
        float gy = smoothstep(1.0, 0.0, abs(mod(px.y, 96.0) - 48.0)) * 0.032;
        col += vec3(0.35, 0.55, 0.85) * (gx + gy);

        float bx = 1.0 - fract(u_time * 0.58);
        float by = fract(u_time * 0.46);
        float hw = max(13.0, min(size.x, size.y) * 0.014);

        col = draw_bar_1d(col, uv.x, bx, size.x, -1.0, vec3(0.95, 0.98, 1.0), vec3(0.22, 0.68, 1.0), hw);
        col = draw_bar_1d(col, uv.y, by, size.y,  1.0, vec3(1.00, 0.92, 0.74), vec3(0.96, 0.58, 0.22), hw);

        vec2 dd = vec2(uv.x - bx, uv.y - by);
        dd -= round(dd);
        vec2 dpx = dd * size;
        float r = length(dpx);
        float ang = atan(dpx.y, dpx.x) + u_time * 2.4;
        float ring1 = smoothstep(2.4, 0.5, abs(r - 42.0)) * 0.95;
        float ticks = smoothstep(2.2, 0.4, abs(r - 58.0)) * step(0.45, cos(ang * 12.0)) * 0.75;
        float core = exp(-r * 0.045) * 0.65;
        col += vec3(0.55, 0.88, 1.0) * (ring1 + ticks + core);

    } else if (u_mode == 2) {
        float ang = 1.570796 * (0.5 - 0.5 * cos(u_time * 0.52)) + 0.22 * sin(u_time * 0.35);
        vec2 dir = vec2(cos(ang), sin(ang));
        vec2 perp = vec2(-dir.y, dir.x);
        float p1 = dot(uv - 0.5, dir) * 0.75 - u_time * 0.32;
        float p2 = dot(uv - 0.5, perp) * 0.35 + sin(u_time * 0.7 + dot(uv, dir) * 4.0) * 0.14;
        vec3 base = spectral_palette(p1 + p2 * 0.32);

        float ribbon = exp(-pow(sin(dot(uv - 0.5, dir) * 5.2 - u_time * 1.9), 2.0) * 14.0) * 0.16;
        col = clamp(base + vec3(ribbon * 0.85, ribbon * 0.95, ribbon * 1.1), 0.0, 1.0);

        if (uv.y < 0.15) {
            float ry = uv.y / 0.15;
            float x = fract(uv.x - u_time * 0.10);
            if (ry > 0.68) col = vec3(x);
            else if (ry > 0.48) col = vec3(floor(x * 16.0) / 15.0);
            else if (ry > 0.32) col = vec3(x, 0.0, 0.0);
            else if (ry > 0.16) col = vec3(0.0, x, 0.0);
            else col = vec3(0.0, 0.0, x);
            if (abs(uv.y - 0.15) * size.y < 1.5) col = vec3(0.95);
        }
        float d1 = hash12(gl_FragCoord.xy + fract(u_time * 60.0));
        float d2 = hash12(gl_FragCoord.xy + fract(u_time * 60.0) + 19.7);
        col += (d1 - d2) / 255.0;

    } else if (u_mode == 3) {
        vec2 c = (uv - vec2(0.5, 0.50)) * vec2(size.x / max(size.y, 1.0), 1.0);
        float r = length(c);
        vec3 deep = mix(vec3(0.065, 0.082, 0.118), vec3(0.012, 0.014, 0.020), smoothstep(0.0, 0.82, r));
        float halo = exp(-abs(r - 0.34) * 14.0) * (0.07 + 0.03 * sin(u_time * 2.2));
        col = deep + vec3(0.24, 0.56, 0.96) * halo;
        if (uv.y < 0.32) {
            float fy = max(0.02, 0.32 - uv.y);
            float z = 0.25 / fy + u_time * 0.55;
            float x = (uv.x - 0.5) / fy * 0.45;
            float gz = smoothstep(0.08, 0.0, abs(fract(z) - 0.5));
            float gx = smoothstep(0.06, 0.0, abs(fract(x) - 0.5));
            float fade = smoothstep(0.32, 0.08, uv.y) * smoothstep(0.0, 0.08, uv.y);
            col += vec3(0.18, 0.42, 0.78) * (gz + gx) * fade * 0.24;
        }
    }

    if (framed) {
        float bx_px = min(px.x, size.x - px.x);
        float by_px = min(px.y, size.y - px.y);
        if (min(bx_px, by_px) < 1.5) col = mix(col, vec3(0.75, 0.86, 1.0), 0.55);
    }
    fragColor = vec4(clamp(col, 0.0, 1.0), 1.0);
}
"""

MECH_VS = """
layout(location = 0) in vec3 a_pos;
layout(location = 1) in vec3 a_norm;
uniform mat4 u_mvp;
uniform mat4 u_model;
out vec3 v_norm;
out vec3 v_world;
void main() {
    vec4 w = u_model * vec4(a_pos, 1.0);
    v_world = w.xyz;
    v_norm = normalize(mat3(u_model) * a_norm);
    gl_Position = u_mvp * vec4(a_pos, 1.0);
}
"""

MECH_FS = """
in vec3 v_norm;
in vec3 v_world;
out vec4 fragColor;
uniform vec3 u_color;
uniform float u_metal;
uniform float u_emissive;
uniform vec3 u_cam;
uniform vec3 u_orbit_light;

void main() {
    vec3 N = normalize(v_norm);
    vec3 V = normalize(u_cam - v_world);

    vec3 L1 = normalize(vec3(3.5, 4.8, 5.2));
    vec3 L2 = normalize(vec3(-4.5, 1.8, 2.8));
    vec3 L3 = normalize(vec3(0.4, -4.0, 2.5));
    vec3 Lo_vec = u_orbit_light - v_world;
    float Lo_dist = length(Lo_vec);
    vec3 Lo = Lo_vec / max(Lo_dist, 0.001);
    float Lo_att = 1.0 / (1.0 + 0.28 * Lo_dist * Lo_dist);

    float rough_exp = mix(22.0, 110.0, u_metal);
    float d1 = max(dot(N, L1), 0.0);
    float d2 = max(dot(N, L2), 0.0);
    float d3 = max(dot(N, L3), 0.0);
    float dO = max(dot(N, Lo), 0.0) * Lo_att;

    float s1 = pow(max(dot(N, normalize(L1 + V)), 0.0), rough_exp);
    float s2 = pow(max(dot(N, normalize(L2 + V)), 0.0), 48.0);
    float sO = pow(max(dot(N, normalize(Lo + V)), 0.0), 64.0) * Lo_att;
    float fres = pow(1.0 - max(dot(N, V), 0.0), 3.2);

    vec3 spec_tint = mix(vec3(1.0), u_color * 0.55 + vec3(0.55), u_metal);
    vec3 lit = u_color * 0.14
             + u_color * (d1 * 0.78 + d2 * 0.24 + d3 * 0.16)
             + vec3(0.32, 0.74, 1.00) * u_color * dO * 0.95
             + spec_tint * s1 * mix(0.35, 1.15, u_metal)
             + vec3(0.42, 0.76, 1.00) * s2 * 0.36
             + vec3(0.55, 0.88, 1.00) * sO * 0.85
             + vec3(0.48, 0.76, 1.00) * fres * mix(0.22, 0.48, u_metal)
             + u_color * u_emissive;

    lit = (lit * (2.51 * lit + 0.03)) / (lit * (2.43 * lit + 0.59) + 0.14);
    fragColor = vec4(clamp(lit, 0.0, 1.0), 1.0);
}
"""


def _mat4_mul(a: list[float], b: list[float]) -> list[float]:
    out = [0.0] * 16
    for c in range(4):
        for r in range(4):
            out[c * 4 + r] = sum(a[k * 4 + r] * b[c * 4 + k] for k in range(4))
    return out


def _mat4_persp(fov_deg: float, aspect: float, zn: float, zf: float) -> list[float]:
    f = 1.0 / math.tan(math.radians(fov_deg) * 0.5)
    return [f / max(aspect, 0.1), 0, 0, 0, 0, f, 0, 0, 0, 0, (zf + zn) / (zn - zf), -1, 0, 0, (2 * zf * zn) / (zn - zf), 0]


def _mat4_trans(x: float, y: float, z: float) -> list[float]:
    return [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, x, y, z, 1]


def _mat4_rot_x(a: float) -> list[float]:
    c, s = math.cos(a), math.sin(a)
    return [1, 0, 0, 0, 0, c, s, 0, 0, -s, c, 0, 0, 0, 0, 1]


def _mat4_rot_y(a: float) -> list[float]:
    c, s = math.cos(a), math.sin(a)
    return [c, 0, -s, 0, 0, 1, 0, 0, s, 0, c, 0, 0, 0, 0, 1]


def _mat4_rot_z(a: float) -> list[float]:
    c, s = math.cos(a), math.sin(a)
    return [c, s, 0, 0, -s, c, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]


def _push_tri(verts: list[float], idx: list[int], p0, p1, p2) -> None:
    ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    ln = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
    nx, ny, nz = nx / ln, ny / ln, nz / ln
    base = len(verts) // 6
    for p in (p0, p1, p2):
        verts.extend([p[0], p[1], p[2], nx, ny, nz])
    idx.extend([base, base + 1, base + 2])


def _push_box(verts: list[float], idx: list[int], cx: float, cy: float, cz: float,
              hx: float, hy: float, hz: float, ang_z: float = 0.0) -> None:
    ca, sa = math.cos(ang_z), math.sin(ang_z)

    def xform(x, y, z):
        return (x * ca - y * sa + cx, x * sa + y * ca + cy, z + cz)

    p = [
        xform(-hx, -hy, hz), xform(hx, -hy, hz), xform(hx, hy, hz), xform(-hx, hy, hz),
        xform(-hx, -hy, -hz), xform(hx, -hy, -hz), xform(hx, hy, -hz), xform(-hx, hy, -hz),
    ]
    for a, b, c, d in ((0, 1, 2, 3), (5, 4, 7, 6), (4, 0, 3, 7), (1, 5, 6, 2), (3, 2, 6, 7), (4, 5, 1, 0)):
        _push_tri(verts, idx, p[a], p[b], p[c])
        _push_tri(verts, idx, p[a], p[c], p[d])


def build_skeleton_gear(teeth: int, r_bore: float, r_hub: float, r_rim_in: float,
                        r_root: float, tooth_h: float, half_t: float, spokes: int) -> tuple[list[float], list[int]]:
    verts: list[float] = []
    idx: list[int] = []
    segs = teeth * 4

    def rad_at(i: int) -> float:
        return r_root + tooth_h if (i % 4) in (1, 2) else r_root

    for i in range(segs):
        a0, a1 = 2.0 * math.pi * i / segs, 2.0 * math.pi * (i + 1) / segs
        ro0, ro1 = rad_at(i), rad_at(i + 1)
        c0, s0, c1, s1 = math.cos(a0), math.sin(a0), math.cos(a1), math.sin(a1)
        fi0, fi1 = (r_rim_in * c0, r_rim_in * s0, half_t), (r_rim_in * c1, r_rim_in * s1, half_t)
        fo0, fo1 = (ro0 * c0, ro0 * s0, half_t), (ro1 * c1, ro1 * s1, half_t)
        bi0, bi1 = (r_rim_in * c0, r_rim_in * s0, -half_t), (r_rim_in * c1, r_rim_in * s1, -half_t)
        bo0, bo1 = (ro0 * c0, ro0 * s0, -half_t), (ro1 * c1, ro1 * s1, -half_t)
        _push_tri(verts, idx, fi0, fo0, fo1); _push_tri(verts, idx, fi0, fo1, fi1)
        _push_tri(verts, idx, bi0, bo1, bo0); _push_tri(verts, idx, bi0, bi1, bo1)
        _push_tri(verts, idx, fo0, bo0, bo1); _push_tri(verts, idx, fo0, bo1, fo1)
        _push_tri(verts, idx, fi0, fi1, bi1); _push_tri(verts, idx, fi0, bi1, bi0)

    hub_t = half_t * 1.38
    for i in range(28):
        a0, a1 = 2.0 * math.pi * i / 28, 2.0 * math.pi * (i + 1) / 28
        c0, s0, c1, s1 = math.cos(a0), math.sin(a0), math.cos(a1), math.sin(a1)
        fi0, fi1 = (r_bore * c0, r_bore * s0, hub_t), (r_bore * c1, r_bore * s1, hub_t)
        fo0, fo1 = (r_hub * c0, r_hub * s0, hub_t), (r_hub * c1, r_hub * s1, hub_t)
        bi0, bi1 = (r_bore * c0, r_bore * s0, -hub_t), (r_bore * c1, r_bore * s1, -hub_t)
        bo0, bo1 = (r_hub * c0, r_hub * s0, -hub_t), (r_hub * c1, r_hub * s1, -hub_t)
        _push_tri(verts, idx, fi0, fo0, fo1); _push_tri(verts, idx, fi0, fo1, fi1)
        _push_tri(verts, idx, bi0, bo1, bo0); _push_tri(verts, idx, bi0, bi1, bo1)
        _push_tri(verts, idx, fo0, bo0, bo1); _push_tri(verts, idx, fo0, bo1, fo1)
        _push_tri(verts, idx, fi0, fi1, bi1); _push_tri(verts, idx, fi0, bi1, bi0)

    if spokes > 0 and r_rim_in > r_hub:
        spoke_len = (r_rim_in - r_hub) * 0.54
        mid_r = (r_rim_in + r_hub) * 0.5
        spoke_w = max(0.032, r_root * 0.062)
        for s in range(spokes):
            ang = 2.0 * math.pi * s / spokes
            _push_box(verts, idx, mid_r * math.cos(ang), mid_r * math.sin(ang), 0.0,
                      spoke_len, spoke_w, half_t * 0.68, ang)
            rv_r = (r_rim_in + r_root) * 0.5
            _push_box(verts, idx, rv_r * math.cos(ang), rv_r * math.sin(ang), 0.0,
                      spoke_w * 0.65, spoke_w * 0.65, half_t * 1.24, ang)
    return verts, idx


def build_bezel_ring(r_maj: float, r_min: float, studs: int = 12, n_maj: int = 64, n_min: int = 18) -> tuple[list[float], list[int]]:
    verts: list[float] = []
    idx: list[int] = []
    for i in range(n_maj + 1):
        u = 2.0 * math.pi * i / n_maj
        cu, su = math.cos(u), math.sin(u)
        for j in range(n_min + 1):
            v = 2.0 * math.pi * j / n_min
            cv, sv = math.cos(v), math.sin(v)
            rr = r_maj + r_min * cv
            verts.extend([rr * cu, rr * su, r_min * sv, cv * cu, cv * su, sv])
    stride = n_min + 1
    for i in range(n_maj):
        for j in range(n_min):
            a, b = i * stride + j, (i + 1) * stride + j
            idx.extend([a, b, b + 1, a, b + 1, a + 1])
    for k in range(studs):
        ang = 2.0 * math.pi * k / studs
        sr = r_maj + r_min * 0.55
        _push_box(verts, idx, sr * math.cos(ang), sr * math.sin(ang), 0.0,
                  r_min * 0.95, r_min * 0.55, r_min * 1.15, ang)
    return verts, idx


def build_sphere_mesh(rad: float, stacks: int = 12, slices: int = 18) -> tuple[list[float], list[int]]:
    verts: list[float] = []
    idx: list[int] = []
    for i in range(stacks + 1):
        phi = math.pi * i / stacks
        sp, cp = math.sin(phi), math.cos(phi)
        for j in range(slices + 1):
            th = 2.0 * math.pi * j / slices
            nx, ny, nz = sp * math.cos(th), cp, sp * math.sin(th)
            verts.extend([rad * nx, rad * ny, rad * nz, nx, ny, nz])
    stride = slices + 1
    for i in range(stacks):
        for j in range(slices):
            a, b = i * stride + j, (i + 1) * stride + j
            idx.extend([a, b, b + 1, a, b + 1, a + 1])
    return verts, idx


def build_crystal_mesh(rad: float) -> tuple[list[float], list[int]]:
    verts: list[float] = []
    idx: list[int] = []
    top, bot = (0.0, 0.0, rad * 1.35), (0.0, 0.0, -rad * 1.35)
    ring = [(rad * math.cos(2 * math.pi * i / 8), rad * math.sin(2 * math.pi * i / 8), 0.0) for i in range(8)]
    for i in range(8):
        p0, p1 = ring[i], ring[(i + 1) % 8]
        _push_tri(verts, idx, top, p0, p1)
        _push_tri(verts, idx, bot, p1, p0)
    return verts, idx


def upload_mesh(gl: GLWrapper, verts: list[float], indices: list[int]) -> tuple[int, int, int, int]:
    vao, vbo, ebo = ctypes.c_uint(0), ctypes.c_uint(0), ctypes.c_uint(0)
    gl.glGenVertexArrays(1, ctypes.byref(vao))
    gl.glGenBuffers(1, ctypes.byref(vbo))
    gl.glGenBuffers(1, ctypes.byref(ebo))
    gl.glBindVertexArray(vao.value)
    v_arr = (ctypes.c_float * len(verts))(*verts)
    i_arr = (ctypes.c_uint * len(indices))(*indices)
    gl.glBindBuffer(GL_ARRAY_BUFFER, vbo.value)
    gl.glBufferData(GL_ARRAY_BUFFER, ctypes.sizeof(v_arr), v_arr, GL_STATIC_DRAW)
    gl.glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, ebo.value)
    gl.glBufferData(GL_ELEMENT_ARRAY_BUFFER, ctypes.sizeof(i_arr), i_arr, GL_STATIC_DRAW)
    gl.glEnableVertexAttribArray(0)
    gl.glVertexAttribPointer(0, 3, GL_FLOAT, GL_FALSE, 24, ctypes.c_void_p(0))
    gl.glEnableVertexAttribArray(1)
    gl.glVertexAttribPointer(1, 3, GL_FLOAT, GL_FALSE, 24, ctypes.c_void_p(12))
    gl.glBindVertexArray(0)
    return vao.value, vbo.value, ebo.value, len(indices)


def run_visual_worker(spec_path: str, out_path: str) -> int:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, GLib, Gtk

    spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    base_dur = float(spec["duration"])
    sweep_dur = float(spec["sweep_duration"])
    lang = spec.get("lang", "en")
    global LANG
    LANG = lang
    skip_combos = bool(spec.get("skip_combos", False))
    skip_windowed = bool(spec.get("skip_windowed", False))

    Gtk.init()
    disp = Gdk.Display.get_default()
    if not disp:
        Path(out_path).write_text(json.dumps({"error": "no_display"}), encoding="utf-8")
        return 1

    mons_list = disp.get_monitors()
    monitors = []
    for i in range(mons_list.get_n_items()):
        m = mons_list.get_item(i)
        conn = m.get_connector() or f"mon{i}"
        g = m.get_geometry()
        hz = (m.get_refresh_rate() or 60000) / 1000.0
        monitors.append({
            "idx": i, "obj": m, "connector": conn, "model": m.get_model() or "Display",
            "width": g.width, "height": g.height, "scale": m.get_scale_factor(), "hz": round(hz, 2),
        })

    if not monitors:
        Path(out_path).write_text(json.dumps({"error": "no_monitors"}), encoding="utf-8")
        return 1

    passes: list[dict] = []
    for m in monitors:
        passes.append({"phase": "single_fs", "label": f"{m['connector']} FS", "targets": [m], "win_mode": "fullscreen", "scenes": [0, 1, 2, 3]})
    if not skip_combos and len(monitors) >= 2:
        for pair in itertools.combinations(monitors, 2):
            passes.append({"phase": "combo_pair", "label": " + ".join(x["connector"] for x in pair) + " FS", "targets": list(pair), "win_mode": "fullscreen", "scenes": [0, 1, 2, 3]})
        if len(monitors) >= 3:
            passes.append({"phase": "combo_all", "label": " + ".join(x["connector"] for x in monitors) + " FS", "targets": list(monitors), "win_mode": "fullscreen", "scenes": [0, 1, 2, 3]})
    if not skip_windowed:
        for m in monitors:
            passes.append({"phase": "framed_win", "label": f"{m['connector']} Framed 900x600", "targets": [m], "win_mode": "framed_900x600", "scenes": [1, 3]})
        passes.append({"phase": "floating_win", "label": "Floating 900x600", "targets": [monitors[0]], "win_mode": "floating", "scenes": [0, 1, 2, 3]})

    def scene_dur(sc_idx: int) -> float:
        return sweep_dur if sc_idx == 0 else base_dur

    def warmup_for(pos_in_pass: int) -> float:
        return 0.65 if pos_in_pass == 0 else 0.25

    results: list[dict] = []
    gl_meta: dict[str, str] = {"renderer": "unknown", "version": "unknown"}
    aborted = [False]
    total_steps = sum(len(p["scenes"]) for p in passes)
    step_counter = [0]

    def run_pass(pinfo: dict) -> None:
        if aborted[0]:
            return
        scene_list = pinfo["scenes"]
        app = Gtk.Application(application_id=f"org.mbp.gpu.visual.p{step_counter[0]}")
        win_states: list[dict] = []
        done_flag = [False]
        cur_pos = [0]
        step_base = step_counter[0]
        step_counter[0] += len(scene_list)

        def record_current_scene():
            sc_idx = scene_list[cur_pos[0]]
            scene_id, scene_en, _ = SCENES[sc_idx]
            for st in win_states:
                m = st["mon"]
                stamps = st["stamps"]
                dts = [(stamps[i] - stamps[i - 1]) * 1000.0 for i in range(1, len(stamps))]
                if len(dts) < 5:
                    results.append({
                        "phase": pinfo["phase"], "pass_label": pinfo["label"], "connector": m["connector"],
                        "model": m["model"], "target_hz": m["hz"], "win_mode": pinfo["win_mode"],
                        "scene_id": scene_id, "scene_name": scene_en, "frames": len(dts),
                        "fps": 0.0, "pct_hz": 0.0, "grade": "FAIL",
                        "avg_ms": 0.0, "p95_ms": 0.0, "low1_fps": 0.0, "max_ms": 0.0, "drops": 0,
                    })
                    continue
                sa = sorted(dts)
                avg = statistics.mean(dts)
                p95 = sa[min(len(sa) - 1, int(len(sa) * 0.95))]
                p99 = sa[min(len(sa) - 1, int(len(sa) * 0.99))]
                budget = 1000.0 / max(m["hz"], 1.0)
                drops = sum(1 for d in dts if d > max(budget * 1.35, budget + 3.0))
                fps = 1000.0 / avg
                pct_hz = min(100.0, (fps / max(m["hz"], 1.0)) * 100.0)
                row = {
                    "phase": pinfo["phase"], "pass_label": pinfo["label"], "connector": m["connector"],
                    "model": m["model"], "target_hz": m["hz"], "win_mode": pinfo["win_mode"],
                    "scene_id": scene_id, "scene_name": scene_en, "frames": len(dts),
                    "fps": round(fps, 1), "pct_hz": round(pct_hz, 1), "grade": grade_pct(pct_hz),
                    "avg_ms": round(avg, 1), "p95_ms": round(p95, 1),
                    "low1_fps": round(1000.0 / max(p99, 0.1), 1), "max_ms": round(max(dts), 1), "drops": drops,
                }
                results.append(row)
                print(
                    f"  {pinfo['label']:24s} | {m['connector']:7s} | {scene_en:24s} | "
                    f"{row['fps']:5.1f}/{m['hz']:5.1f}Hz ({row['pct_hz']:5.1f}% {row['grade']:<6s}) | "
                    f"avg={row['avg_ms']:4.1f}ms p95={row['p95_ms']:4.1f}ms 1%={row['low1_fps']:5.1f} d={drops}/{len(dts)}",
                    flush=True,
                )

        def finish_pass():
            if done_flag[0]:
                return
            done_flag[0] = True
            for ws in win_states:
                try:
                    ws["win"].close()
                except Exception:
                    pass
            app.quit()

        def advance_scene():
            if done_flag[0]:
                return
            record_current_scene()
            if cur_pos[0] + 1 < len(scene_list) and not aborted[0]:
                cur_pos[0] += 1
                next_sc = scene_list[cur_pos[0]]
                s_title = SCENES[next_sc][2] if lang == "ru" else SCENES[next_sc][1]
                s_num = step_base + cur_pos[0] + 1
                for st in win_states:
                    st["t0"] = None; st["t_cur"] = 0.0; st["last_hud"] = -1.0; st["stamps"] = []
                    m = st["mon"]
                    st["hud"].set_text(f" {s_num}/{total_steps} · {pinfo['label']} · {m['connector']} {m['width']}×{m['height']}@{m['hz']}Hz · {s_title} ")
            else:
                finish_pass()

        def on_activate(a):
            prov = Gtk.CssProvider()
            prov.load_from_data(b"""
                window { background: #000000; }
                .hud-pill {
                    background: rgba(10, 12, 18, 0.78);
                    border: 1px solid rgba(255, 255, 255, 0.14);
                    border-radius: 10px;
                    padding: 6px 14px;
                    margin: 14px;
                    font-family: monospace;
                    font-size: 12px;
                    color: #e4eaf4;
                }
            """)
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            init_title = SCENES[scene_list[0]][2] if lang == "ru" else SCENES[scene_list[0]][1]

            for idx_w, m in enumerate(pinfo["targets"]):
                win = Gtk.ApplicationWindow(application=a, title=f"MBP GPU Test — {pinfo['label']}")
                overlay = Gtk.Overlay()
                area = Gtk.GLArea()
                area.set_has_depth_buffer(True); area.set_auto_render(True)
                area.set_hexpand(True); area.set_vexpand(True)

                hud = Gtk.Label(
                    label=f" {step_base + 1}/{total_steps} · {pinfo['label']} · {m['connector']} {m['width']}×{m['height']}@{m['hz']}Hz · {init_title} ",
                    xalign=0.0,
                )
                hud.add_css_class("hud-pill"); hud.set_halign(Gtk.Align.START); hud.set_valign(Gtk.Align.START)
                overlay.set_child(area); overlay.add_overlay(hud); win.set_child(overlay)

                key_ctrl = Gtk.EventControllerKey()

                def on_key(_c, keyval, _keycode, _state):
                    if keyval == Gdk.KEY_Escape:
                        aborted[0] = True
                        finish_pass()
                        return True
                    return False

                key_ctrl.connect("key-pressed", on_key)
                win.add_controller(key_ctrl)

                st = {
                    "is_leader": idx_w == 0, "win": win, "area": area, "hud": hud, "mon": m,
                    "gl": None, "quad_prog": 0, "quad_vao": 0, "mech_prog": 0,
                    "u_q": {}, "u_m": {}, "meshes": {},
                    "t0": None, "t_cur": 0.0, "last_hud": -1.0, "stamps": [],
                }

                def on_realize(gl_area, state=st):
                    gl_area.make_current()
                    if gl_area.get_error() is not None:
                        return
                    ctx = gl_area.get_context()
                    gl = GLWrapper(bool(ctx and ctx.get_use_es()))
                    state["gl"] = gl
                    if gl_meta["renderer"] == "unknown":
                        r_raw, v_raw = gl.glGetString(GL_RENDERER), gl.glGetString(GL_VERSION)
                        if r_raw: gl_meta["renderer"] = r_raw.decode("utf-8", errors="ignore")
                        if v_raw: gl_meta["version"] = v_raw.decode("utf-8", errors="ignore")
                    qp = gl.compile_program(QUAD_VS, QUAD_FS)
                    state["quad_prog"] = qp
                    state["u_q"] = {k: gl.glGetUniformLocation(qp, k.encode()) for k in ("u_res", "u_time", "u_dur", "u_mode", "u_box")}
                    qvao = ctypes.c_uint(0)
                    gl.glGenVertexArrays(1, ctypes.byref(qvao))
                    state["quad_vao"] = qvao.value
                    if 3 in scene_list:
                        mp = gl.compile_program(MECH_VS, MECH_FS)
                        state["mech_prog"] = mp
                        state["u_m"] = {k: gl.glGetUniformLocation(mp, k.encode()) for k in ("u_mvp", "u_model", "u_color", "u_metal", "u_emissive", "u_cam", "u_orbit_light")}
                        state["meshes"]["gear_master"] = upload_mesh(gl, *build_skeleton_gear(24, 0.16, 0.30, 0.72, 0.90, 0.13, 0.13, 6))
                        state["meshes"]["gear_crown"] = upload_mesh(gl, *build_skeleton_gear(32, 0.88, 1.02, 1.18, 1.38, 0.11, 0.09, 8))
                        state["meshes"]["gear_brass"] = upload_mesh(gl, *build_skeleton_gear(14, 0.11, 0.21, 0.42, 0.55, 0.11, 0.12, 5))
                        state["meshes"]["gear_blue"] = upload_mesh(gl, *build_skeleton_gear(12, 0.10, 0.19, 0.36, 0.48, 0.10, 0.11, 4))
                        state["meshes"]["gear_pinion"] = upload_mesh(gl, *build_skeleton_gear(10, 0.08, 0.15, 0.26, 0.37, 0.09, 0.13, 3))
                        state["meshes"]["bezel_outer"] = upload_mesh(gl, *build_bezel_ring(1.92, 0.055, studs=12, n_maj=64, n_min=16))
                        state["meshes"]["bezel_inner"] = upload_mesh(gl, *build_bezel_ring(1.56, 0.045, studs=8, n_maj=56, n_min=14))
                        state["meshes"]["sat_orb"] = upload_mesh(gl, *build_sphere_mesh(0.11, 12, 18))
                        state["meshes"]["crystal"] = upload_mesh(gl, *build_crystal_mesh(0.24))

                def on_unrealize(gl_area, state=st):
                    gl = state.get("gl")
                    if not gl:
                        return
                    gl_area.make_current()
                    if state["quad_prog"]: gl.glDeleteProgram(state["quad_prog"])
                    if state["mech_prog"]: gl.glDeleteProgram(state["mech_prog"])
                    if state["quad_vao"]:
                        v = ctypes.c_uint(state["quad_vao"]); gl.glDeleteVertexArrays(1, ctypes.byref(v))
                    for vao, vbo, ebo, _ in state["meshes"].values():
                        for fn, handle in ((gl.glDeleteVertexArrays, vao), (gl.glDeleteBuffers, vbo), (gl.glDeleteBuffers, ebo)):
                            h = ctypes.c_uint(handle); fn(1, ctypes.byref(h))
                    state["meshes"].clear()

                def on_render(gl_area, _ctx, state=st):
                    gl: GLWrapper | None = state["gl"]
                    if not gl or not state["quad_prog"]:
                        return False
                    sc_idx = scene_list[cur_pos[0]]
                    sf = gl_area.get_scale_factor() or 1
                    w, h = max(1, gl_area.get_width() * sf), max(1, gl_area.get_height() * sf)
                    gl.glViewport(0, 0, w, h)
                    gl.glDisable(GL_DEPTH_TEST)
                    gl.glClearColor(0.0, 0.0, 0.0, 1.0)
                    gl.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)

                    if pinfo["win_mode"] == "framed_900x600":
                        bw = min(900.0 * sf, w * 0.92) / w
                        bh = min(600.0 * sf, h * 0.88) / h
                        box = (0.5 - bw * 0.5, 0.5 - bh * 0.5, 0.5 + bw * 0.5, 0.5 + bh * 0.5)
                    else:
                        box = (0.0, 0.0, 1.0, 1.0)

                    t = max(0.0, state["t_cur"] - warmup_for(cur_pos[0]))
                    uq = state["u_q"]
                    gl.glUseProgram(state["quad_prog"])
                    gl.glUniform2f(uq["u_res"], float(w), float(h))
                    gl.glUniform1f(uq["u_time"], float(t))
                    gl.glUniform1f(uq["u_dur"], float(scene_dur(sc_idx)))
                    gl.glUniform1i(uq["u_mode"], int(sc_idx))
                    gl.glUniform4f(uq["u_box"], *box)
                    gl.glBindVertexArray(state["quad_vao"])
                    gl.glDrawArrays(GL_TRIANGLES, 0, 3)

                    if sc_idx == 3 and state["mech_prog"]:
                        vx, vy = int(box[0] * w), int(box[1] * h)
                        vw, vh = max(1, int((box[2] - box[0]) * w)), max(1, int((box[3] - box[1]) * h))
                        gl.glViewport(vx, vy, vw, vh)
                        gl.glEnable(GL_DEPTH_TEST)
                        gl.glUseProgram(state["mech_prog"])
                        proj = _mat4_persp(42.0, vw / max(vh, 1.0), 0.1, 35.0)
                        cam_z = 5.8
                        view = _mat4_mul(_mat4_trans(0.0, 0.0, -cam_z), _mat4_rot_x(0.32 * math.sin(t * 0.48) + 0.12))
                        view = _mat4_mul(view, _mat4_rot_y(0.42 * math.sin(t * 0.36)))
                        vp = _mat4_mul(proj, view)
                        um = state["u_m"]
                        gl.glUniform3f(um["u_cam"], 0.0, 0.0, cam_z)
                        ox, oy, oz = 2.15 * math.cos(t * 1.45), 1.45 * math.sin(t * 1.45), 1.30 * math.sin(t * 0.95) + 0.8
                        gl.glUniform3f(um["u_orbit_light"], ox, oy, oz)

                        def draw_part(mesh_key, model, col, metal, emissive=0.0):
                            vao, _, _, count = state["meshes"][mesh_key]
                            mvp = _mat4_mul(vp, model)
                            gl.glUniformMatrix4fv(um["u_mvp"], 1, GL_FALSE, (ctypes.c_float * 16)(*mvp))
                            gl.glUniformMatrix4fv(um["u_model"], 1, GL_FALSE, (ctypes.c_float * 16)(*model))
                            gl.glUniform3f(um["u_color"], *col)
                            gl.glUniform1f(um["u_metal"], metal)
                            gl.glUniform1f(um["u_emissive"], emissive)
                            gl.glBindVertexArray(vao)
                            gl.glDrawElements(GL_TRIANGLES, count, GL_UNSIGNED_INT, ctypes.c_void_p(0))

                        draw_part("gear_crown", _mat4_mul(_mat4_trans(0.0, 0.0, -0.42), _mat4_rot_z(-t * 0.45)), (0.34, 0.38, 0.46), 0.85)
                        draw_part("gear_master", _mat4_rot_z(t * 0.95), (0.80, 0.84, 0.90), 0.92)
                        draw_part("gear_brass", _mat4_mul(_mat4_trans(1.52, 0.0, 0.03), _mat4_rot_z(-t * 0.95 * (24.0 / 14.0) + 0.22)), (0.90, 0.70, 0.34), 0.94)
                        draw_part("gear_blue", _mat4_mul(_mat4_trans(-1.04, 1.00, 0.04), _mat4_rot_z(-t * 0.95 * 2.0 + 0.10)), (0.28, 0.64, 0.98), 0.88)
                        draw_part("gear_pinion", _mat4_mul(_mat4_trans(-0.98, -0.92, 0.06), _mat4_rot_z(-t * 0.95 * 2.4)), (0.90, 0.48, 0.38), 0.90)
                        draw_part("bezel_outer", _mat4_mul(_mat4_rot_x(t * 0.62), _mat4_rot_y(t * 0.41)), (0.64, 0.70, 0.80), 0.90)
                        draw_part("bezel_inner", _mat4_mul(_mat4_rot_y(-t * 0.84), _mat4_rot_x(t * 0.54)), (0.82, 0.64, 0.36), 0.92)
                        draw_part("crystal", _mat4_mul(_mat4_trans(0.0, 0.0, 0.26), _mat4_mul(_mat4_rot_y(t * 1.9), _mat4_rot_x(t * 1.1))), (0.26, 0.84, 1.00), 0.75, emissive=0.22 + 0.14 * math.sin(t * 3.5))
                        draw_part("sat_orb", _mat4_trans(ox, oy, oz), (0.35, 0.88, 1.00), 0.4, emissive=0.55)
                        draw_part("sat_orb", _mat4_trans(-2.0 * math.cos(t * 1.15 + 2.1), 1.7 * math.sin(t * 1.15 + 2.1), -0.9 * math.cos(t * 0.9)), (1.00, 0.76, 0.32), 0.4, emissive=0.45)
                        draw_part("sat_orb", _mat4_trans(1.65 * math.sin(t * 1.75), -1.85 * math.cos(t * 1.75), 1.1 * math.sin(t * 1.2)), (0.58, 0.95, 0.72), 0.4, emissive=0.45)

                    gl.glBindVertexArray(0)
                    return True

                area.connect("realize", on_realize)
                area.connect("unrealize", on_unrealize)
                area.connect("render", on_render)

                def on_tick(_widget, fc, state=st):
                    if done_flag[0]:
                        return GLib.SOURCE_REMOVE
                    now = fc.get_frame_time() / 1e6
                    if state["t0"] is None:
                        state["t0"] = now
                    el = now - state["t0"]
                    state["t_cur"] = el
                    sc_i = scene_list[cur_pos[0]]
                    dur_cur = scene_dur(sc_i)
                    wu = warmup_for(cur_pos[0])
                    if el >= wu:
                        state["stamps"].append(now)
                    state["area"].queue_render()
                    if el >= wu and (el - state["last_hud"]) >= 0.5 and len(state["stamps"]) >= 6:
                        state["last_hud"] = el
                        recent = state["stamps"][-30:]
                        rdts = [(recent[i] - recent[i - 1]) * 1000.0 for i in range(1, len(recent))]
                        if rdts:
                            avg_ms = statistics.mean(rdts)
                            fps = 1000.0 / max(avg_ms, 0.1)
                            pct = min(100, int((el - wu) / dur_cur * 100))
                            mm = state["mon"]
                            s_title = SCENES[sc_i][2] if lang == "ru" else SCENES[sc_i][1]
                            state["hud"].set_text(f" {step_base + cur_pos[0] + 1}/{total_steps} · {pinfo['label']} · {mm['connector']} {mm['width']}×{mm['height']}@{mm['hz']}Hz · {s_title} · {fps:5.1f} FPS ({avg_ms:4.1f} ms) · {pct}% ")
                    if state["is_leader"] and el >= (dur_cur + wu):
                        advance_scene()
                    return GLib.SOURCE_CONTINUE

                area.add_tick_callback(on_tick)
                if pinfo["win_mode"] == "floating":
                    win.set_default_size(900, 600)
                else:
                    win.fullscreen_on_monitor(m["obj"])
                win.present()
                win_states.append(st)

            max_ms = int((sum(scene_dur(s) + warmup_for(i) for i, s in enumerate(scene_list)) + 8.0) * 1000)
            GLib.timeout_add(max_ms, lambda: (finish_pass(), False)[1])

        app.connect("activate", on_activate)
        app.run(None)

    for pinfo in passes:
        if aborted[0]:
            break
        run_pass(pinfo)

    Path(out_path).write_text(json.dumps({
        "gl_renderer": gl_meta["renderer"], "gl_version": gl_meta["version"], "aborted": aborted[0],
        "monitors": [{k: v for k, v in m.items() if k != "obj"} for m in monitors], "results": results,
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0


# =========================================================================
# Real Overview / "All Windows" Swipe Benchmark (Kernel tracefs vblank)
# =========================================================================

def get_card_vblank_seqs(hw: HardwareCtx) -> dict[str, dict[str, int]]:
    class Req(ctypes.Structure):
        _fields_ = [("type", ctypes.c_uint), ("sequence", ctypes.c_uint), ("signal", ctypes.c_ulong)]

    class Rep(ctypes.Structure):
        _fields_ = [("type", ctypes.c_uint), ("sequence", ctypes.c_uint), ("sec", ctypes.c_long), ("usec", ctypes.c_long)]

    class U(ctypes.Union):
        _fields_ = [("req", Req), ("rep", Rep)]

    cards = [c for c in (hw.igpu_num, hw.dgpu_num if hw.dgpu_active() else "") if c]
    out: dict[str, dict[str, int]] = {}
    for idx in cards:
        pipes: dict[str, int] = {}
        try:
            fd = os.open(f"/dev/dri/card{idx}", os.O_RDWR | os.O_CLOEXEC)
            try:
                for p in range(4):
                    v = U()
                    v.req.type = 1 | (p << 1)
                    try:
                        fcntl.ioctl(fd, 0xC018643A, v)
                        pipes[str(p)] = int(v.rep.sequence)
                    except OSError:
                        pass
            finally:
                os.close(fd)
        except OSError:
            pass
        out[idx] = pipes
    return out


def map_pipes_to_connectors(hw: HardwareCtx) -> dict[str, str]:
    """Best-effort map of 'c<card>:p<pipe>' -> connector name (e.g. 'DP-3')."""
    mapping: dict[str, str] = {}
    for c in [x for x in (hw.igpu_num, hw.dgpu_num if hw.dgpu_active() else "") if x]:
        sp = Path(f"/sys/kernel/debug/dri/{c}/state")
        if not sp.is_file():
            continue
        txt = read_text(sp)
        crtc_idx: dict[str, int] = {}
        pipe_i = 0
        for ln in txt.splitlines():
            m = re.match(r"^crtc\[\d+\]:\s*(\S+)", ln)
            if m:
                crtc_idx[m.group(1)] = pipe_i
                pipe_i += 1
        cur_conn = ""
        for ln in txt.splitlines():
            mc = re.match(r"^connector\[\d+\]:\s*(\S+)", ln)
            if mc:
                cur_conn = mc.group(1)
                continue
            mcr = re.match(r"^\s+crtc=(\S+)", ln)
            if mcr and cur_conn and mcr.group(1) in crtc_idx:
                mapping[f"c{c}:p{crtc_idx[mcr.group(1)]}"] = cur_conn
    return mapping


def get_active_monitors_gdk(hw: HardwareCtx) -> list[dict]:
    code = """
import gi, json
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gtk, Gdk
Gtk.init()
out = []
d = Gdk.Display.get_default()
if d:
    ms = d.get_monitors()
    for i in range(ms.get_n_items()):
        m = ms.get_item(i); g = m.get_geometry()
        out.append({"connector": m.get_connector() or f"mon{i}", "model": m.get_model() or "Display",
                    "width": g.width, "height": g.height, "scale": m.get_scale_factor(),
                    "hz": round((m.get_refresh_rate() or 60000) / 1000.0, 2)})
print(json.dumps(out))
"""
    r = hw.run_as_user([sys.executable, "-c", code], timeout=10)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        return []


def run_overview_suite(hw: HardwareCtx, cycles: int, fast: bool, manual_swipe: bool, manual_secs: float) -> tuple[list[dict], list[dict]]:
    monitors = get_active_monitors_gdk(hw)
    if monitors:
        print("  " + tr("Active monitors:", "Активные мониторы:"), flush=True)
        for m in monitors:
            print(f"    - {m['connector']} ({m['model']}): {m['width']}×{m['height']} @ {m['hz']} Hz (scale {m['scale']}×)", flush=True)

    tr_dir = Path("/sys/kernel/tracing")
    ev_en = tr_dir / "events/drm/drm_vblank_event_delivered/enable"
    if not hw.is_root or not ev_en.exists():
        return monitors, []
    if not manual_swipe and hw.de not in ("gnome", "kde"):
        print("  " + tr(f"DE={hw.de}: use --manual-swipe to record your real 3-finger gesture.", f"DE={hw.de}: используй --manual-swipe для записи твоего жеста 3 пальцами."), flush=True)
        return monitors, []

    pipe_map = map_pipes_to_connectors(hw)
    mon_hz = {m["connector"]: m["hz"] for m in monitors}
    orig_dpm = read_text(hw.dgpu_sys / "power_dpm_force_performance_level") if (hw.dgpu_sys and hw.dgpu_active()) else ""

    blur_was_on = False
    if hw.de == "gnome":
        blur_was_on = bool(re.search(r"State:\s*(ACTIVE|ENABLED)", hw.run_as_user(["gnome-extensions", "info", "blur-my-shell@aunetx"]).stdout))
    elif hw.de == "kde":
        r = hw.run_as_user(["gdbus", "call", "--session", "--dest", "org.kde.KWin", "--object-path", "/Effects", "--method", "org.kde.kwin.Effects.isEffectLoaded", "blur"])
        blur_was_on = "true" in r.stdout.lower()

    def set_blur(on: bool) -> None:
        if not blur_was_on:
            return
        if hw.de == "gnome":
            hw.run_as_user(["gnome-extensions", "enable" if on else "disable", "blur-my-shell@aunetx"])
        elif hw.de == "kde":
            method = "org.kde.kwin.Effects.loadEffect" if on else "org.kde.kwin.Effects.unloadEffect"
            hw.run_as_user(["gdbus", "call", "--session", "--dest", "org.kde.KWin", "--object-path", "/Effects", "--method", method, "blur"])

    def set_overview(active: bool) -> None:
        if hw.de == "gnome":
            hw.run_as_user(["gdbus", "call", "--session", "--dest", "org.gnome.Shell", "--object-path", "/org/gnome/Shell",
                            "--method", "org.freedesktop.DBus.Properties.Set", "org.gnome.Shell", "OverviewActive", f"<{'true' if active else 'false'}>"])
        elif hw.de == "kde":
            hw.run_as_user(["gdbus", "call", "--session", "--dest", "org.kde.kglobalaccel", "--object-path", "/component/kwin",
                            "--method", "org.kde.kglobalaccel.Component.invokeShortcut", "Overview"])

    helper_code = """
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gtk
app = Gtk.Application(application_id="org.mbp.gpu.test.ovwins")
def on_act(a):
    ms = Gdk.Display.get_default().get_monitors()
    for i in range(ms.get_n_items()):
        m = ms.get_item(i)
        conn = m.get_connector() or f"mon{i}"
        win = Gtk.ApplicationWindow(application=a, title=f"Overview Test — {conn}")
        lbl = Gtk.Label(label=f"Real window on {conn} ({m.get_model()})\\nLeave open during Overview / 3-finger swipe test.")
        lbl.set_margin_top(24); lbl.set_margin_bottom(24); lbl.set_margin_start(32); lbl.set_margin_end(32)
        win.set_child(lbl)
        if not conn.startswith("eDP"): win.fullscreen_on_monitor(m)
        else: win.set_default_size(1000, 640)
        win.present()
app.connect("activate", on_act)
app.run(None)
"""
    dgpu_hwmon = (sorted((hw.dgpu_sys / "hwmon").glob("hwmon*")) or [None])[0] if (hw.dgpu_sys and hw.dgpu_active()) else None
    hz_clk = os.sysconf("SC_CLK_TCK")
    bg_proc = None
    trials_out: list[dict] = []

    def read_jiffies() -> int:
        if not hw.comp_pid:
            return 0
        parts = read_text(f"/proc/{hw.comp_pid}/stat").split()
        return (int(parts[13]) + int(parts[14])) if len(parts) > 15 else 0

    def sample_clocks(i9_m: int, sc_m: int, mc_m: int) -> tuple[int, int, int]:
        if hw.igpu_num:
            i9_m = max(i9_m, int(read_text(f"/sys/class/drm/card{hw.igpu_num}/gt_act_freq_mhz", "0") or 0))
        if dgpu_hwmon and hw.dgpu_active():
            sc_m = max(sc_m, int(read_text(dgpu_hwmon / "freq1_input", "0") or 0) // 1_000_000)
            mc_m = max(mc_m, int(read_text(dgpu_hwmon / "freq2_input", "0") or 0) // 1_000_000)
        return i9_m, sc_m, mc_m

    def analyze_trace(label: str, cpu_pct: float, i9_m: int, sc_m: int, mc_m: int, seq_info: dict) -> dict:
        refs = [(sq, f"c{c}:p{p}") for c, ps in seq_info.items() for p, sq in ps.items() if sq > 0]
        by_stream: dict[tuple[str, str], list[tuple[float, int]]] = {}
        for ln in read_text(tr_dir / "trace").splitlines():
            m = re.search(r"(\d+\.\d+):\s+drm_vblank_event_delivered:.*file=([0-9a-f]+),\s+crtc=(\d+),\s+seq=(\d+)", ln)
            if m:
                by_stream.setdefault((m.group(2), m.group(3)), []).append((float(m.group(1)), int(m.group(4))))
        write_sysfs(tr_dir / "trace", "")
        streams: dict[str, dict] = {}
        parts = []
        for (_fl, _crtc), evs in sorted(by_stream.items()):
            if len(evs) < 5:
                continue
            act = [d for d in [(evs[i][0] - evs[i - 1][0]) * 1000.0 for i in range(1, len(evs))] if d < 140.0]
            if len(act) < 4:
                continue
            sa = sorted(act)
            avg = statistics.mean(act)
            p50, p95 = sa[len(sa) // 2], sa[min(len(sa) - 1, int(len(sa) * 0.95))]
            tag = "?"
            if refs:
                best = min(refs, key=lambda x: abs(x[0] - evs[0][1]))
                if abs(best[0] - evs[0][1]) < 25000:
                    tag = best[1]
            disp_name = pipe_map.get(tag, tag)
            thz = mon_hz.get(disp_name, 60.0)
            budget = 1000.0 / max(thz, 1.0)
            drops = sum(1 for d in act if d > max(budget * 1.35, budget + 3.0))
            fps = 1000.0 / avg
            streams[disp_name] = {"pipe": tag, "fps": round(fps, 1), "target_hz": thz, "avg_ms": round(avg, 1),
                                  "p50_ms": round(p50, 1), "p95_ms": round(p95, 1), "max_ms": round(max(act), 1),
                                  "drops": drops, "frames": len(act)}
            parts.append(f"{disp_name}:{fps:4.1f}fps(p95={p95:.1f}ms,d={drops}/{len(act)})")
        print(f"  {label:26s} | {hw.de.upper()} CPU {cpu_pct:5.1f}% | i915 {i9_m:4d}MHz | dGPU {sc_m:4d}/{mc_m:<4d} | " + " ; ".join(parts), flush=True)
        return {"label": label, "de": hw.de, "cpu_pct": cpu_pct, "i915_mhz": i9_m, "dgpu_sclk": sc_m, "dgpu_mclk": mc_m, "streams": streams}

    try:
        if not manual_swipe:
            env_args = []
            if hw.run_uid is not None:
                env_args += [f"XDG_RUNTIME_DIR=/run/user/{hw.run_uid}", f"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{hw.run_uid}/bus"]
            if hw.wayland_display: env_args.append(f"WAYLAND_DISPLAY={hw.wayland_display}")
            if hw.display: env_args.append(f"DISPLAY={hw.display}")
            bg_proc = subprocess.Popen(["runuser", "-u", hw.run_user, "--", "env", *env_args, sys.executable, "-c", helper_code],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(1.0)

        if manual_swipe:
            trials = [("Manual 3-finger (Blur ON)", None, True)]
            if blur_was_on:
                trials.append(("Manual 3-finger (Blur OFF)", None, False))
            for label, _dpm, blur_on in trials:
                set_blur(blur_on)
                input(">>> " + tr(
                    f"Press Enter, then swipe UP & DOWN with 3 fingers continuously for {int(manual_secs)}s [{label}]... ",
                    f"Нажми Enter и плавно свайпай 3 пальцами ВВЕРХ/ВНИЗ {int(manual_secs)} с [{label}]... ",
                ))
                seq_info = get_card_vblank_seqs(hw)
                j0, t0 = read_jiffies(), time.monotonic()
                write_sysfs(tr_dir / "tracing_on", "0"); write_sysfs(tr_dir / "trace", "")
                write_sysfs(ev_en, "1"); write_sysfs(tr_dir / "tracing_on", "1")
                i9_m = sc_m = mc_m = 0
                end_t = time.monotonic() + manual_secs
                while time.monotonic() < end_t:
                    time.sleep(0.25)
                    i9_m, sc_m, mc_m = sample_clocks(i9_m, sc_m, mc_m)
                write_sysfs(tr_dir / "tracing_on", "0"); write_sysfs(ev_en, "0")
                cpu_pct = round(((read_jiffies() - j0) / hz_clk) / max(time.monotonic() - t0, 0.01) * 100.0, 1)
                trials_out.append(analyze_trace(label, cpu_pct, i9_m, sc_m, mc_m, seq_info))
        else:
            if blur_was_on:
                trials = [("dGPU=auto, Blur=ON", "auto", True), ("dGPU=auto, Blur=OFF", "auto", False)]
                if not fast and hw.dgpu_active():
                    trials += [("dGPU=high, Blur=ON", "high", True), ("dGPU=high, Blur=OFF", "high", False)]
            else:
                trials = [("dGPU=auto (Blur N/A)", "auto", False)]
                if not fast and hw.dgpu_active():
                    trials.append(("dGPU=high (Blur N/A)", "high", False))
            print(f"\n  {C_BLD}" + tr(f"Overview / All-Windows ({cycles}x open/close — do not move mouse):", f"Обзор всех окон / Overview ({cycles} циклов — не двигай мышку):") + C_RST, flush=True)
            for label, dpm_lvl, blur_on in trials:
                if hw.dgpu_sys and hw.dgpu_active():
                    write_sysfs(hw.dgpu_sys / "power_dpm_force_performance_level", dpm_lvl)
                set_blur(blur_on)
                if hw.de == "gnome":
                    set_overview(False)
                time.sleep(0.6)
                seq_info = get_card_vblank_seqs(hw)
                j0, t0 = read_jiffies(), time.monotonic()
                write_sysfs(tr_dir / "tracing_on", "0"); write_sysfs(tr_dir / "trace", "")
                write_sysfs(ev_en, "1"); write_sysfs(tr_dir / "tracing_on", "1")
                i9_m = sc_m = mc_m = 0
                for _ in range(cycles):
                    set_overview(True); time.sleep(0.24)
                    i9_m, sc_m, mc_m = sample_clocks(i9_m, sc_m, mc_m); time.sleep(0.26)
                    set_overview(False); time.sleep(0.24)
                    i9_m, sc_m, mc_m = sample_clocks(i9_m, sc_m, mc_m); time.sleep(0.22)
                write_sysfs(tr_dir / "tracing_on", "0"); write_sysfs(ev_en, "0")
                cpu_pct = round(((read_jiffies() - j0) / hz_clk) / max(time.monotonic() - t0, 0.01) * 100.0, 1)
                trials_out.append(analyze_trace(label, cpu_pct, i9_m, sc_m, mc_m, seq_info))
    finally:
        if bg_proc:
            bg_proc.terminate()
            try: bg_proc.wait(timeout=2)
            except subprocess.TimeoutExpired: bg_proc.kill()
        write_sysfs(tr_dir / "tracing_on", "0"); write_sysfs(ev_en, "0")
        if hw.de == "gnome": set_overview(False)
        if blur_was_on: set_blur(True)
        if orig_dpm and hw.dgpu_sys and hw.dgpu_active():
            write_sysfs(hw.dgpu_sys / "power_dpm_force_performance_level", orig_dpm)

    return monitors, trials_out


# =========================================================================
# Main Coordinator & Report Writer
# =========================================================================

class Runner:
    def __init__(self, hw: HardwareCtx) -> None:
        self.hw = hw
        self.checks: list[dict] = []
        self.counts = {"PASS": 0, "WARN": 0, "FAIL": 0, "SKIP": 0}
        self.noise = {"adding_stream_err28": 0, "gmux_s3_timeout": 0, "edp2_no_edid": 0}
        self.visual_runs: list[dict] = []
        self.monitors_info: list[dict] = []
        self.overview_trials: list[dict] = []

    def rec(self, status: str, name: str, detail: str) -> None:
        self.counts[status] += 1
        self.checks.append({"status": status, "name": name, "detail": detail})
        col = {"PASS": C_GRN, "WARN": C_YLW, "FAIL": C_RED, "SKIP": C_DIM}[status]
        print(f"  {col}[{status:<4s}]{C_RST} {name} — {detail}", flush=True)

    def run_quick(self) -> None:
        hw = self.hw
        hdr("=== 1. " + tr("Kernel Module, Parameters & Services", "Модуль ядра, параметры и сервисы") + " ===")
        req_params = ("runpm_px", "disable_muxed_edp", "si_dpm_fix_dc_mclk", "si_dpm_s3_ac_resync")
        all_params = ("runpm_px", "disable_muxed_edp", "hotplug_wake", "skip_dgpu_codecs", "si_dpm_fix_dc_mclk", "si_dpm_fix_dc_sclk", "si_dpm_s3_ac_resync")
        p_str, p_bad = [], []
        for p in all_params:
            pf = Path(f"/sys/module/apple_gmux/parameters/{p}")
            val = read_text(pf, "MISSING") if pf.exists() else "MISSING"
            p_str.append(f"{p}={val}")
            if p in req_params and val not in ("Y", "1"):
                p_bad.append(f"{p}={val}")
        self.rec("PASS" if not p_bad else "WARN", "apple_gmux params", " ".join(p_str) if not p_bad else f"unexpected: {' '.join(p_bad)}")

        jk = subprocess.run(["journalctl", "-k", "-b", "0", "--no-pager"], capture_output=True, text=True, check=False)
        if jk.returncode == 0 and jk.stdout:
            g_open = jk.stdout.count("armed DRM_SWITCH_POWER_CHANGING open-race guard")
            g_dpm = jk.stdout.count("armed si_dpm DC MCLK guard")
            m_btf = re.findall(r"btf_offsets=[01]", jk.stdout)
            self.rec("PASS" if (g_open > 0 and g_dpm > 0) else "WARN", "v2.2 kernel guards",
                     f"open-race={'armed' if g_open else 0}, si_dpm={'armed' if g_dpm else 0} ({m_btf[-1] if m_btf else 'unknown'})")
        else:
            self.rec("SKIP", "v2.2 kernel guards", "journalctl -k unavailable")

        if hw.audio_sys and (hw.audio_sys / "power" / "control").exists():
            h_ps = read_text("/sys/module/snd_hda_intel/parameters/power_save", "?")
            h_psc = read_text("/sys/module/snd_hda_intel/parameters/power_save_controller", "?")
            self.rec("PASS" if (h_ps != "0" and h_psc == "Y") else "WARN", f"HDA audio ({hw.audio_bdf})",
                     f"power_save={h_ps}, controller={h_psc}, runtime={hw.audio_rs()}")

        svc_ok, svc_bad = [], []
        for svc in ("macbook-dgpu-off.service", "mbp-fan-ctl.service"):
            if svc in subprocess.run(["systemctl", "list-unit-files", svc], capture_output=True, text=True, check=False).stdout:
                st = subprocess.run(["systemctl", "is-active", svc], capture_output=True, text=True, check=False).stdout.strip()
                svc_ok.append(f"{svc.removesuffix('.service')}={st}")
                if st != "active": svc_bad.append(f"{svc}={st}")
        if subprocess.run(["systemctl", "is-active", "mbpfan.service"], capture_output=True, text=True, check=False).stdout.strip() == "active":
            svc_bad.append("mbpfan=active(conflicts)")
        if hw.run_uid is not None and Path(f"/run/user/{hw.run_uid}/bus").is_socket():
            sync_st = hw.run_as_user(["systemctl", "--user", "is-active", "mbp-gpu-sync.service"]).stdout.strip() or "unknown"
            svc_ok.append(f"mbp-gpu-sync={sync_st}")
            if sync_st != "active": svc_bad.append(f"mbp-gpu-sync={sync_st}")
        self.rec("PASS" if not svc_bad else "WARN", "services", " ".join(svc_ok) if not svc_bad else f"{' '.join(svc_bad)} ({' '.join(svc_ok)})")

        if hw.dgpu_active():
            pm_line = hw.read_pm_line()
            detail = f"active/D0, {pm_line}" if pm_line else f"active/D0, control={read_text(hw.dgpu_sys / 'power' / 'control', '?')}, audio={hw.audio_rs()}"
            self.rec("PASS", "dGPU current state", detail)
        else:
            rs, ps = hw.dgpu_rs(), hw.dgpu_ps()
            self.rec("PASS" if (rs == "suspended" and ps == "D3cold") else "WARN", "dGPU idle state",
                     f"{rs}/{ps}{' (0W)' if ps == 'D3cold' else ''}, audio={hw.audio_rs()}")

        hdr("=== 2. " + tr("Displays & Muxed eDP-2 Guard", "Мониторы и защита eDP-2") + " ===")
        exts = hw.get_ext_connectors()
        for c in exts:
            print(f"  {c['name']}: {c['status']} (enabled={c['enabled']}, top_mode={c['top_mode']})", flush=True)
        if hw.run_home and (hw.run_home / ".config" / "monitors.xml").is_file():
            try:
                tree = ET.parse(hw.run_home / ".config" / "monitors.xml")
                seen: set[str] = set()
                for cfg in tree.findall("configuration"):
                    parts = []
                    for lm in cfg.findall("logicalmonitor"):
                        sc = lm.findtext("scale", "1")
                        for m in lm.findall("monitor"):
                            sp, md = m.find("monitorspec"), m.find("mode")
                            if sp is not None and md is not None:
                                parts.append(f"{sp.findtext('product', '?')} {md.findtext('width')}x{md.findtext('height')}@{float(md.findtext('rate', '0') or 0):.2f}Hz x{sc}")
                    line = " | ".join(parts)
                    if line and line not in seen:
                        seen.add(line); print("  monitors.xml: " + line, flush=True)
            except Exception:
                pass
        if hw.dgpu_card:
            edps = [f"{e.name}={read_text(e / 'status')}/{read_text(e / 'enabled')}"
                    for e in sorted(Path("/sys/class/drm").glob(f"{hw.dgpu_card}-eDP-*")) if (e / "status").is_file()]
            if edps:
                edp_s = " ".join(edps)
                self.rec("WARN" if ("/enabled" in edp_s and "apple_gmux.force_igd=1" in read_text("/proc/cmdline")) else "PASS", "muxed eDP-2", edp_s)
        conn_exts = [c for c in exts if c["status"] == "connected"]
        if conn_exts:
            en_cnt = sum(1 for c in conn_exts if c["enabled"] == "enabled")
            self.rec("PASS" if en_cnt == len(conn_exts) else "FAIL", "external monitors", f"{en_cnt}/{len(conn_exts)} connected & enabled")
        else:
            self.rec("SKIP", "external monitors", tr("none connected right now", "сейчас ни один не подключён"))

        hdr("=== 3. " + tr("3D / Games Offload (gpu-run)", "3D / Игры на dGPU (gpu-run)") + " ===")
        gpu_run = hw.find_gpu_run()
        if not gpu_run or not hw.run_user or not hw.display:
            self.rec("SKIP", "gpu-run offload", tr("gpu-run or desktop DISPLAY unavailable", "не найден gpu-run или DISPLAY"))
        else:
            t0 = time.monotonic()
            r_glx = hw.run_as_user([gpu_run, "glxinfo", "-B"], timeout=15)
            ms = int((time.monotonic() - t0) * 1000)
            glx_txt = r_glx.stdout + "\n" + r_glx.stderr
            dev = next((ln.strip() for ln in glx_txt.splitlines() if re.search(r"Device:|OpenGL renderer string:", ln)), "")
            mem = next((ln.strip() for ln in glx_txt.splitlines() if re.search(r"Video memory:|Dedicated video memory:", ln)), "")
            ok_gl = bool(re.search(r"AMD|Radeon|VERDE|Oland|PITCAIRN|Venus|R9 M370X|NVIDIA|GeForce", glx_txt, re.I))
            self.rec("PASS" if ok_gl else "FAIL", "OpenGL offload (gpu-run)", f"{dev} | {mem} ({ms} ms)" if ok_gl else (dev or "error"))
            if shutil.which("glxgears"):
                r_g = hw.run_as_user(["timeout", "2", gpu_run, "glxgears", "-info"], extra_env={"vblank_mode": "0"}, timeout=6)
                ren = next((" ".join(ln.split()) for ln in (r_g.stdout + "\n" + r_g.stderr).splitlines() if "GL_RENDERER" in ln), "")
                ok_g = bool(re.search(r"AMD|Radeon|VERDE|Venus|R9 M370X|NVIDIA|GeForce", ren, re.I))
                self.rec("PASS" if ok_g else ("FAIL" if ren else "WARN"), "3D smoke (glxgears)", ren or "no GL_RENDERER output")
            else:
                self.rec("SKIP", "3D smoke (glxgears)", "glxgears not installed")
            if shutil.which("vulkaninfo"):
                r_vk = hw.run_as_user([gpu_run, "vulkaninfo", "--summary"], timeout=10)
                vk_ln = next((ln.strip() for ln in r_vk.stdout.splitlines() if re.search(r"deviceName.*(AMD|Radeon|VERDE|M370|NVIDIA|GeForce)", ln, re.I)), "")
                self.rec("PASS" if vk_ln else "WARN", "Vulkan offload", vk_ln or "discrete Vulkan device not listed")
            else:
                self.rec("SKIP", "Vulkan offload", "vulkaninfo not installed")

    def run_hw(self, skip_hotplug: bool, skip_acdc: bool, skip_s3: bool, with_closed_lid: bool) -> None:
        hw = self.hw
        gpu_mode = read_text("/var/lib/mbp-gpu/mode", "unknown")
        orig_lvl = read_text(hw.dgpu_sys / "power_dpm_force_performance_level") if (hw.dgpu_sys and hw.dgpu_active()) else ""
        try:
            hdr("=== 4. " + tr("D3cold (0W) Idle & Cold Hotplug Wake", "Сон D3cold (0 Вт) и горячее подключение") + " ===")
            if skip_hotplug:
                self.rec("SKIP", "D3cold & hotplug", "skipped by flag")
            elif gpu_mode == "discrete":
                self.rec("SKIP", "D3cold & hotplug", "mode=discrete (keeps dGPU powered on)")
            else:
                input(">>> " + tr("Unplug ALL external monitor cables, wait 2s, and press Enter... ", "Выдерни ВСЕ кабели внешних мониторов, подожди 2 с и нажми Enter... "))
                print("  " + tr("Waiting up to 12s for D3cold...", "Жду ухода dGPU в D3cold (до 12 с)..."), flush=True)
                d3_ok = any((hw.dgpu_rs() == "suspended" and hw.dgpu_ps() == "D3cold" and hw.audio_rs() in ("suspended", "na")) or (time.sleep(0.5) and False) for _ in range(24))
                if d3_ok:
                    self.rec("PASS", "D3cold idle (0W)", f"dGPU=suspended/D3cold, audio={hw.audio_rs()}")
                else:
                    busy = ",".join(hw.find_busy_render_pids()) or "none"
                    self.rec("FAIL", "D3cold idle (0W)", f"dGPU={hw.dgpu_rs()}/{hw.dgpu_ps()}, ctrl={read_text(hw.dgpu_sys / 'power' / 'control', '?')}, usage={read_text(hw.dgpu_sys / 'power' / 'runtime_usage', '?')}, audio={hw.audio_rs()}, busy=[{busy}]")
                t_plug = int(time.time())
                input(">>> " + tr("Plug external monitor cable(s) back in, wait for picture, and press Enter... ", "Воткни кабель(и) монитора обратно, дождись картинки и нажми Enter... "))
                jk = subprocess.run(["journalctl", "-k", "-b", "0", "--since", f"@{t_plug - 1}", "--no-pager"], capture_output=True, text=True, check=False).stdout
                jb = subprocess.run(["journalctl", "-b", "0", "--since", f"@{t_plug - 1}", "--no-pager"], capture_output=True, text=True, check=False).stdout
                pci_m = re.findall(r"dGPU PCI ready in \d+ ms", jk)
                hp_err = len(re.findall(r"Failed to reopen.*card|InvalidArgs|Missing ENDBR|SIGSEGV", jb))
                now_ext = sum(1 for c in hw.get_ext_connectors() if c["status"] == "connected")
                self.rec("PASS" if (now_ext > 0 and hp_err == 0) else ("WARN" if now_ext == 0 else "FAIL"),
                         "Cold hotplug wake", f"ext={now_ext}, {pci_m[-1] if pci_m else 'ready'}, errors={hp_err}")

            hdr("=== 5. " + tr("MagSafe AC<->DC DPM & Flicker Guard (si_dpm)", "Проверка MagSafe AC<->DC и мерцания (si_dpm)") + " ===")
            if skip_acdc:
                self.rec("SKIP", "AC<->DC si_dpm", "skipped by flag")
            elif not hw.dgpu_active() or not hw.dgpu_sys:
                self.rec("SKIP", "AC<->DC si_dpm", tr("dGPU is suspended (connect external monitor first)", "dGPU спит (подключи внешний монитор)"))
            else:
                if get_ac_online() != "1":
                    input(">>> " + tr("Connect MagSafe (AC=1) and press Enter... ", "Подключи MagSafe (AC=1) и нажми Enter... "))
                    time.sleep(1.5)
                if not orig_lvl:
                    orig_lvl = read_text(hw.dgpu_sys / "power_dpm_force_performance_level", "auto")
                write_sysfs(hw.dgpu_sys / "power_dpm_force_performance_level", "high"); time.sleep(0.5)
                ac_high = hw.read_pm_line(); write_sysfs(hw.dgpu_sys / "power_dpm_force_performance_level", orig_lvl)
                ac_sc, ac_mc = parse_pm_field(ac_high, "sclk"), parse_pm_field(ac_high, "mclk")
                self.rec("PASS" if (ac_sc and ac_mc and ac_sc >= 70000 and ac_mc >= 100000) else "FAIL", "AC=1 perf/high", f"sclk={ac_sc}, mclk={ac_mc}")
                input(">>> " + tr("Unplug MagSafe (watch monitors for flicker), wait 2s, and press Enter... ", "Выдерни MagSafe (смотри на экраны), подожди 2 с и нажми Enter... "))
                dc_st, dc_idle = read_text(hw.dgpu_sys / "power_dpm_state", "?"), hw.read_pm_line()
                write_sysfs(hw.dgpu_sys / "power_dpm_force_performance_level", "high"); time.sleep(0.5)
                dc_high = hw.read_pm_line(); write_sysfs(hw.dgpu_sys / "power_dpm_force_performance_level", orig_lvl)
                dc_sc, dc_mc, dc_v = parse_pm_field(dc_high, "sclk"), parse_pm_field(dc_high, "mclk"), parse_pm_field(dc_high, "vddci")
                print(f"  AC=0 idle: {dc_idle or '?'}\n  AC=0 high: {dc_high or '?'}", flush=True)
                self.rec("PASS" if (dc_st == "balanced" and dc_mc and dc_mc >= 100000 and (dc_v or 0) >= 900) else "FAIL",
                         "AC=0 DPM guard", f"state={dc_st}, sclk={dc_sc}, mclk={dc_mc}, vddci={dc_v}")
                input(">>> " + tr("Plug MagSafe back in (watch monitors), wait 2s, and press Enter... ", "Воткни MagSafe обратно (смотри на экраны), подожди 2 с и нажми Enter... "))
                ans = input(">>> " + tr("Did ANY monitor flicker during unplug or replug? [y/N]: ", "Моргал ли ХОТЬ ОДИН монитор при выдёргивании или подключении? [y/N]: ")).strip().lower()
                self.rec("FAIL" if ans.startswith(("y", "д")) else "PASS", "Visual MagSafe flicker", "flicker observed" if ans.startswith(("y", "д")) else "zero flicker")

            hdr("=== 6. " + tr("S3 Deep Sleep & Post-S3 AC/DC Resync", "Сон S3 deep и пересинхронизация частот") + " ===")
            if skip_s3:
                self.rec("SKIP", "S3 open-lid", "skipped by flag")
            elif not shutil.which("rtcwake"):
                self.rec("SKIP", "S3 open-lid", "rtcwake not installed")
            else:
                input(">>> " + tr("Press Enter for a 20s open-lid S3 sleep test (RTC wake in 20s)... ", "Нажми Enter для теста S3 на 20 с с открытой крышкой (будильник RTC)... "))
                t_s3 = int(time.time())
                subprocess.run(["rtcwake", "-m", "no", "-s", "20"], check=False, stdout=subprocess.DEVNULL)
                subprocess.run(["systemctl", "suspend"], check=False); time.sleep(4.0)
                input(">>> " + tr("Press Enter once the laptop has woken up... ", "Когда ноутбук проснётся — нажми Enter... "))
                ju = subprocess.run(["journalctl", "-k", "-b", "0", "--since", f"@{t_s3 - 1}", "-o", "short-unix", "--no-pager"], capture_output=True, text=True, check=False).stdout
                jb = subprocess.run(["journalctl", "-b", "0", "--since", f"@{t_s3 - 1}", "--no-pager"], capture_output=True, text=True, check=False).stdout
                m_in, m_out = re.search(r"^(\d+)\.\d+.*PM: suspend entry", ju, re.M), re.search(r"^(\d+)\.\d+.*Waking up from system sleep state S3", ju, re.M)
                dur = (int(m_out.group(1)) - int(m_in.group(1))) if (m_in and m_out) else 0
                lid_now = next((ln for ln in read_text("/proc/acpi/wakeup").splitlines() if ln.startswith("LID0")), "?")
                self.rec("PASS" if (dur >= 18 and "*enabled" in lid_now) else "FAIL", "S3 open-lid (20s)",
                         f"slept={dur}s, lid_pre={'yes' if 'temporarily disabled LID0' in jb else 'no'}, lid_post={'yes' if 'restored LID0' in jb else 'no'}, LID0={'*enabled' if '*enabled' in lid_now else lid_now}")
                m_res = re.search(r"gmux-runpm: resynced amdgpu AC/DC DPM state[^\n]*", ju)
                self.rec("PASS" if m_res else "WARN", "Post-S3 AC/DC resync", m_res.group(0) if m_res else "resync log line not seen")
                if hw.dgpu_sys and hw.dgpu_active() and get_ac_online() == "1":
                    write_sysfs(hw.dgpu_sys / "power_dpm_force_performance_level", "high"); time.sleep(0.5)
                    post_hi = hw.read_pm_line(); write_sysfs(hw.dgpu_sys / "power_dpm_force_performance_level", orig_lvl or "auto")
                    ps_sc, ps_mc = parse_pm_field(post_hi, "sclk"), parse_pm_field(post_hi, "mclk")
                    self.rec("PASS" if (ps_sc and ps_mc and ps_sc >= 70000 and ps_mc >= 100000) else "FAIL", "Post-S3 AC=1 clock", f"sclk={ps_sc}, mclk={ps_mc}")

            if with_closed_lid:
                input(">>> " + tr("Closed-lid check: press Enter, close lid ~20s, reopen, then press Enter... ", "Закрытая крышка: нажми Enter, закрой на ~20 с, открой и нажми Enter... "))
                t_cl = int(time.time())
                input(">>> " + tr("Press Enter after reopening the lid... ", "Нажми Enter после открытия крышки... "))
                jk = subprocess.run(["journalctl", "-k", "-b", "0", "--since", f"@{t_cl - 1}", "--no-pager"], capture_output=True, text=True, check=False).stdout
                self.rec("PASS" if "Waking up from system sleep state S3" in jk else "WARN", "S3 closed-lid wake", "woke cleanly from S3" if "Waking up from system sleep state S3" in jk else "no S3 wake recorded")
        finally:
            if orig_lvl and hw.dgpu_sys and hw.dgpu_active():
                write_sysfs(hw.dgpu_sys / "power_dpm_force_performance_level", orig_lvl)

    def run_log_audit(self) -> None:
        hdr("=== " + tr("Kernel & Compositor Log Health Audit (this boot)", "Проверка логов ядра и композитора (эта загрузка)") + " ===")
        jk = subprocess.run(["journalctl", "-k", "-b", "0", "--no-pager"], capture_output=True, text=True, check=False)
        jb = subprocess.run(["journalctl", "-b", "0", "--no-pager"], capture_output=True, text=True, check=False)
        if jk.returncode != 0:
            self.rec("SKIP", "Kernel/DRM errors", "journalctl -k unavailable")
            return
        klog, blog = jk.stdout, jb.stdout
        crit = len(re.findall(r"Missing ENDBR|BUG:|Oops:|Call Trace:|RIP: 0010:", klog))
        drm_err = len(re.findall(r"Failed to reopen.*card|Failed to open gpu.*Invalid argument|SIGSEGV.*libmutter", blog))
        self.noise["adding_stream_err28"] = len(re.findall(r"Adding stream.*failed with err 28", klog))
        self.noise["gmux_s3_timeout"] = klog.count("Timeout waiting for gmux switch to complete")
        self.noise["edp2_no_edid"] = klog.count("No EDID found on connector: eDP-2")
        self.rec("PASS" if (crit == 0 and drm_err == 0) else "FAIL", "Kernel/DRM errors", f"critical={crit}, drm_open_err={drm_err}")
        print(f"  {C_DIM}Benign dc=1 info noise: adding_stream_err28={self.noise['adding_stream_err28']}, gmux_s3_timeout={self.noise['gmux_s3_timeout']}, edp2_no_edid={self.noise['edp2_no_edid']}{C_RST}", flush=True)

    def run_visual(self, duration: float, sweep_duration: float, gpu_mode: str, skip_combos: bool, skip_windowed: bool) -> None:
        hw = self.hw
        hdr("=== " + tr("Multi-Monitor OpenGL Visual Suite", "Мультимониторный OpenGL тест") + f" (sweep={sweep_duration:.1f}s, scenes={duration:.1f}s) ===")
        if get_ac_online() != "1":
            print(f"  {C_YLW}[!] " + tr("Running on BATTERY (AC=0): dGPU SCLK may be capped (~305 MHz)!", "Тест на БАТАРЕЕ (AC=0): частота dGPU SCLK может быть ограничена (~305 МГц)!") + C_RST, flush=True)
        if not hw.run_user or (not hw.display and not hw.wayland_display):
            self.rec("SKIP", "OpenGL visual suite", "no graphical desktop session detected")
            return

        for tgt in (["default", "dgpu"] if gpu_mode == "both" else [gpu_mode]):
            with tempfile.TemporaryDirectory(prefix="mbp-vis-") as td:
                os.chmod(td, 0o777)
                spec_p, out_p = Path(td) / "spec.json", Path(td) / "out.json"
                spec_p.write_text(json.dumps({
                    "duration": duration, "sweep_duration": sweep_duration, "lang": LANG,
                    "skip_combos": skip_combos, "skip_windowed": skip_windowed,
                }), encoding="utf-8")
                cmd = [sys.executable, str(Path(__file__).resolve()), "--_visual-worker", str(spec_p), str(out_p)]
                if tgt == "dgpu":
                    gpu_run = hw.find_gpu_run()
                    if not gpu_run:
                        self.rec("SKIP", "OpenGL visual (dGPU)", "gpu-run not found")
                        continue
                    cmd = [gpu_run, *cmd]
                tag_lbl = "dGPU (gpu-run)" if tgt == "dgpu" else "Default (Hybrid/iGPU)"
                print(f"\n  {C_BLD}[{tag_lbl}]{C_RST} " + tr("Launching OpenGL 3.3 / GLES 3.0 windows (Esc to stop early)...", "Запуск окон OpenGL 3.3 / GLES 3.0 (Esc — остановить)..."), flush=True)
                extra_env = {"GSK_RENDERER": "gl", "GDK_DISABLE": "vulkan"} if not os.environ.get("GSK_RENDERER") else None
                hw.run_as_user(cmd, extra_env=extra_env, capture=False)
                if out_p.exists():
                    vdata = json.loads(out_p.read_text(encoding="utf-8"))
                    vdata["gpu_target"] = tgt
                    self.visual_runs.append(vdata)
                    if not self.monitors_info:
                        self.monitors_info = vdata.get("monitors", [])
                    if vdata.get("error"):
                        self.rec("FAIL", f"OpenGL visual ({tag_lbl})", vdata["error"])
                    else:
                        res = vdata.get("results", [])
                        avg_pct = round(statistics.mean([r["pct_hz"] for r in res if r["frames"] > 0] or [0.0]), 1)
                        ab = " (aborted early)" if vdata.get("aborted") else ""
                        self.rec("PASS", f"OpenGL visual ({tag_lbl})", f"{len(res)} cases · avg {avg_pct}% target Hz ({grade_pct(avg_pct)}) · {vdata.get('gl_renderer', 'unknown')}{ab}")
                else:
                    self.rec("FAIL", f"OpenGL visual ({tag_lbl})", "worker produced no output")

    def run_overview(self, fast: bool, manual_swipe: bool, manual_secs: float) -> None:
        hdr("=== " + tr("Overview / All-Windows Animation (tracefs vblank FPS)", "Тест анимации всех окон / Overview (реальный vblank FPS)") + " ===")
        if not self.hw.is_root:
            self.rec("SKIP", "Overview vblank FPS", tr("run with sudo for kernel tracefs vblank metrics", "запусти с sudo для реальных замеров vblank через tracefs"))
            return
        mons, trials = run_overview_suite(self.hw, cycles=(5 if fast else 8), fast=fast, manual_swipe=manual_swipe, manual_secs=manual_secs)
        if mons:
            self.monitors_info = mons
        self.overview_trials = trials
        self.rec("PASS" if trials else "WARN", "Overview vblank FPS",
                 f"{len(trials)} trials across {len(mons) or '?'} monitor(s) ({self.hw.de.upper()})" if trials else "tracefs unavailable or no active vblank events")

    def save_reports(self, mode: str, gpu_mode: str, out_dir: Path) -> tuple[Path, Path]:
        out_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        ac = get_ac_online()
        md_p, js_p = out_dir / f"mbp-gpu-report-{ts}-AC{ac}.md", out_dir / f"mbp-gpu-report-{ts}-AC{ac}.json"
        kver, hw_model = os.uname().release, read_text("/sys/class/dmi/id/product_name", "unknown")
        flags = " ".join(re.findall(r"(?:apple_gmux\.force_igd=\d+|intel_iommu=[a-z]+|amdgpu\.dc=\d+|amdgpu\.si_support=\d+|radeon\.si_support=\d+)", read_text("/proc/cmdline"))) or "default"
        m_dkms = re.search(r"apple-gmux-mbp115/([^,\s]+)", subprocess.run(["dkms", "status", "apple-gmux-mbp115"], capture_output=True, text=True, check=False).stdout)
        dkms_ver = m_dkms.group(1) if m_dkms else "unknown"
        mode_saved = read_text("/var/lib/mbp-gpu/mode", "unknown")

        js_p.write_text(json.dumps({
            "suite_version": SUITE_VERSION, "mode": mode, "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
            "hardware": hw_model, "kernel": kver, "apple_gmux_dkms": dkms_ver, "cmdline": flags,
            "de": self.hw.de, "gpu_mode": mode_saved, "visual_gpu": gpu_mode, "ac_online": ac,
            "summary": self.counts, "monitors": self.monitors_info, "checks": self.checks,
            "visual_runs": self.visual_runs, "overview": self.overview_trials, "benign_noise": self.noise,
        }, indent=2, ensure_ascii=False), encoding="utf-8")

        lines = [
            f"### MacBookPro GPU & Display Report (`mbp-gpu-test.py v{SUITE_VERSION}`, `{mode}`, `AC={ac}`)",
            f"- **Hardware:** `{hw_model}` | **Kernel:** `{kver}` | **DKMS:** `apple-gmux-mbp115 {dkms_ver}` | **DE:** `{self.hw.de}`",
            f"- **cmdline:** `{flags}` | **GPU mode:** `{mode_saved}`",
            f"- **Summary:** `PASS={self.counts['PASS']}` · `WARN={self.counts['WARN']}` · `FAIL={self.counts['FAIL']}` · `SKIP={self.counts['SKIP']}`",
        ]
        if self.monitors_info:
            lines.append("- **Active monitors:**")
            for m in self.monitors_info:
                lines.append(f"  - `{m['connector']}` ({m['model']}): `{m['width']}×{m['height']} @ {m['hz']} Hz` (scale `{m['scale']}×`)")
        if self.checks:
            lines.extend(["", "#### System & Hardware Checks", "", "| Status | Check | Detail |", "|---|---|---|"])
            for c in self.checks:
                detail = c["detail"].replace("|", "\\|")
                lines.append(f"| `{c['status']}` | {c['name']} | `{detail}` |")
        for vrun in self.visual_runs:
            res = vrun.get("results", [])
            if not res: continue
            tgt_lbl = "dGPU (`gpu-run`)" if vrun.get("gpu_target") == "dgpu" else "Default (Hybrid/iGPU)"
            lines.extend(["", f"#### Multi-Monitor OpenGL Pacing — {tgt_lbl} (`{vrun.get('gl_renderer', 'unknown')}`)", "",
                          "| Pass | Display | Scene | FPS | % Target Hz | Grade | Avg | p95 | 1% Low | Drops |",
                          "|---|---|---|---:|---:|---|---:|---:|---:|---:|"])
            for r in res:
                lines.append(f"| `{r['pass_label']}` | `{r['connector']}` (`{r['target_hz']} Hz`) | {r['scene_name']} | **{r['fps']}** | `{r['pct_hz']}%` | `{r['grade']}` | `{r['avg_ms']} ms` | `{r['p95_ms']} ms` | `{r['low1_fps']}` | `{r['drops']}/{r['frames']}` |")
        if self.overview_trials:
            cols: list[str] = []
            for row in self.overview_trials:
                for k in row["streams"]:
                    if k not in cols: cols.append(k)
            lines.extend(["", "#### Overview / All-Windows Animation (`tracefs` `drm_vblank_event_delivered`)", "",
                          "| Trial | DE CPU | `i915` max | `dGPU` sc/mc | " + " | ".join(f"`{c}`" for c in cols) + " |",
                          "|---|---:|---:|---:|" + "---:|" * len(cols)])
            for row in self.overview_trials:
                cells = [f"**{row['streams'][c]['fps']} FPS** (p50 `{row['streams'][c]['p50_ms']}` / p95 `{row['streams'][c]['p95_ms']}` ms, d=`{row['streams'][c]['drops']}/{row['streams'][c]['frames']}`)" if c in row["streams"] else "—" for c in cols]
                lines.append(f"| {row['label']} | `{row['cpu_pct']}%` | `{row['i915_mhz']} MHz` | `{row['dgpu_sclk']}/{row['dgpu_mclk']}` | " + " | ".join(cells) + " |")
        if any(self.noise.values()):
            lines.extend(["", f"_Benign `dc=1` info noise: `adding_stream_err28={self.noise['adding_stream_err28']}`, `gmux_s3_timeout={self.noise['gmux_s3_timeout']}`, `edp2_no_edid={self.noise['edp2_no_edid']}`._"])
        md_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if self.hw.is_root and self.hw.run_uid is not None:
            try:
                gid = pwd.getpwuid(self.hw.run_uid).pw_gid
                os.chown(out_dir, self.hw.run_uid, gid); os.chown(md_p, self.hw.run_uid, gid); os.chown(js_p, self.hw.run_uid, gid)
            except OSError:
                pass
        return md_p, js_p


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Unified hardware verification, OpenGL multi-monitor benchmark & Overview (3-finger swipe) suite for MacBookPro11,5 Linux.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    mode_g = parser.add_mutually_exclusive_group()
    mode_g.add_argument("--quick", action="store_true", help="Non-interactive system, DKMS, monitors, 3D offload & log audit (default)")
    mode_g.add_argument("--visual", action="store_true", help="Multi-monitor OpenGL visual scenes + Overview benchmark (if sudo)")
    mode_g.add_argument("--overview", action="store_true", help="Real Overview / 3-finger swipe animation FPS benchmark via tracefs")
    mode_g.add_argument("--hw", action="store_true", help="Interactive hardware tests (D3cold/hotplug, MagSafe AC/DC, S3) + quick checks")
    mode_g.add_argument("--all", action="store_true", help="Full global suite (--quick + --hw + --visual + --overview)")

    parser.add_argument("--duration", type=float, default=None, help="Seconds per OpenGL scene (default: 5.0; 4-Dir Sweep defaults to 8.0s)")
    parser.add_argument("--fast", action="store_true", help="Shorter pass (4s sweep, 2.5s scenes, 5 Overview cycles)")
    parser.add_argument("--gpu", choices=("default", "dgpu", "both"), default="default", help="GPU for OpenGL visual benchmark")
    parser.add_argument("--no-overview", action="store_true", help="Skip Overview / Exposé benchmark during --visual / --all")
    parser.add_argument("--manual-swipe", action="store_true", help="Record your real 3-finger touchpad swipe instead of auto-toggling Overview")
    parser.add_argument("--manual-secs", type=float, default=12.0, help="Recording window for --manual-swipe (default: 12s)")
    parser.add_argument("--skip-combos", action="store_true", help="Skip multi-monitor pair/trio OpenGL passes")
    parser.add_argument("--skip-windowed", action="store_true", help="Skip framed & floating 900x600 OpenGL passes")
    parser.add_argument("--skip-hotplug", action="store_true", help="Skip interactive D3cold/hotplug test")
    parser.add_argument("--skip-acdc", action="store_true", help="Skip interactive MagSafe AC/DC test")
    parser.add_argument("--skip-s3", action="store_true", help="Skip interactive S3 deep sleep test")
    parser.add_argument("--with-closed-lid", action="store_true", help="Include optional closed-lid S3 wake check")
    parser.add_argument("--lang", choices=("en", "ru"), default=None, help="Output language (default: auto from LANG/LC_ALL)")
    parser.add_argument("--out", type=str, default="", help="Output directory for .md and .json reports")
    parser.add_argument("--no-report", action="store_true", help="Do not save report files")
    parser.add_argument("--_visual-worker", nargs=2, metavar=("SPEC", "OUT"), help=argparse.SUPPRESS)

    args = parser.parse_args()
    if args._visual_worker:
        return run_visual_worker(args._visual_worker[0], args._visual_worker[1])

    global LANG
    LANG = detect_lang(args.lang)

    mode = "all" if args.all else ("hw" if args.hw else ("overview" if args.overview else ("visual" if args.visual else "quick")))
    do_quick = mode in ("quick", "hw", "all")
    do_hw = mode in ("hw", "all")
    do_visual = mode in ("visual", "all")
    do_overview = (mode in ("overview", "all") or (mode == "visual" and not args.no_overview)) and not args.no_overview

    if args.duration is not None:
        duration, sweep_duration = args.duration, max(args.duration, 4.0)
    elif args.fast:
        duration, sweep_duration = 2.5, 4.0
    else:
        duration, sweep_duration = 5.0, 8.0

    hw = HardwareCtx()
    if not hw.dgpu_bdf:
        print(tr("ERROR: discrete GPU not found on PCI bus.", "ОШИБКА: дискретная видеокарта не найдена на шине PCI."), file=sys.stderr)
        return 1
    if (do_hw or mode == "overview") and not hw.is_root:
        print(tr("ERROR: --hw / --overview / --all requires sudo (tracefs, rtcwake, DPM).", "ОШИБКА: для --hw / --overview / --all нужен sudo (tracefs, rtcwake, DPM)."), file=sys.stderr)
        return 1

    kver = os.uname().release
    hw_model = read_text("/sys/class/dmi/id/product_name", "unknown")
    m_dkms = re.search(r"apple-gmux-mbp115/([^,\s]+)", subprocess.run(["dkms", "status", "apple-gmux-mbp115"], capture_output=True, text=True, check=False).stdout)
    dkms_ver = m_dkms.group(1) if m_dkms else "unknown"
    flags = " ".join(re.findall(r"(?:apple_gmux\.force_igd=\d+|intel_iommu=[a-z]+|amdgpu\.dc=\d+|amdgpu\.si_support=\d+|radeon\.si_support=\d+)", read_text("/proc/cmdline"))) or "default"

    print(f"{C_BLD}{'=' * 74}{C_RST}")
    print(f"  {C_BLD}MacBookPro GPU & Multi-Monitor Unified Test Suite v{SUITE_VERSION}{C_RST} ({mode}, {'root' if hw.is_root else 'user'})")
    print(f"  {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | {hw_model} | Kernel: {kver} | DKMS: {dkms_ver} | DE: {hw.de}")
    print(f"  cmdline: {flags}")
    print(f"  iGPU={hw.igpu_card or '?'} | dGPU={hw.dgpu_bdf}({hw.dgpu_card or '?'}/{hw.dgpu_render or '?'})={hw.dgpu_rs()}/{hw.dgpu_ps()} | mode={read_text('/var/lib/mbp-gpu/mode', '?')} | AC={get_ac_online()} | LID={get_lid_state()}")
    print(f"{C_BLD}{'=' * 74}{C_RST}", flush=True)

    runner = Runner(hw)
    if do_quick: runner.run_quick()
    if do_hw: runner.run_hw(args.skip_hotplug, args.skip_acdc, args.skip_s3, args.with_closed_lid)
    if do_quick: runner.run_log_audit()
    if do_visual: runner.run_visual(duration, sweep_duration, args.gpu, args.skip_combos, args.skip_windowed)
    if do_overview: runner.run_overview(args.fast, args.manual_swipe, args.manual_secs)

    c = runner.counts
    print(f"\n{C_BLD}{'=' * 74}{C_RST}")
    print(f"  {C_BLD}{tr('SUMMARY', 'ИТОГ')}:{C_RST} PASS={C_GRN}{c['PASS']}{C_RST} | WARN={C_YLW}{c['WARN']}{C_RST} | FAIL={C_RED}{c['FAIL']}{C_RST} | SKIP={C_DIM}{c['SKIP']}{C_RST}")
    print(f"{C_BLD}{'=' * 74}{C_RST}", flush=True)

    if not args.no_report:
        out_dir = Path(args.out) if args.out else ((hw.run_home / ".local" / "state" / "mbp-gpu-tests") if hw.run_home else Path("./mbp-gpu-tests"))
        md_p, js_p = runner.save_reports(mode, args.gpu, out_dir)
        print(f"  {C_DIM}Report (MD)  :{C_RST} {md_p}")
        print(f"  {C_DIM}Report (JSON):{C_RST} {js_p}")
    return 0 if c["FAIL"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
