# MacBookPro11,5 (2015 中 15" MacBook Pro) Linux 双显卡免重启热切换、Thunderbolt 自动唤醒与 S3/温控修复

[English](README.md) · [Русский](README.ru.md) · **中文** · [Español](README.es.md)

**在 Linux（Arch Linux、CachyOS、Omarchy、Fedora、Ubuntu）下为 MacBook Pro（2015 年中 15 英寸 Retina，`A1398`，`MacBookPro11,5`：Intel Iris Pro 5200 + AMD Radeon R9 M370X 2GB / Venus XT）实现类似 macOS 的免重启混合双显卡切换（`D3cold 0W ↔ 活跃 D0`）、Thunderbolt 2 / MiniDP / HDMI 外接显示器插拔自动唤醒、完整 S3 深度休眠以及 Apple SMC `BD_PROCHOT` 降频温控修复。**

### `v2.1.0` 核心升级
- **Thunderbolt 2 / MiniDP 唤醒进入 1 秒内（`0.92 s` 从 `0W` `D3cold` 唤醒）且 `amdgpu` 启动提速 6.2×（`0.19 s`）：**
  - **修复未使用的 `card2-eDP-2` 540 ms 忙等待（`disable_muxed_edp=1`）：** 当内置 Retina 屏由 Intel 驱动时，对独显空闲 `eDP-2` 设置 `polled=0` 与 `DRM_FORCE_OFF`（切回 AMD 时自动恢复），彻底消除每次唤醒与合成器探测中 `300 ms` `mdelay(1)` + `~240 ms` AUX 超时。
  - **安全跳过老旧 `UVD`/`VCE` 编解码块（`skip_dgpu_codecs=1`，零内核污染、无需改 GRUB）：** 仅在加载 `amdgpu` 期间生效的 `kprobe`（加载完成立即卸载，DMI + 精确独显任务 + `copy_from_kernel_nofault()` 双重校验版本号与 `"uvd_v3_1"`/`"vce_v1_0"`），视频硬解交由 Intel `i965`，每次唤醒再省 `~660 ms` 并彻底消除 `VCE busy` 警告（可通过 `apple_gmux.skip_dgpu_codecs=0` 随时恢复）。
  - **零互斥锁冲突 + `2000 ms` 自动休眠：** 移除无效 `150 ms` 等待，避免 `gmux_dpms_sanitize` 与 `gmux_hotplug_work_fn` 争抢 `mode_config.mutex`，PCIe 就绪缩短至 `46–51 ms`，休眠延迟调优至 `2000 ms`。
- **仅 Intel 模式外接显示器原生系统通知（`mbp-gpu-sync` + `probe_displays`）：** 处于 **仅 Intel（`0W`）** 模式插入外接屏时弹出适配桌面风格的原生通知（自动匹配 **中/英/俄/西** 四语），支持一键 **`切换为自动并启用`**（单次原子 `pkexec` → **`0.98 s`** 点亮显示器）或 **`忽略`**（插拔状态机避免拔线重复弹窗，拔出即自动关闭）。
- **修复快速换插 `DP-3 ↔ DP-4` 导致僵尸端口卡在 `dpms=On`：** `gmux_dpms_sanitize_work_fn` 改为检查活跃 CRTC，保证随时干净返回 `D3cold`（`0W`）。

<details>
<summary>此前 <code>v2.0.0</code> 基础特性</summary>

- 原生内核 `AMDGPU_RUNPM_PX`（`D3cold 0W`）无需重编译 `amdgpu.ko`、硬件 HPD 自动唤醒、`gpu-run` 零 `pkexec` 卸载、GDM 启动宽限、自适应 `amdgpu_display_crtc_set_config()` 泄漏修复，以及 GPU + VRM + CPU 智能风扇 `mbp-fan-ctl`（修复 Apple SMC `BD_PROCHOT`）。

</details>

> **范围说明：** 内置 Retina eDP 屏幕保持由 **Intel Iris Pro 5200** 驱动（`force_igd=1` + `mbp115-ddi4`），**AMD R9 M370X** 在空闲时处于 `D3cold`（`0W`），插拔外接显示器或运行 `gpu-run` / `DRI_PRIME` 时无需重启即时唤醒。
>
> **免责声明（`GPL-2.0-only`，按现状提供 AS-IS）：** 仅在一台 `MacBookPro11,5`（**Core i7-4870HQ**，`Linux 7.4.0-3-cachyos`，GNOME Shell `51.2` Wayland；高配 BTO **Core i7-4980HQ** 版本采用完全相同的主板、Iris Pro 5200、R9 M370X 与 `gmux` v4.0.20）上实测通过。请务必在引导菜单保留原版备用内核，详见 [`DISCLAIMER.md`](DISCLAIMER.md)。

---

## 实测结果（`MacBookPro11,5`，`v2.1.0`）

### 提速对比（`v2.0.0 → v2.1.0`，`journalctl -o short-precise` 实测）

| 场景 | `v2.0.0` | `v2.1.0` | 提升 |
| --- | --- | --- | --- |
| 启动时 `amdgpu` 初始化 | `1.18 s` | **`0.19 s`** | **提速 6.2×** |
| 从 `0W` 插入 Thunderbolt 2 / MiniDP（`Auto` → Mutter GBM） | 约 `3.0 s` | **`0.92 s`**（内核 HPD `0.77 s`） | **提速 3×** |
| 仅 Intel 通知点击 **`切换为自动并启用`** → Mutter GBM | `3.21 s`（两次 `pkexec`） | **`0.98 s`**（一键，单次 `pkexec`） | **提速 3.3×** |
| 内核拔线检测（`gmux-hotplug`） | `589 ms` | **`31–75 ms`** | **提速 8–19×** |
| 关闭 CRTC / `gpu-run` 后返回 `D3cold`（`0W`） | 约 `3.6–5.0 s` | **`2.0–2.6 s`** | **提速 ~1.5–2×** |
| `gpu-run glxinfo -B` 冷唤醒（从 `0W`，零 `pkexec`） | `1.19–1.34 s` | **`0.87 s`**（PCI 就绪 `46–51 ms`） | **提速 ~1.4–1.5×** |
| 快速换插 `DP-3 ↔ DP-4` 后回到 `0W` | 可能卡在 `D0`（`dpms=On`） | **`2.63 s` 回到 `D3cold`（`0W`）** | **已修复** |
| 唤醒时 `VCE busy` 警告 | 存在 | **0**（恢复：`skip_dgpu_codecs=0`） | **已消除** |
| 整夜 S3 深度休眠（实测 `6.5 h`） | 0 错误 | **耗电 `−0.47%`（`~0.07%/h`），0 误唤醒** | **已验证** |

| 综合对比 | 修复前（原版 `apple-gmux` + `mbpfan`） | 修复后（`v2.1.0`：`apple-gmux-mbp115` + `mbp-fan-ctl`） |
| --- | --- | --- |
| PCIe Gen 3 x8 硬件就绪（`01:00.0` + `01:00.1`） | 竞态（GPE ~6 ms 即返回） | **`46–51 ms`**（`gpu=0x68211002 aud=0xaab01002`） |
| GNOME 51 Wayland 持有 `card2` 时的独显空闲状态 | 停留在 `D0`（~8–12W）或 `OFF` 导致外接屏失效 | **`D3cold`（`0W`，`DynOff`）** — 实测 `5004/5000 ms` 零唤醒 |
| AMD 独显运行时的 CPU 睿频 | 被锁死 **`800 MHz`**（SMC `BD_PROCHOT`，iGPU `200 MHz`） | **`3700 MHz`** 满频（`PROCHOT_NOW=0`），Intel 空闲静音 `2160/2000 RPM` |

---

## 修复的具体错误与症状（搜索索引）

- `Unable to change power state from D3cold to D0, device inaccessible` / `D3hot to D0`
- `[drm:atom_op_jump [amdgpu]] *ERROR* atombios stuck in loop for more than 20secs aborting`
- `amdgpu asic init failed` / `ring gfx test failed (-110)` / `GPU Recovery Failed: -110`
- `MESA: error: amdgpu: Cannot create addrlib.`
- `ring sdma1 timeout` / `ASIC reset failed -22`
- `snd_hda_intel 0000:01:00.1: CORB reset timeout#2, CORBRP = 65535`
- `Cache Line Size: 1020 bytes` / `MaxPayload 16384 bytes`（S3 唤醒后出现在 `01:00.1`）
- `Failed to open gpu '/dev/dri/card2': Invalid argument`（外接 Thunderbolt / MiniDP / HDMI 黑屏）
- AMD 独显无法进入 `D3cold`（`amdgpu_pmops_runtime_checks` `-EBUSY`、`amdgpu_display_crtc_set_config` 泄漏、`SOUND_POWER_SAVE_ON_PRF=0`、`current_link_speed` 唤醒循环）
- AMD 独显开启时整机严重卡顿、CPU 锁 `800 MHz`（`798 MHz`）与核显锁 `200 MHz`（Apple SMC `BD_PROCHOT`）
- 合盖连接 Thunderbolt 显示器休眠时机身发热（`PEG1` 唤醒）
- `MODE_CLOCK_HIGH`（Intel `i915` 内置 `2880x1800@60Hz` 黑屏 — 由 `mbp115-ddi4` 修复）

> [!CAUTION]
> - **切勿在独显处于 `D3cold` / `0xffffffff` 时对 `snd_hda_intel`（`0000:01:00.1`）执行 `unbind`！** 会导致 `azx_remove()` 进入不可中断 `D` 睡眠并卡死关机/重启。
> - **切勿在 `runtime_status != active` 时读取 `0000:01:00.0/current_link_speed`！** 内核会立即将独显从 `D3cold` 唤醒。

---

## 快速开始（`MacBookPro11,5`）

```bash
# 1. 先运行 100% 安全的硬件时序探测（不触碰驱动）
sudo bash tools/probe-gmux-power.sh --report --power-off-after

# 2. 若 Intel 启动黑屏 (MODE_CLOCK_HIGH)，安装 mbp115-ddi4
sudo bash tools/install-ddi4-dkms.sh

# 3. 安装 apple-gmux-mbp115 DKMS v2.1（会自动替换旧版 v2.0/v1.0；请先保留备用内核）
sudo bash tools/install-gmux-dkms.sh

# 4. 安装热切换守护进程、S3 休眠钩子、智能温控风扇与 GNOME 50/51 扩展
sudo bash gpu-switcher/install.sh --with-sleep-hook --with-fan-ctl

# 重启（或注销重登录 GNOME Wayland）后启用扩展：
gnome-extensions enable gpu-switcher@mbp115-live-gpu
```

**配套建议：**
- **TLP 用户：** 在 `/etc/tlp.d/` 设置 `SOUND_POWER_SAVE_ON_PRF=1` 与 `RUNTIME_PM_DENYLIST="01:00.0 01:00.1"`，避免插电时 `01:00.1` 音频阻塞 `01:00.0` 进入 `D3cold`。
- **防止合盖插显示器休眠发热：** 在 `/proc/acpi/wakeup` 中禁用 `PEG1`、`PEG0`、`RP03`、`RP04`、`XHC1`、`ARPT`（仅保留 `LID0` 与 `EC`），并仅在**同时连接外接显示器与电源**时启用合盖模式。
- **高刷外接显示器：** R9 M370X 的 Thunderbolt 2 / MiniDP 为 DisplayPort 1.2（HBR2，`720.00 MHz` / `17.28 Gbps` 上限），原生支持 `2560×1440 @ 165 Hz`（`699.5 MHz`）；`180 Hz`（`720.2 MHz`）超出 DP 1.2 硬件上限。

更多根因分析、三段独立内核补丁（`patches/0001`–`0003`）、其他 MacBook Pro 适配测试与 AI 代理 Skill（[`skills/macbook-gpu-port/SKILL.md`](skills/macbook-gpu-port/SKILL.md)），请参阅英文主文档 [`README.md`](README.md) 与 [`CONTRIBUTING.md`](CONTRIBUTING.md)。
