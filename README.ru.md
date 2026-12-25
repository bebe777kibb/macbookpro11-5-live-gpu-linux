# Живое переключение видеокарт и фикс S3-сна на MacBook Pro 15" Mid 2015 (`MacBookPro11,5`) под Linux

[English](README.md) · **Русский** · [中文](README.zh-CN.md) · [Español](README.es.md)

**Живое динамическое переключение дискретной видеокарты на лету (как в macOS, без перезагрузки: `0W ↔ ON`), чистый глубокий сон S3 и PRIME-переключение на MacBook Pro (Retina, 15-inch, Mid 2015, `A1398`, `MacBookPro11,5`: Intel Iris Pro 5200 + AMD Radeon R9 M370X 2GB / Venus XT) под Linux (Arch Linux, CachyOS, Omarchy, Fedora, Ubuntu).**

Годами в темах по Arch/CachyOS/Linux писали, что после `echo OFF > /sys/kernel/debug/vgaswitcheroo/switch` (или `dgpu-off`) на `MacBookPro11,5` разбудить AMD R9 M370X без перезагрузки (`0xbb/gpu-switch`) невозможно — а после глубокого сна S3 дискретка намертво вешалась на первом же 3D-кадре. В этом репозитории разобраны **все три доказанные корневые причины**, выложен **DMI-защищённый фикс `apple-gmux`** (`+226` строк с таблицей моделей и сохранением/восстановлением PCI-состояния при S3 — в виде патча и DKMS), обход чёрного экрана **`mbp115-ddi4`**, **безопасный универсальный тест таймингов** для других MacBook Pro, **портативный переключатель (`gpu-run`, `DRI_PRIME`, совместимо с `switcheroo-control`) + расширение GNOME 50/51** и **готовый скилл для ИИ-агентов**, чтобы владельцы других MacBook могли безопасно протестировать своё железо и помочь развитию проекта.

> **Важно про область действия:** Встроенная Retina eDP-панель остаётся на **Intel Iris Pro 5200** (`force_igd=1` + `mbp115-ddi4`), а **AMD R9 M370X** динамически включается и выключается (`0W ↔ ON` без перезагрузки) для `gpu-run`, `DRI_PRIME` и внешних мониторов. Внутренний экран не переподключается на `amdgpu` на лету при запущенном Wayland-композиторе.
>
> **Дисклеймер (`GPL-2.0-only`, AS-IS):** Проверено **только** на одном физическом `MacBookPro11,5` (**Intel Core i7-4870HQ**, `Linux 7.4.0-3-cachyos`, GNOME Shell `51.2` Wayland; топовая BTO-версия `MacBookPro11,5` на **Core i7-4980HQ** использует ту же материнскую плату, Iris Pro 5200, R9 M370X и `gmux` v4.0.20). Модули ядра несут риск — всегда держите запасное стоковое ядро в загрузчике. Подробнее в [`DISCLAIMER.md`](DISCLAIMER.md).

---

## Подтверждённые замеры на `MacBookPro11,5`

| Показатель | До (стоковый `apple-gmux`) | После (`apple-gmux-mbp115`) |
| --- | --- | --- |
| Аппаратная готовность PCIe Gen 3 x8 (`01:00.0` + `01:00.1`) | Гонка (~6 мс GPE при мёртвой шине) | **`53 мс`** (`gpu=0x68211002 aud=0xaab01002`) |
| Полный живой `OFF → ON` (GART + UVD + VCE + OpenGL 4.6 ACO) | 20 с зависания `atombios` → краш / битая `card2` | **`~1.36 с`** (без перезагрузки) |
| Полный живой `ON → OFF` (`discrete → auto`, `D3hot`/`D3cold`, `0W`) | Работает до следующей попытки разбудить | **`~0.76 с`** (мгновенно) |
| Сон S3 `deep` в `Auto` (`Off`) → выход → включение AMD → `glxinfo -B` | `CORBRP = 65535`, `BAR0 = 0xffffc004`, `ring gfx timeout` | **0 ошибок, OpenGL 4.6 ACO `2048MB`** (`01:00.1` восстановлен чисто) |
| Сон S3 `deep` в `AMD` (`ON`, с `pre-suspend`) → выход → `glxinfo -B` | `ring gfx test failed (-110)` / `GPU Recovery Failed: -110` | **0 ошибок, OpenGL 4.6 ACO `2048MB`** (`IRQ 68`: `147 → 204`) |
| `gpu-run glxinfo -B` | `MESA: error: amdgpu: Cannot create addrlib` | `AMD Radeon R9 M370X (radeonsi, verde, ACO)`, `2048MB`, `53–57°C` простой |
| Локальный `refresh` демона (0 вызовов `pkexec`) | — | **`0.69–0.98 мс`** |
| Повторные циклы `discrete → auto → integrated` | `ring sdma1 timeout` / `ASIC reset failed -22` | **0 ошибок** |

---

## Точные ошибки, которые решает проект (для поиска)

- `Unable to change power state from D3cold to D0, device inaccessible`
- `Unable to change power state from D3hot to D0, device inaccessible`
- `[drm:atom_op_jump [amdgpu]] *ERROR* atombios stuck in loop for more than 20secs aborting`
- `amdgpu asic init failed` / `ring gfx test failed (-110)`
- `MESA: error: amdgpu: Cannot create addrlib.`
- `ring sdma1 timeout` / `ASIC reset failed -22`
- `snd_hda_intel 0000:01:00.1: CORB reset timeout#2, CORBRP = 65535`
- `Cache Line Size: 1020 bytes` / `MaxPayload 16384 bytes` на `01:00.1` после S3
- `Failed to open gpu '/dev/dri/card2'`
- `MODE_CLOCK_HIGH` (чёрный экран `2880x1800@60Hz` на Intel `i915` — чинит `mbp115-ddi4`)

---

## Три корневые причины (доказано по `dmesg`, `lspci -vv -xxx` и `apple_gmux` debugfs)

1. **Гонка пробуждения PCIe:** Стоковый `apple-gmux.c` (`gmux_set_discrete_state`) пишет `0x01 → 0x03` в `GMUX_PORT_DISCRETE_POWER` (`0x50`) и возвращает управление через ~6 мс по ACPI GPE, **не дожидаясь** поднятия питания и шины PCIe Gen 3 (**39–55 мс**). `amdgpu` бьёт `pci_set_power_state(D0)` по мёртвому `0xffffffff` → 20-секундный цикл `atombios` → `ring gfx test failed (-110)` → шторм сбросов `sdma1`.
2. **Ловушка повторного `0x01`:** Повторная запись `0x01` в порт `0x50`, когда дискретка уже жива (`0x03`), **роняет питание обратно в `0xffffffff`**.
3. **Порча PCI-конфига `01:00.1` мусором `0xffffffff` во время S3:** Пока дискретка выключена (`0xffffffff`), при входе в S3 `pci_pm_suspend_noirq()` сохраняет `0xffffffff` в `saved_config_space` аудио-функции `01:00.1` (`BAR0=0xffffc004`, `Cache Line Size: 1020 bytes` (`0xff`), `DevCtl MaxPayload=16384`, `LnkCtl ExtSynch+`, `ParErr+ / SERR+`). После пробуждения этот мусор заливается на общий кристалл Venus XT → `CORB reset timeout#2, CORBRP = 65535` → PCIe `FatalErr+` / `UnsupReq+` → **`amdgpu ring gfx timeout` (`GPU Recovery Failed: -110`)** на первом же 3D-кадре.
   - **Фикс внутри `apple-gmux-mbp115`:** Кэширует эталонный `pci_saved_state` для `01:00.0` и `01:00.1` через `pci_store_saved_state()` перед первым выключением и автоматически восстанавливает чистый конфиг после S3 (или при порче) **до** обращения `amdgpu` и `snd_hda_intel`.

> [!CAUTION]
> **НИКОГДА не делайте `unbind` для `snd_hda_intel` (`0000:01:00.1`), пока dGPU в `D3cold` / `0xffffffff`!**
> `azx_remove()` зависает в непрерываемом `D`-сне и вешает перезагрузку/выключение до жёсткого удержания кнопки питания.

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
3. **Установка фикса `apple-gmux-mbp115` (DKMS):**
   Убедитесь, что стоят заголовки ядра и в загрузчике есть запасное ядро:
   ```bash
   sudo bash tools/install-gmux-dkms.sh
   ```
   *(На не-Arch/CachyOS дистрибутивах, если R9 M370X подхватывается драйвером `radeon`, добавьте `radeon.si_support=0 amdgpu.si_support=1` в параметры ядра. Для ядер, сильно отличающихся от Linux 7.4, применяйте [`patches/0001-apple-gmux-wait-dgpu-pci-ready.patch`](patches/0001-apple-gmux-wait-dgpu-pci-ready.patch).)*
4. **Опционально — живой переключатель + хук сна + GNOME 50/51 расширение:**
   ```bash
   sudo bash gpu-switcher/install.sh --with-sleep-hook
   ```
   На GNOME Wayland один раз перелогиньтесь и выполните:
   ```bash
   gnome-extensions enable gpu-switcher@mbp115-live-gpu
   ```
5. **Полный откат в любой момент:**
   ```bash
   sudo bash gpu-switcher/rollback.sh --remove-user
   sudo bash tools/rollback-gmux-dkms.sh
   sudo bash tools/rollback-ddi4-dkms.sh
   ```

---

## Помогите добавить другие MacBook Pro (своими руками или через ИИ-агента)

У вас `MacBookPro10,1`, `11,3`, `13,3` или `14,3`? Прогоните безопасный тест и откройте **Hardware Report** Issue:
```bash
sudo bash tools/probe-gmux-power.sh --report --power-off-after
```
Если пользуетесь ИИ-агентом (Antigravity, OpenCode, Claude Code, Codex, Cursor) — он сам подхватит [`AGENTS.md`](AGENTS.md) и скилл [`skills/macbook-gpu-port/SKILL.md`](skills/macbook-gpu-port/SKILL.md).

Issue и PR просматриваются **пакетами примерно раз в 1–3 месяца** — подробности в [`CONTRIBUTING.md`](CONTRIBUTING.md). Лицензия: **`GPL-2.0-only`** ([`LICENSE`](LICENSE)).
