# MacBookPro11,5 (2015 中 15" MacBook Pro) Linux 双显卡免重启热切换、Thunderbolt 自动唤醒与 S3/温控修复

[English](README.md) · [Русский](README.ru.md) · **中文** · [Español](README.es.md)

**在 Linux（Arch Linux、CachyOS、Omarchy、Fedora、Ubuntu）下为 MacBook Pro（2015 年中 15 英寸 Retina，`A1398`，`MacBookPro11,5`：Intel Iris Pro 5200 + AMD Radeon R9 M370X 2GB / Venus XT）实现类似 macOS 的免重启混合双显卡切换（`D3cold 0W ↔ 活跃 D0`）、Thunderbolt 2 / MiniDP / HDMI 外接显示器插拔自动唤醒、完整 S3 深度休眠以及 Apple SMC `BD_PROCHOT` 降频温控修复。**

### `v2.0.0` 核心升级
- **原生内核 `AMDGPU_RUNPM_PX`（`D3cold 0W`，`DynOff ↔ DynPwr`），无需重编译 `amdgpu.ko`：** GNOME/Mutter 可全程保持 `/dev/dri/card*` 打开，同时 AMD 独显空闲自动进入 `0W` 深度断电（`D3cold`）。
- **Thunderbolt 2 / MiniDP / HDMI 热插拔自动唤醒（`hotplug_wake=1`）：** 独显处于 `0W` 休眠时插入显示器 → `gmux` 硬件 HPD 中断自动唤醒 AMD（`53 ms` PCIe 就绪，约 **`1.5–2 s`** 点亮 `2560×1440 @ 164.96 Hz`）→ 拔出后约 **`4–5 s`** 干净回到 `D3cold`（`0W`），无反复唤醒抖动。
- **零 `pkexec` 的 `gpu-run` 渲染卸载（冷唤醒仅 `1.19 s`）：** 打开独显渲染节点即通过内核 runtime PM 自动唤醒，退出后自动回到 `0W`。
- **启动/GDM 登录宽限机制（`mbp-gpu-helper` v4 + `mbp-gpu-sync`）：** 彻底消除 `10.3 s` `plymouth-quit-wait` 卡顿与 `gnome-shell` 登录时的 `Failed to open gpu '/dev/dri/card2': Invalid argument` 竞态。
- **绕过上游 Linux 6.7–7.4+ `amdgpu.dc=0` 的两个 runtime PM 缺陷：** 自适应 `kretprobe` 修复 `amdgpu_display_crtc_set_config()` 的 `pm_runtime` 引用计数泄漏（未来上游修复后自动变为无操作）+ `gmux_dpms_sanitize_work_fn` 修复未连接端口默认 `DPMS=On` 导致的 `-EBUSY`。
- **可选 GPU + VRM + CPU 智能风扇守护进程（`--with-fan-ctl` → `mbp-fan-ctl`）：** 解决仅监控 CPU 的 `mbpfan` 在 AMD 工作时触发 Apple SMC `BD_PROCHOT`（CPU 锁死 `800 MHz`、核显锁死 `200 MHz`）的问题；仅读取 `coretemp` 与 `applesmc`（**零唤醒** `D3cold` 独显）。

> **范围说明：** 内置 Retina eDP 屏幕保持由 **Intel Iris Pro 5200** 驱动（`force_igd=1` + `mbp115-ddi4`），**AMD R9 M370X** 在空闲时处于 `D3cold`（`0W`），插拔外接显示器或运行 `gpu-run` / `DRI_PRIME` 时无需重启即时唤醒。
>
> **免责声明（`GPL-2.0-only`，按现状提供 AS-IS）：** 仅在一台 `MacBookPro11,5`（**Core i7-4870HQ**，`Linux 7.4.0-3-cachyos`，GNOME Shell `51.2` Wayland；高配 BTO **Core i7-4980HQ** 版本采用完全相同的主板、Iris Pro 5200、R9 M370X 与 `gmux` v4.0.20）上实测通过。请务必在引导菜单保留原版备用内核，详见 [`DISCLAIMER.md`](DISCLAIMER.md)。

---

## 实测结果（`MacBookPro11,5`，`v2.0.0`）

| 指标 | 修复前（原版 `apple-gmux` + `mbpfan`） | 修复后（`v2.0.0`：`apple-gmux-mbp115` + `mbp-fan-ctl`） |
| --- | --- | --- |
| PCIe Gen 3 x8 硬件就绪（`01:00.0` + `01:00.1`） | 竞态（GPE ~6 ms 即返回） | **`53–54 ms`**（`gpu=0x68211002 aud=0xaab01002`） |
| GNOME 51 Wayland 持有 `card2` 时的独显空闲状态 | 停留在 `D0`（~8–12W）或 `OFF` 导致外接屏失效 | **`D3cold`（`0W`，`DynOff`）** — 实测 `5004/5000 ms` 零唤醒 |
| 从 `0W` 插入 Thunderbolt 2 / MiniDP 显示器 | 黑屏 / 无法自动唤醒 | 约 **`1.5–2 s`** 自动唤醒 → `2560×1440 @ 164.96 Hz`（DP 1.2） |
| 拔出显示器 → 返回 `0W` | 卡在 `D0`（引用计数泄漏 / `DPMS=On`） | 约 **`4–5 s`** 干净返回 `D3cold`（`0W`），零抖动 |
| `gpu-run glxinfo -B`（从冷态 `0W`，零 `pkexec`） | `atombios` 超时 / `Cannot create addrlib` | **`1.19 s`** → `R9 M370X (2048MB, OpenGL 4.6 ACO)` → `5.0 s` 回 `0W` |
| 启动与 GDM 登录（`plymouth-quit-wait` + `card2`） | `10.3 s` 卡顿 + `card2: InvalidArgs` | 总启动 **`10.07 s`**（Plymouth `3.26 s`），**0 次 `InvalidArgs`** |
| AMD 独显运行时的 CPU 睿频 | 被锁死 **`800 MHz`**（SMC `BD_PROCHOT`，iGPU `200 MHz`） | **`3700 MHz`** 满频（`PROCHOT_NOW=0`），Intel 空闲静音 `2160/2000 RPM` |
| S3 深度休眠/唤醒（`Auto/Off`、`AMD/On` 与合盖） | `CORBRP=65535`、`ring gfx -110`、合盖发热 | **0 错误**、低温 S3（禁用 `PEG1`/`PEG0` 唤醒） |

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

# 3. 安装 apple-gmux-mbp115 DKMS v2.0（会自动替换旧版 v1.0；请先保留备用内核）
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
