# Живое переключение видеокарт, автопробуждение Thunderbolt и фикс S3/охлаждения на `MacBookPro11,5` под Linux (MacBook Pro 15" Mid 2015)

[English](README.md) · **Русский** · [中文](README.zh-CN.md) · [Español](README.es.md)

**Полноценное гибридное переключение видеокарт как в macOS без перезагрузки (`D3cold 0W ↔ активный D0`), автоматическое пробуждение дискретной видеокарты при подключении монитора по Thunderbolt 2 / MiniDP / HDMI, чистый глубокий сон S3 и исправление троттлинга SMC `BD_PROCHOT` на MacBook Pro (Retina, 15-inch, Mid 2015, `A1398`, `MacBookPro11,5`: Intel Iris Pro 5200 + AMD Radeon R9 M370X 2GB / Venus XT) под Linux (Arch Linux, CachyOS, Omarchy, Fedora, Ubuntu).**

### Что нового в `v2.0.0`
- **Нативный `AMDGPU_RUNPM_PX` (`D3cold 0W`, `DynOff ↔ DynPwr`) без пересборки `amdgpu.ko`:** GNOME/Mutter держит `/dev/dri/card*` постоянно открытым, пока AMD реально спит с потреблением `0W` (`D3cold`).
- **Автопробуждение по Thunderbolt 2 / MiniDP / HDMI (`hotplug_wake=1`):** воткнули кабель в спящую (`0W`) карту → аппаратное прерывание HPD от `gmux` само будит AMD (`53 мс` PCIe ready, `~1.5–2 с` до картинки `2560×1440 @ 164.96 Гц`) → вытащили кабель → чистый возврат в `D3cold` (`0W`) за `~4–5 с` без отскоков.
- **`gpu-run` без `pkexec` (`~1.19 с` из холодного `0W`):** открытие render-узла само будит AMD через kernel runtime PM и усыпляет обратно в `0W` после завершения программы.
- **GDM/boot grace (`mbp-gpu-helper` v4 + `mbp-gpu-sync`):** полностью убирает 10-секундную задержку `plymouth-quit-wait` и гонку `gnome-shell` `Failed to open gpu '/dev/dri/card2': Invalid argument` при входе в систему.
- **Обход двух багов апстримного `amdgpu.dc=0` (Linux 6.7–7.4+):** самоадаптирующийся `kretprobe` чинит утечку счётчика `pm_runtime` в `amdgpu_display_crtc_set_config()` (сам становится no-op на будущих исправленных ядрах) + `gmux_dpms_sanitize_work_fn` переводит пустые порты в `DPMS=Off` (убирая `-EBUSY`).
- **Опциональный контроллер кулеров GPU + VRM + CPU (`--with-fan-ctl` → `mbp-fan-ctl`):** убирает жёсткий троттлинг Apple SMC `BD_PROCHOT` (`800 МГц` CPU / `200 МГц` iGPU), который вызывал `mbpfan` (смотревший только на CPU). Читает **только** `coretemp` + `applesmc` (**0 пробуждений** спящей в `D3cold` AMD).

> **Область действия:** Встроенная Retina eDP-панель остаётся на **Intel Iris Pro 5200** (`force_igd=1` + `mbp115-ddi4`), а **AMD Radeon R9 M370X** спит в `D3cold` (`0W`) и мгновенно просыпается без перезагрузки для внешних мониторов (Thunderbolt 2 / MiniDP / HDMI), `gpu-run` и `DRI_PRIME`.
>
> **Дисклеймер (`GPL-2.0-only`, AS-IS):** Проверено **только** на одном физическом `MacBookPro11,5` (**Intel Core i7-4870HQ**, `Linux 7.4.0-3-cachyos`, GNOME Shell `51.2` Wayland; топовая BTO-версия **Core i7-4980HQ** использует ту же материнскую плату, Iris Pro 5200, R9 M370X и `gmux` v4.0.20). Всегда держите запасное стоковое ядро в загрузчике. Подробнее в [`DISCLAIMER.md`](DISCLAIMER.md).

---

## Подтверждённые замеры на `MacBookPro11,5` (`v2.0.0`)

| Показатель | До (стоковый `apple-gmux` + `mbpfan`) | После (`v2.0.0`: `apple-gmux-mbp115` + `mbp-fan-ctl`) |
| --- | --- | --- |
| Готовность PCIe Gen 3 x8 (`01:00.0` + `01:00.1`) | Гонка (~6 мс GPE при мёртвой шине) | **`53–54 мс`** (`gpu=0x68211002 aud=0xaab01002`) |
| Простой dGPU с открытым `card2` в GNOME 51 Wayland | Зависала в `D0` (~8–12 Вт) или `OFF` ломал мониторы | **`D3cold` (`0W`, `DynOff`)** — `5004/5000 мс` без пробуждений |
| Подключение Thunderbolt 2 / MiniDP из `0W` (`D3cold`) | Чёрный экран / нет автопробуждения | **`~1.5–2 с`** автопробуждение → `2560×1440 @ 164.96 Гц` (DP 1.2) |
| Отключение Thunderbolt 2 / MiniDP → возврат в `0W` | Оставалась в `D0` (утечка `pm_runtime` / `DPMS=On`) | **`~4–5 с`** чистый `D3cold` (`0W`), без отскоков |
| `gpu-run glxinfo -B` из `0W` (ноль `pkexec`) | Зависание `atombios` / `Cannot create addrlib` | **`1.19 с`** → `R9 M370X (2048MB, OpenGL 4.6 ACO)` → `0W` за `5.0 с` |
| Загрузка и вход в GDM (`plymouth-quit-wait` + `card2`) | Задержка `10.3 с` + `Failed to open gpu card2: InvalidArgs` | **`10.07 с`** вся загрузка (`3.26 с` Plymouth), **0 `InvalidArgs`** |
| Частота CPU при активной AMD | Зажата на **`800 МГц`** (SMC `BD_PROCHOT`, iGPU `200 МГц`) | **`3700 МГц`** турбо (`PROCHOT_NOW=0`), тихие `2160/2000 RPM` на Intel |
| Сон S3 `deep` (`Auto/Off` и `AMD/On` + закрытая крышка) | `CORBRP=65535`, `ring gfx -110`, нагрев с TB2 | **0 ошибок**, холодный S3 (`PEG1`/`PEG0` отключены), чистый выход |
| Живое переключение (`Auto ↔ Intel ↔ AMD`) | Требовалась перезагрузка (`0xbb/gpu-switch`) | **`81–1142 мс`** на лету без перезагрузки |

---

## Точные ошибки и симптомы, которые решает проект

- `Unable to change power state from D3cold to D0, device inaccessible` / `D3hot to D0`
- `[drm:atom_op_jump [amdgpu]] *ERROR* atombios stuck in loop for more than 20secs aborting`
- `amdgpu asic init failed` / `ring gfx test failed (-110)` / `GPU Recovery Failed: -110`
- `MESA: error: amdgpu: Cannot create addrlib.`
- `ring sdma1 timeout` / `ASIC reset failed -22`
- `snd_hda_intel 0000:01:00.1: CORB reset timeout#2, CORBRP = 65535`
- `Cache Line Size: 1020 bytes` / `MaxPayload 16384 bytes` на `01:00.1` после S3
- `Failed to open gpu '/dev/dri/card2': Invalid argument` (чёрный внешний монитор)
- Внешний монитор по Thunderbolt / MiniDP не пробуждает выключенную AMD
- AMD не засыпает в `D3cold` (`amdgpu_pmops_runtime_checks` `-EBUSY`, утечка `amdgpu_display_crtc_set_config`, `SOUND_POWER_SAVE_ON_PRF=0`, цикл пробуждения от `current_link_speed`)
- Сильные тормоза, CPU застрял на `800 МГц` (`798 МГц`) и iGPU на `200 МГц` при работе AMD (**Apple SMC `BD_PROCHOT`** из-за `mbpfan`)
- Нагрев MacBook в режиме сна с закрытой крышкой при подключённом Thunderbolt (`PEG1` wakeup)
- `MODE_CLOCK_HIGH` (чёрный экран `2880x1800@60Hz` на Intel `i915` — чинит `mbp115-ddi4`)

---

## Доказанные корневые причины (`dmesg`, `lspci`, `ftrace` и Haswell MSR)

1. **Гонка пробуждения PCIe (`apple-gmux.c`):** Стоковый драйвер пишет `0x01 → 0x03` в порт `0x50` и возвращает управление через ~6 мс, не дожидаясь готовности PCIe Gen 3 (**39–55 мс**). Повторная запись `0x01` по живой карте (`0x03`) снова роняет питание в `0xffffffff`.
2. **Порча PCI-конфига `01:00.1` мусором `0xffffffff` в S3:** `pci_pm_suspend_noirq()` сохраняет `0xffffffff` в конфиг аудио-функции `01:00.1`, что после пробуждения ломает и `snd_hda_intel` (`CORBRP=65535`), и `amdgpu` (`ring gfx timeout`). Фикс кэширует эталонный `pci_saved_state` для `01:00.0` и `01:00.1` и восстанавливает его до обращения драйверов.
3. **Неработающие внешние мониторы при статическом `vgaswitcheroo OFF`:** Решено через `runpm_px=1` (однократный `kprobe` на `amdgpu_pci_probe` включает нативный `AMDGPU_RUNPM_PX` без пересборки `amdgpu.ko`) + `hotplug_wake=1` (перехватывает аппаратный HPD от `gmux` на `gpe16` и будит AMD через `pm_runtime_get_sync()`). Также исправлен баг `t2linux` `force_igd`, сбрасывавший `GMUX_PORT_SWITCH_EXTERNAL` (`0x40`) в `IGD`.
4. **Два бага апстримного `amdgpu.dc=0` (Linux 6.7–7.4+):** утечка `pm_runtime` в `amdgpu_display_crtc_set_config()` (самоадаптирующийся `kretprobe`) и залипание отключённых портов в `DPMS=On` (`gmux_dpms_sanitize_work_fn` с повтором при `RPM_RESUMING` и `system_percpu_wq` на Linux ≥ 6.18).
5. **Скрытые блокировщики `D3cold`:** TLP `SOUND_POWER_SAVE_ON_PRF=0` (держал `01:00.1` активным на зарядке и блокировал `01:00.0` через `devlink`), чтение `current_link_speed` (будит `D3cold` через `pci_config_pm_runtime_get()`) и слишком короткий таймер сна (исправлено `runpm_autosuspend_ms=3000`).
6. **Гонка `TakeDevice(/dev/dri/card2)` на экране входа GDM:** `boot-apply` держит `power/control="on"` во время Plymouth и GDM (с 60-секундным таймером страховки), пока `mbp-gpu-sync` после входа не вызовет `session-ready`.
7. **Троттлинг Apple SMC `BD_PROCHOT` (`800 МГц` CPU / `200 МГц` iGPU):** доказано через регистры Haswell MSR (`0x690`, `0x6B0`, `0x19C`, `0x1B1`) — `mbpfan` смотрит только на CPU и держит кулеры на 2160 RPM, пока AMD греет `TG0P` до ~59°C, из-за чего SMC включает аварийный `BD_PROCHOT`. `mbp-fan-ctl` учитывает и CPU, и датчики GPU/VRM/радиатора из `applesmc` (не трогая `amdgpu` PCI/hwmon → ноль пробуждений `D3cold`).

> [!CAUTION]
> - **НИКОГДА не делайте `unbind` для `snd_hda_intel` (`0000:01:00.1`), пока dGPU в `D3cold` / `0xffffffff`** — `azx_remove()` зависнет в `D`-сне и заблокирует перезагрузку.
> - **НИКОГДА не читайте `0000:01:00.0/current_link_speed`, пока `runtime_status != active`** — ядро немедленно разбудит видеокарту из `D3cold`.

---

## Быстрый старт (`MacBookPro11,5`)

1. **Безопасная диагностика (ноль вмешательства в драйверы):**
   ```bash
   sudo bash tools/probe-gmux-power.sh --report --power-off-after
   ```
2. **Если чёрный экран на Intel (`MODE_CLOCK_HIGH`):**
   ```bash
   sudo bash tools/install-ddi4-dkms.sh
   ```
   Добавьте `softdep i915 pre: apple-gmux mbp115_ddi4` в `/etc/modprobe.d/mbp115-gpu.conf`, включите `apple-gmux mbp115_ddi4 i915` в initramfs и пересоберите initramfs.
3. **Установка `apple-gmux-mbp115` DKMS (`v2.0`):**
   Убедитесь, что стоят заголовки ядра и в загрузчике есть запасное ядро:
   ```bash
   sudo bash tools/install-gmux-dkms.sh
   ```
   *(Обновление с `v1.0` выполняется автоматически. На дистрибутивах, где R9 M370X берет драйвер `radeon`, добавьте `radeon.si_support=0 amdgpu.si_support=1`. Для ядер, сильно отличающихся от Linux 7.4, применяйте `patches/0001`–`0003`.)*
4. **Установка переключателя, хука сна и контроллера кулеров + GNOME 50/51:**
   ```bash
   sudo bash gpu-switcher/install.sh --with-sleep-hook --with-fan-ctl
   ```
   Перезагрузитесь (или один раз перелогиньтесь на Wayland) и включите расширение:
   ```bash
   gnome-extensions enable gpu-switcher@mbp115-live-gpu
   ```
5. **Рекомендуемые сопутствующие настройки:**
   - **TLP:** задайте `SOUND_POWER_SAVE_ON_PRF=1` и `RUNTIME_PM_DENYLIST="01:00.0 01:00.1"` в `/etc/tlp.d/`.
   - **Сон с закрытой крышкой и Thunderbolt:** отключите `PEG1`, `PEG0`, `RP03`, `RP04`, `XHC1`, `ARPT` в `/proc/acpi/wakeup` (оставьте `LID0` и `EC`), а режим clamshell разрешайте только при одновременном подключении монитора **и** зарядки.
   - **Внешние мониторы 144/165 Гц:** DisplayPort 1.2 (HBR2) на R9 M370X имеет потолок `720.00 МГц` (`17.28 Гбит/с`) — `2560×1440 @ 165 Гц` (`699.5 МГц`) работает нативно, а `180 Гц` (`720.2 МГц`) превышает аппаратный предел DP 1.2.
6. **Полный откат в любой момент:**
   ```bash
   sudo bash gpu-switcher/rollback.sh --remove-user
   sudo bash tools/rollback-gmux-dkms.sh
   sudo bash tools/rollback-ddi4-dkms.sh
   ```

---

## Помогите добавить другие MacBook Pro (вручную или через ИИ-агента)

У вас `MacBookPro10,1`, `11,3`, `13,3` или `14,3`? Прогоните безопасный тест и откройте **Hardware Report** Issue:
```bash
sudo bash tools/probe-gmux-power.sh --report --power-off-after
```
ИИ-агенты (Antigravity, OpenCode, Claude Code, Codex, Cursor) автоматически подхватывают [`AGENTS.md`](AGENTS.md) и скилл [`skills/macbook-gpu-port/SKILL.md`](skills/macbook-gpu-port/SKILL.md).

Issue и PR разбираются **пакетами раз в 1–3 месяца** — см. [`CONTRIBUTING.md`](CONTRIBUTING.md). Лицензия: **`GPL-2.0-only`** ([`LICENSE`](LICENSE)).
