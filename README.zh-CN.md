# MacBookPro11,5 (2015 中 15" MacBook Pro) Linux 双显卡免重启热切换与 S3 休眠修复

[English](README.md) · [Русский](README.ru.md) · **中文** · [Español](README.es.md)

**在 Linux（Arch Linux、CachyOS、Omarchy、Fedora、Ubuntu）下为 MacBook Pro（2015 年中 15 英寸 Retina，`A1398`，`MacBookPro11,5`：Intel Iris Pro 5200 + AMD Radeon R9 M370X 2GB / Venus XT）实现类似 macOS 的独立显卡免重启热启停（`0W ↔ ON`）、完整 S3 深度休眠/唤醒与 PRIME 动态切换（替代需重启的 `0xbb/gpu-switch` / `dgpu-off` 方案）。**

多年来，Linux 社区普遍认为在 `MacBookPro11,5` 上执行 `echo OFF > /sys/kernel/debug/vgaswitcheroo/switch` 关闭 AMD 独显后无法在不重启的情况下重新唤醒，且深度休眠（S3）后首次 3D 渲染会直接卡死。本仓库给出了**三个经实测验证的根因**、**带 DMI 保护的 `apple-gmux` 内核补丁与 DKMS 模块**（`+226` 行，含 S3 PCI 状态缓存与恢复）、解决 Intel 黑屏的 **`mbp115-ddi4`**、适用于其他 MacBook Pro 的**安全硬件时序探测脚本**、**便携式热切换套件 + GNOME 50/51 快捷设置扩展**，以及**可供 AI 编程代理安装的 Skill**。

> **范围说明：** 内置 Retina eDP 屏幕保持由 **Intel Iris Pro 5200** 驱动（`force_igd=1` + `mbp115-ddi4`），**AMD R9 M370X** 可在不重启的情况下实时上下电（`0W ↔ ON`）用于 `gpu-run`、`DRI_PRIME` 渲染与外接显示器；不会在 Wayland 运行时热切换内置屏幕的硬件多路复用器。
>
> **免责声明（`GPL-2.0-only`，按现状提供 AS-IS）：** 仅在一台 `MacBookPro11,5`（**Core i7-4870HQ**，`Linux 7.4.0-3-cachyos`，GNOME Shell `51.2` Wayland；同款高配 **Core i7-4980HQ** 版本采用相同主板、Iris Pro 5200、R9 M370X 与 `gmux` v4.0.20）上通过实测。安装树外内核模块存在风险，请务必在引导菜单中保留备用原版内核。详见 [`DISCLAIMER.md`](DISCLAIMER.md)。

---

## 实测结果（`MacBookPro11,5`）

| 指标 | 修复前（原版 `apple-gmux`） | 修复后（`apple-gmux-mbp115`） |
| --- | --- | --- |
| PCIe Gen 3 x8 硬件就绪（`01:00.0` + `01:00.1`） | 竞态（GPE ~6 ms 即返回，链路尚未就绪） | **`53 ms`**（`gpu=0x68211002 aud=0xaab01002`） |
| 完整在线 `OFF → ON`（GART + UVD + VCE + OpenGL 4.6 ACO） | `atombios` 卡死 20 秒 → 崩溃 / `card2` 损坏 | **`~1.36 s`**（无需重启） |
| 完整在线 `ON → OFF`（`discrete → auto`，`0W`） | 下次唤醒即失效 | **`~0.76 s`**（立即关闭） |
| `Auto`（关闭独显）S3 休眠 → 唤醒 → 启用 AMD → `glxinfo -B` | `CORBRP = 65535`、`BAR0 = 0xffffc004`、`ring gfx timeout` | **0 错误，OpenGL 4.6 ACO `2048MB`** |
| `AMD`（开启独显，配 `pre-suspend`）S3 休眠 → 唤醒 → `glxinfo -B` | `ring gfx test failed (-110)` / `GPU Recovery Failed: -110` | **0 错误，OpenGL 4.6 ACO `2048MB`**（`IRQ 68: 147 → 204`） |
| 守护进程本地状态刷新（0 次 `pkexec`） | — | **`0.69–0.98 ms`** |

---

## 修复的具体内核错误（搜索索引）

- `Unable to change power state from D3cold to D0, device inaccessible`
- `Unable to change power state from D3hot to D0, device inaccessible`
- `[drm:atom_op_jump [amdgpu]] *ERROR* atombios stuck in loop for more than 20secs aborting`
- `amdgpu asic init failed` / `ring gfx test failed (-110)`
- `MESA: error: amdgpu: Cannot create addrlib.`
- `ring sdma1 timeout` / `ASIC reset failed -22`
- `snd_hda_intel 0000:01:00.1: CORB reset timeout#2, CORBRP = 65535`
- `Cache Line Size: 1020 bytes` / `MaxPayload 16384 bytes`（S3 唤醒后出现在 `01:00.1`）
- `Failed to open gpu '/dev/dri/card2'`
- `MODE_CLOCK_HIGH`（Intel `i915` 驱动内置 `2880x1800@60Hz` 黑屏 — 由 `mbp115-ddi4` 修复）

---

## 三个根因总结

1. **PCIe 上电竞态：** 原版 `apple-gmux.c` 写入 `0x01 → 0x03` 到端口 `0x50` 后约 6 ms 即返回，但 R9 M370X 和 HDMI 音频芯片需要 **39–55 ms** 才会出现在 PCIe Gen 3 总线上，导致 `amdgpu` 访问 `0xffffffff` 并触发 20 秒 `atombios` 超时。
2. **重复写 `0x01` 掉电陷阱：** 当独显已处于 `0x03` 开启状态时再次写入 `0x01` 会将其重新掉电至 `0xffffffff`。
3. **S3 休眠导致伴随音频 `01:00.1` PCI 配置空间被 `0xffffffff` 污染：** 独显断电进入 S3 时，`pci_pm_suspend_noirq()` 会将 `0xffffffff` 保存到 `01:00.1` 的 `saved_config_space`（`BAR0=0xffffc004`、`CLS=0xff`、`MaxPayload=16384`、`ExtSynch+`）。唤醒恢复这些脏数据会导致 `CORBRP = 65535`、PCIe `FatalErr+`/`UnsupReq+`，并在首次 3D 渲染时引发 `amdgpu ring gfx timeout`。本修复在首次断电前通过 `pci_store_saved_state()` 缓存干净状态，并在 S3 唤醒或状态异常时于驱动访问前自动恢复。

> [!CAUTION]
> **切勿在独显处于 `D3cold` / `0xffffffff` 时对 `snd_hda_intel`（`0000:01:00.1`）执行 `unbind`！** 这会导致 `azx_remove()` 进入不可中断的 `D` 睡眠状态，从而卡死关机与重启。

---

## 快速开始（`MacBookPro11,5`）

```bash
# 1. 先运行 100% 安全的硬件时序探测（不触碰驱动）
sudo bash tools/probe-gmux-power.sh --report --power-off-after

# 2. 若 Intel 启动黑屏 (MODE_CLOCK_HIGH)，安装 mbp115-ddi4
sudo bash tools/install-ddi4-dkms.sh

# 3. 安装 apple-gmux-mbp115 DKMS（请先确保有备用内核并已安装内核头文件）
sudo bash tools/install-gmux-dkms.sh

# 4. 可选：安装热切换守护进程、休眠钩子与 GNOME 50/51 扩展
sudo bash gpu-switcher/install.sh --with-sleep-hook
# GNOME Wayland 注销重登录后启用：
gnome-extensions enable gpu-switcher@mbp115-live-gpu
```

更多细节（包括其他 MacBook Pro 型号测试、AI 代理 Skill [`skills/macbook-gpu-port/SKILL.md`](skills/macbook-gpu-port/SKILL.md)、上游内核提交说明与完整回滚命令）请参阅英文主文档 [`README.md`](README.md) 与 [`CONTRIBUTING.md`](CONTRIBUTING.md)。
