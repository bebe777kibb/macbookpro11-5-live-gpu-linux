# Живое переключение видеокарт, автопробуждение Thunderbolt и фикс S3/охлаждения на `MacBookPro11,5` под Linux (MacBook Pro 15" Mid 2015)

[English](README.md) · **Русский** · [中文](README.zh-CN.md) · [Español](README.es.md)

**Полноценное гибридное переключение видеокарт как в macOS без перезагрузки (`D3cold 0W ↔ активный D0`), автоматическое пробуждение дискретной видеокарты при подключении монитора по Thunderbolt 2 / MiniDP / HDMI, чистый глубокий сон S3 и исправление троттлинга SMC `BD_PROCHOT` на MacBook Pro (Retina, 15-inch, Mid 2015, `A1398`, `MacBookPro11,5`: Intel Iris Pro 5200 + AMD Radeon R9 M370X 2GB / Venus XT) под Linux (Arch Linux, CachyOS, Omarchy, Fedora, Ubuntu).**

### Что нового в `v2.1.1`
- **Устранена гонка (race condition) в защите счётчика `pm_runtime` (`apple-gmux-mbp115` `2.1.1`):**
  - **В чём была проблема:** в `v2.0.0–v2.1.0` самоадаптирующийся `kretprobe` сравнивал `usage_count` до и после всего вызова `amdgpu_display_crtc_set_config()` (окно `~150 мс`). Если в момент вытыкания монитора параллельно на AMD работало OpenGL/3D-приложение (например, GPU-терминал, игра или `gpu-run`), оно могло завершить кадр и уменьшить `usage_count` посреди этих 150 мс — тогда проверка `cnt_after < cnt_before` давала ложноотрицательный результат и пропускала освобождение утёкшей ссылки, из-за чего AMD оставалась в `D0` до перезагрузки даже после закрытия всех программ и переключения в «Только Intel».
  - **Как исправлено:** добавлен лёгкий `kretprobe` на `drm_crtc_helper_set_config()`, замеряющий `post_cnt` сразу после возврата хелпера (окно сократилось в **1 000 000 раз**: `~150 мс → ~150 нс`), плюс защёлка **`gmux_disp_leak_confirmed`** на время жизни загруженного `amdgpu.ko` (окно гонки **`0 нс`** на всех последующих отключениях; на будущих исправленных ядрах автоадаптация по-прежнему остаётся no-op), а также защита от раннего выхода при ошибке `pm_runtime_get_sync() < 0`.
  - **Дополнительно проверено вживую на 4K@60Hz (`LG HDR 4K`, `DP-4`):** `0.75–0.88 с` от втыкания кабеля из `0W` до Mutter GBM (`0.65–0.74 с` ядерный HPD), детекция вытыкания `74–75 мс`, чистый возврат в `D3cold` (`0W`) за `2.7–2.9 с`.

<details>
<summary>Ранее в <code>v2.1.0</code> (Пробуждение быстрее 1 с и уведомление в Intel-режиме)</summary>

- **Пробуждение Thunderbolt 2 / MiniDP быстрее 1 секунды (`0.92 с` из `0W` `D3cold`) и в 6.2× более быстрый старт `amdgpu` (`0.19 с`):**
  - **Убран скрытый 540-мс простой на `card2-eDP-2` (`disable_muxed_edp=1`):** пока внутренний Retina-экран работает на Intel (`force_igd=1`), пустой `eDP-2` на AMD переводится в `polled=0` + `DRM_FORCE_OFF` (и автоматически восстанавливается при переключении экрана на AMD). Это убирает цикл `for (i=0; i<300; i++) mdelay(1)` в `amdgpu_atombios_encoder_set_edp_panel_power()` + `~240 мс` таймаута AUX на каждом пробуждении, hotplug и запросе композитора.
  - **Безопасный пропуск старых кодеков `UVD`/`VCE` (`skip_dgpu_codecs=1`, без taint ядра и без правок GRUB):** однократный `kprobe` на `amdgpu_device_ip_block_add` (снимается сразу после загрузки `amdgpu`, тройная защита: DMI + точный поток `probe` встроенной dGPU + `copy_from_kernel_nofault()` по `(type, major, minor)` и имени `"uvd_v3_1"`/`"vce_v1_0"`) пропускает устаревшие кодеки AMD, т.к. VA-API работает на Intel `i965` — экономит `~660 мс` на каждом пробуждении и убирает `VCE busy` (можно вернуть обратно через `apple_gmux.skip_dgpu_codecs=0`).
  - **Быстрый HPD без коллизий мьютексов + автосон `2000 мс`:** убран лишний `msleep(150)`, устранена конкуренция `gmux_dpms_sanitize` с `gmux_hotplug_work_fn` за `mode_config.mutex`, ускорен опрос PCIe (`usleep_range(3000, 5000)` → `46–51 мс`), а `runpm_autosuspend_ms=2000` ускоряет выключение примерно на секунду без отскоков Mutter.
- **Нативное системное уведомление при подключении кабеля в режиме «Только Intel» (`mbp-gpu-sync` + `probe_displays`):**
  - Втыкание Thunderbolt / MiniDP / HDMI в строгом режиме **Intel (`0W`)** показывает системное уведомление (`org.freedesktop.Notifications` в стиле вашей ОС, автоязык **RU / EN / ZH / ES**) с кнопками **`Включить (режим Auto)`** (один атомарный `pkexec set-mode auto --probe` → ядерный `probe_displays=1` → **`0.98 с`** до картинки!) и **`Игнорировать`** (умная логика plug/unplug: при вытыкании кабеля после «Игнорировать» уведомление не дублируется, а если выдернуть кабель, пока баннер на экране — он сам исчезает).
- **Исправление «зомби»-коннектора при быстром перетыкании `DP-3 ↔ DP-4`:** `gmux_dpms_sanitize_work_fn` теперь проверяет реально активный CRTC вместо простого `!conn->encoder`, поэтому AMD гарантированно уходит в `D3cold` (`0W`) даже при быстрой смене портов Thunderbolt.

</details>

<details>
<summary>Ранее в <code>v2.0.0</code> (База)</summary>

- Нативный `AMDGPU_RUNPM_PX` (`D3cold 0W`, `DynOff ↔ DynPwr`) без пересборки `amdgpu.ko`, аппаратный HPD auto-wake (`hotplug_wake=1`), `gpu-run` без `pkexec`, GDM/boot grace, самоадаптирующийся фикс утечки `pm_runtime` в `amdgpu_display_crtc_set_config()` и контроллер кулеров GPU + VRM + CPU (`mbp-fan-ctl`, фикс SMC `BD_PROCHOT`).

</details>

> **Область действия:** Встроенная Retina eDP-панель остаётся на **Intel Iris Pro 5200** (`force_igd=1` + `mbp115-ddi4`), а **AMD Radeon R9 M370X** спит в `D3cold` (`0W`) и мгновенно просыпается без перезагрузки для внешних мониторов (Thunderbolt 2 / MiniDP / HDMI), `gpu-run` и `DRI_PRIME`.
>
> **Дисклеймер (`GPL-2.0-only`, AS-IS):** Проверено **только** на одном физическом `MacBookPro11,5` (**Intel Core i7-4870HQ**, `Linux 7.4.0-3-cachyos`, GNOME Shell `51.2` Wayland; топовая BTO-версия **Core i7-4980HQ** использует ту же материнскую плату, Iris Pro 5200, R9 M370X и `gmux` v4.0.20). Всегда держите запасное стоковое ядро в загрузчике. Подробнее в [`DISCLAIMER.md`](DISCLAIMER.md).

---

## Подтверждённые замеры на `MacBookPro11,5` (`v2.1.1`)

### Ускорение `v2.0.0 → v2.1.1` (точные замеры по `journalctl -o short-precise`)

| Сценарий | Было (`v2.0.0`) | Стало (`v2.1.1`) | Ускорение |
| --- | --- | --- | --- |
| Инициализация `amdgpu` при старте ОС | `1.18 с` | **`0.19 с`** | **6.2× быстрее** |
| Втыкание Thunderbolt 2 / MiniDP из `0W` (`Auto` → Mutter GBM) | `~3.0 с` | **`0.75–0.92 с`** (`0.65–0.77 с` ядерный HPD) | **3× быстрее** |
| Клик **`Включить (режим Auto)`** из Intel-уведомления → Mutter GBM | `3.21 с` *(два `pkexec`)* | **`0.98 с`** *(1 клик, 1 `pkexec`)* | **3.3× быстрее** |
| Определение вытыкания кабеля в ядре (`gmux-hotplug`) | `589 мс` | **`31–75 мс`** | **8–19× быстрее** |
| Возврат AMD в `D3cold` (`0W`) после отключения CRTC / `gpu-run` | `~3.6–5.0 с` | **`2.0–2.8 с`** | **~1.5–2× быстрее** |
| Холодный `gpu-run glxinfo -B` из `0W` (ноль `pkexec`) | `1.19–1.34 с` | **`0.87 с`** (`46–51 мс` PCI ready) | **~1.4–1.5× быстрее** |
| Перетыкание `DP-3 ↔ DP-4` или вытыкание под 3D-нагрузкой на AMD | Могла утечь PM-ссылка / остаться `D0` | **`D3cold` (`0W`) стабильно (окно гонки `0 нс`)** | **Исправлено** |
| Предупреждения `VCE busy` при пробуждении | Были | **0** *(отмена: `skip_dgpu_codecs=0`)* | **Устранено** |

### Общее сравнение (стоковый Linux vs. `v2.1.1`)

| Показатель | До (стоковый `apple-gmux` + `mbpfan`) | После (`v2.1.1`: `apple-gmux-mbp115` + `mbp-fan-ctl`) |
| --- | --- | --- |
| Готовность PCIe Gen 3 x8 (`01:00.0` + `01:00.1`) | Гонка (~6 мс GPE при мёртвой шине) | **`46–51 мс`** (`gpu=0x68211002 aud=0xaab01002`) |
| Простой dGPU с открытым `card2` в GNOME 51 Wayland | Зависала в `D0` (~8–12 Вт) или `OFF` ломал мониторы | **`D3cold` (`0W`, `DynOff`)** — `5004/5000 мс` без пробуждений |
| Подключение Thunderbolt 2 / MiniDP из `0W` (`D3cold`) | Чёрный экран / нет автопробуждения | **`0.75–0.92 с`** до Mutter GBM → `3840×2160 @ 60 Гц` и `2560×1440 @ 164.96 Гц` (DP 1.2) |
| Подключение кабеля в режиме «Только Intel» | Никакой реакции (нужно вручную менять режим и перетыкать) | **Системное уведомление (`ru`/`en`/`zh`/`es`)** → 1 клик (**`0.98 с`**) или `Игнорировать` |
| `gpu-run glxinfo -B` из `0W` (ноль `pkexec`) | Зависание `atombios` / `Cannot create addrlib` | **`0.87 с`** → `R9 M370X (2048MB, OpenGL 4.6 ACO)` → `0W` за `2.2 с` |
| Частота CPU при активной AMD | Зажата на **`800 МГц`** (SMC `BD_PROCHOT`, iGPU `200 МГц`) | **`3700 МГц`** турбо (`PROCHOT_NOW=0`), тихие `2160/2000 RPM` на Intel |
| Ночной сон S3 `deep` (`6.5 ч` реальный тест) | `CORBRP=65535`, `ring gfx -110`, нагрев с TB2 | **`−0.47%` батареи (`~0.07%/ч`)**, **0 ложных пробуждений**, **0 ошибок** |
| Живое переключение (`Auto ↔ Intel ↔ AMD`) | Требовалась перезагрузка (`0xbb/gpu-switch`) | **Мгновенно на лету**, без перезагрузки |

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
4. **Два бага апстримного `amdgpu.dc=0` (Linux 6.7–7.4+):** утечка `pm_runtime` в `amdgpu_display_crtc_set_config()` (защита без гонок через `drm_crtc_helper_set_config()` + защёлку `gmux_disp_leak_confirmed`) и залипание отключённых портов в `DPMS=On` (`gmux_dpms_sanitize_work_fn` с повтором при `RPM_RESUMING` и `system_percpu_wq` на Linux ≥ 6.18).
5. **Скрытые блокировщики `D3cold`:** TLP `SOUND_POWER_SAVE_ON_PRF=0` (держал `01:00.1` активным на зарядке и блокировал `01:00.0` через `devlink`), чтение `current_link_speed` (будит `D3cold` через `pci_config_pm_runtime_get()`) и «зомби»-коннектор при быстром перетыкании `DP-3 ↔ DP-4` (исправлено проверкой активного CRTC + `runpm_autosuspend_ms=2000`).
6. **Скрытые `~1.2–1.7 с` задержки пробуждения в `amdgpu` (`eDP-2` + `UVD`/`VCE`):** `amdgpu_atombios_encoder_set_edp_panel_power()` крутил `300 мс` `mdelay(1)` + `240 мс` AUX на пустом `card2-eDP-2` по 2–3 раза за пробуждение (`disable_muxed_edp=1`), а устаревшие `uvd_v3_1` + `vce_v1_0` тратили `663 мс` и сыпали `VCE busy` (`skip_dgpu_codecs=1`, отменяется через `apple_gmux.skip_dgpu_codecs=0`).
7. **Гонка `TakeDevice(/dev/dri/card2)` на экране входа GDM:** `boot-apply` держит `power/control="on"` во время Plymouth и GDM (с 60-секундным таймером страховки), пока `mbp-gpu-sync` после входа не вызовет `session-ready`.
8. **Троттлинг Apple SMC `BD_PROCHOT` (`800 МГц` CPU / `200 МГц` iGPU):** доказано через регистры Haswell MSR (`0x690`, `0x6B0`, `0x19C`, `0x1B1`) — `mbpfan` смотрит только на CPU и держит кулеры на 2160 RPM, пока AMD греет `TG0P` до ~59°C, из-за чего SMC включает аварийный `BD_PROCHOT`. `mbp-fan-ctl` учитывает и CPU, и датчики GPU/VRM/радиатора из `applesmc` (не трогая `amdgpu` PCI/hwmon → ноль пробуждений `D3cold`).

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
3. **Установка `apple-gmux-mbp115` DKMS (`v2.1.1`):**
   Убедитесь, что стоят заголовки ядра и в загрузчике есть запасное ядро:
   ```bash
   sudo bash tools/install-gmux-dkms.sh
   ```
   *(Обновление с `v2.0` и `v1.0` выполняется автоматически. На дистрибутивах, где R9 M370X берет драйвер `radeon`, добавьте `radeon.si_support=0 amdgpu.si_support=1`. Для ядер, сильно отличающихся от Linux 7.4, применяйте `patches/0001`–`0003`.)*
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
