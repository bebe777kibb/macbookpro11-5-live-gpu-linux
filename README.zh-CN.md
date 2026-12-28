# MacBookPro11,5 (2015 中 15" MacBook Pro) Linux 双显卡免重启热切换、Thunderbolt 自动唤醒与 S3/温控修复

[English](README.md) · [Русский](README.ru.md) · **中文** · [Español](README.es.md)

**在 Linux（Arch Linux、CachyOS、Omarchy、Fedora、Ubuntu）下为 MacBook Pro（2015 年中 15 英寸 Retina，`A1398`，`MacBookPro11,5`：Intel Iris Pro 5200 + AMD Radeon R9 M370X 2GB / Venus XT）实现类似 macOS 的免重启混合双显卡切换（`D3cold 0W ↔ 活跃 D0`）、Thunderbolt 2 / MiniDP / HDMI 外接显示器插拔自动唤醒、完整 S3 深度休眠以及 Apple SMC `BD_PROCHOT` 降频温控修复。**

### `v2.2.1` 更新
- **完整支持 `amdgpu.dc=1`（`D3cold 0W` + 消除热插拔竞态黑屏，`apple-gmux-mbp115` `2.2.1`）：**
  - **零偏移量 `DRM_SWITCH_POWER_CHANGING` 打开竞态保护：** 在 `RPM_RESUMING`/`RPM_SUSPENDING` 期间清除 `DRM_SWITCH_POWER_CHANGING (2) → DRM_SWITCH_POWER_DYNAMIC_OFF (3)`，避免 `dc=1` 热插拔时 `drm_open_helper()` 返回 `-EINVAL`（修复 `Failed to reopen '/dev/dri/card2': InvalidArgs`），并在 `amdgpu_pmops_runtime_suspend` 失败时恢复 `DRM_SWITCH_POWER_ON (0)`。
  - **`disable_muxed_edp=1` 同时支持 `dc=0` 与 `dc=1`：** 在 `dc=1` 下同样稳定进入 `D3cold`（`0W`）。
- **修复 MagSafe AC↔DC 闪屏与 S3 唤醒后 `305/305 MHz` 锁频（BTF 自动生成偏移量）：**
  - 新增 `gen-si-dpm-offsets.sh`，在编译期通过 `pahole --btf_base` 提取精确 `amdgpu_device` 偏移量（支持 `.ko`/`.zst`/`.xz`/`.gz`，无 BTF 时优雅降级）。已在 `7.4.0-6-cachyos`（`LLVM=1`）与 `6.18.68-1-cachyos-lts`（`gcc`）零警告编译通过。
  - `si_dpm_fix_dc_mclk=1`（`0644`）在有外接屏时保持 `MCLK=112500` / `vddci=900 mV` / `vddc>=900 mV`，配合 `mbp-gpu-helper` 在外接屏连接时将 `AC=0` 保持为 `balanced`，彻底消除 MagSafe 插拔闪屏（实测零闪屏）。
  - `si_dpm_s3_ac_resync=1`（`0644`，带 `CONFIG_CFI`/`CONFIG_CFI_CLANG` 保护）在 S3 唤醒后重新同步 AC/DC DPM（恢复 `80000/112500`）。
- **加固模块卸载顺序 + 全新统一测试套件 `tools/mbp-gpu-test.py`：**
  - 支持 `--quick` / `--hw` / `--visual` / `--overview` / `--all` / `--manual-swipe`，零硬编码、自动诊断 `D3cold` 阻塞进程、输出去敏 `.md` + `.json` 报告。
- **动画与 Issue `#1` 说明：**
  - `amdgpu.dc=1` 明显改善常规 UI、窗口与滚动流畅度（三屏 `AC=0` 电池实测：`900×600` GSK 卡片 **`57.8–59.3 FPS`**，外接屏全屏动态+阴影 **`52.4–53.3 FPS`**，外接屏平滑滚动 **`45.9–57.1 FPS`**）。
  - **仍在探索最佳方案（Issue `#1`）：** 在多屏复杂系统动画（如 **GNOME Overview**，尤其开启 Blur my Shell 时）下，电池模式 `Auto (0W)` 仍会降至 **`~20–28 FPS`（Blur 开）/ `~28–38 FPS`（Blur 关）**（受限于 `i915 → AMD` 跨卡拷贝），仍在继续寻找兼顾 `0W` 休眠与跨发行版兼容的最佳方案。

<details>
<summary>此前 <code>v2.1.1</code> 修复</summary>
- **彻底消除 `amdgpu_display_crtc_set_config()` 电源引用计数守护中的竞态条件（`apple-gmux-mbp115` `2.1.1`）：**
  - **问题根因：** `v2.0.0–v2.1.0` 在整个 `~150 ms` 的 `amdgpu_display_crtc_set_config()` 期间对比 `usage_count`。若拔出外接显示器时恰好有 OpenGL/3D 应用正在 AMD 独显上渲染并在该窗口内释放了短时 ioctl 引用，会导致误判跳过释放，使 AMD 卡在 `D0` 直至重启（即使关闭所有应用或切回仅 Intel 模式也无法休眠）。
  - **修复方案：** 新增轻量 `drm_crtc_helper_set_config()` `kretprobe` 在 helper 返回瞬间采样 `post_cnt`（检测窗口由 `~150 ms` 缩小至 `~150 ns`），配合会话级 `gmux_disp_leak_confirmed` 锁存（后续拔线竞态窗口 `0 ns`，未来已修复内核仍自动 no-op），并补齐 `pm_runtime_get_sync() < 0` 提前返回保护。
  - **同步实测 4K@60Hz（`LG HDR 4K`，`DP-4`）：** 从 `0W` 唤醒至 Mutter GBM 仅 **`0.75–0.88 s`**，拔线检测 `74–75 ms`，`2.7–2.9 s` 稳定返回 `D3cold`（`0W`）。

</details>

<details>
<summary>此前 <code>v2.1.0</code> 核心升级</summary>

- **Thunderbolt 2 / MiniDP 唤醒进入 1 秒内（`0.92 s` 从 `0W` `D3cold` 唤醒）且 `amdgpu` 启动提速 6.2×（`0.19 s`）：** `disable_muxed_edp=1` 消除 `eDP-2` 540 ms 忙等待；`skip_dgpu_codecs=1` 安全跳过老旧 `UVD`/`VCE`（零污染、省 `~660 ms`、消除 `VCE busy`）；零互斥锁冲突 HPD 与 `2000 ms` 自动休眠；仅 Intel 模式原生多语言系统通知（一键 `0.98 s` 唤醒）；修复快速换插 `DP-3 ↔ DP-4` 僵尸端口。

</details>

<details>
<summary>此前 <code>v2.0.0</code> 基础特性</summary>

- 原生内核 `AMDGPU_RUNPM_PX`（`D3cold 0W`）无需重编译 `amdgpu.ko`、硬件 HPD 自动唤醒、`gpu-run` 零 `pkexec` 卸载、GDM 启动宽限、自适应 `amdgpu_display_crtc_set_config()` 泄漏修复，以及 GPU + VRM + CPU 智能风扇 `mbp-fan-ctl`（修复 Apple SMC `BD_PROCHOT`）。

</details>

> **范围说明：** 内置 Retina eDP 屏幕保持由 **Intel Iris Pro 5200** 驱动（`force_igd=1` + `mbp115-ddi4`），**AMD R9 M370X** 在空闲时处于 `D3cold`（`0W`），插拔外接显示器或运行 `gpu-run` / `DRI_PRIME` 时无需重启即时唤醒。
>
> **免责声明（`GPL-2.0-only`，按现状提供 AS-IS）：** 仅在一台 `MacBookPro11,5`（**Core i7-4870HQ**，`Linux 7.4.0-3-cachyos`，GNOME Shell `51.2` Wayland；高配 BTO **Core i7-4980HQ** 版本采用完全相同的主板、Iris Pro 5200、R9 M370X 与 `gmux` v4.0.20）上实测通过。请务必在引导菜单保留原版备用内核，详见 [`DISCLAIMER.md`](DISCLAIMER.md)。

---

## 实测结果（`MacBookPro11,5`，`v2.1.1`）

### 提速对比（`v2.0.0 → v2.1.1`，`journalctl -o short-precise` 实测）

| 场景 | `v2.0.0` | `v2.1.1` | 提升 |
| --- | --- | --- | --- |
| 启动时 `amdgpu` 初始化 | `1.18 s` | **`0.19 s`** | **提速 6.2×** |
| 从 `0W` 插入 Thunderbolt 2 / MiniDP（`Auto` → Mutter GBM） | 约 `3.0 s` | **`0.75–0.92 s`**（内核 HPD `0.65–0.77 s`） | **提速 3×** |
| 仅 Intel 通知点击 **`切换为自动并启用`** → Mutter GBM | `3.21 s`（两次 `pkexec`） | **`0.98 s`**（一键，单次 `pkexec`） | **提速 3.3×** |
| 内核拔线检测（`gmux-hotplug`） | `589 ms` | **`31–75 ms`** | **提速 8–19×** |
| 关闭 CRTC / `gpu-run` 后返回 `D3cold`（`0W`） | 约 `3.6–5.0 s` | **`2.0–2.8 s`** | **提速 ~1.5–2×** |
| `gpu-run glxinfo -B` 冷唤醒（从 `0W`，零 `pkexec`） | `1.19–1.34 s` | **`0.87 s`**（PCI 就绪 `46–51 ms`） | **提速 ~1.4–1.5×** |
| 快速换插 `DP-3 ↔ DP-4` 或 AMD 3D 负载下拔线 | 可能泄漏计数 / 卡在 `D0` | **稳定回到 `D3cold`（`0W`，竞态窗口 `0 ns`）** | **已修复** |
| 唤醒时 `VCE busy` 警告 | 存在 | **0**（恢复：`skip_dgpu_codecs=0`） | **已消除** |
| 整夜 S3 深度休眠（实测 `6.5 h`） | 0 错误 | **耗电 `−0.47%`（`~0.07%/h`），0 误唤醒** | **已验证** |

| 综合对比 | 修复前（原版 `apple-gmux` + `mbpfan`） | 修复后（`v2.1.1`：`apple-gmux-mbp115` + `mbp-fan-ctl`） |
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

# 3. 安装 apple-gmux-mbp115 DKMS v2.2.1（会自动替换旧版 v2.2.0/v2.1.1/v2.1/v2.0/v1.0；请先保留备用内核）
sudo bash tools/install-gmux-dkms.sh

# 4. 运行统一验证/FPS 测试套件
python3 tools/mbp-gpu-test.py --quick
sudo python3 tools/mbp-gpu-test.py --all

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
