# Conmutación de GPU en vivo, auto-despertar Thunderbolt y arreglos S3/térmicos en `MacBookPro11,5` bajo Linux (MacBook Pro 15" Mid 2015)

[English](README.md) · [Русский](README.ru.md) · [中文](README.zh-CN.md) · **Español**

**Conmutación híbrida estilo macOS sin reiniciar (`D3cold 0W ↔ D0 activo`), despertar automático al conectar monitores externos por Thunderbolt 2 / MiniDP / HDMI, suspensión profunda S3 limpia y corrección del estrangulamiento térmico SMC `BD_PROCHOT` en MacBook Pro (Retina, 15-inch, Mid 2015, `A1398`, `MacBookPro11,5`: Intel Iris Pro 5200 + AMD Radeon R9 M370X 2GB / Venus XT) bajo Linux (Arch Linux, CachyOS, Omarchy, Fedora, Ubuntu).**

### Novedades en `v2.0.0`
- **`AMDGPU_RUNPM_PX` nativo del kernel (`D3cold 0W`, `DynOff ↔ DynPwr`) sin recompilar `amdgpu.ko`:** GNOME/Mutter mantiene abierto `/dev/dri/card*` permanentemente mientras la AMD duerme a `0W` (`D3cold`).
- **Auto-despertar Thunderbolt 2 / MiniDP / HDMI (`hotplug_wake=1`):** Al conectar un monitor con la dGPU en `0W`, la interrupción hardware HPD de `gmux` despierta la AMD automáticamente (`53 ms` PCIe listo, `~1.5–2 s` hasta imagen `2560×1440 @ 164.96 Hz`), y al desconectar regresa limpiamente a `D3cold` (`0W`) en `~4–5 s` sin rebotes.
- **`gpu-run` sin `pkexec` (`~1.19 s` desde `0W`):** Abrir el nodo render despierta la dGPU de forma nativa vía runtime PM del kernel y la vuelve a suspender a `0W` al salir.
- **Gracia de arranque/GDM (`mbp-gpu-helper` v4 + `mbp-gpu-sync`):** Elimina la pausa de `10.3 s` en `plymouth-quit-wait` y la carrera `Failed to open gpu '/dev/dri/card2': Invalid argument` en `gnome-shell` al iniciar sesión.
- **Solución a dos bugs upstream de `amdgpu.dc=0` (Linux 6.7–7.4+):** `kretprobe` autoadaptable para la fuga de referencia `pm_runtime` en `amdgpu_display_crtc_set_config()` (se vuelve no-op automáticamente en kernels corregidos) + `gmux_dpms_sanitize_work_fn` para conectores desconectados atascados en `DPMS=On` (`-EBUSY`).
- **Controlador opcional de ventiladores GPU + VRM + CPU (`--with-fan-ctl` → `mbp-fan-ctl`):** Evita que `mbpfan` (solo CPU) dispare el fallo térmico Apple SMC `BD_PROCHOT` (`800 MHz` CPU / `200 MHz` iGPU) al usar la AMD. Lee **solo** `coretemp` + `applesmc` (**0 despertares** a `D3cold`).

> **Alcance:** El panel interno Retina eDP permanece en la **Intel Iris Pro 5200** (`force_igd=1` + `mbp115-ddi4`), mientras la **AMD R9 M370X** duerme en `D3cold` (`0W`) y despierta en vivo sin reiniciar para monitores externos (Thunderbolt 2 / MiniDP / HDMI), `gpu-run` y `DRI_PRIME`.
>
> **Aviso legal (`GPL-2.0-only`, AS-IS):** Probado **únicamente** en un `MacBookPro11,5` físico (**Intel Core i7-4870HQ**, `Linux 7.4.0-3-cachyos`, GNOME Shell `51.2` Wayland; la variante BTO **Core i7-4980HQ** comparte exactamente la misma placa base, Iris Pro 5200, R9 M370X y `gmux` v4.0.20). Mantén siempre un kernel de respaldo en el gestor de arranque. Ver [`DISCLAIMER.md`](DISCLAIMER.md).

---

## Resultados medidos (`MacBookPro11,5`, `v2.0.0`)

| Métrica | Antes (`apple-gmux` stock + `mbpfan`) | Después (`v2.0.0`: `apple-gmux-mbp115` + `mbp-fan-ctl`) |
| --- | --- | --- |
| Enlace PCIe Gen 3 x8 listo (`01:00.0` + `01:00.1`) | Carrera (~6 ms GPE) | **`53–54 ms`** (`gpu=0x68211002 aud=0xaab01002`) |
| Estado en reposo con GNOME 51 Wayland abriendo `card2` | Atascada en `D0` (~8–12W) o `OFF` rompía monitores | **`D3cold` (`0W`, `DynOff`)** — `5004/5000 ms` sin despertares |
| Conexión Thunderbolt 2 / MiniDP desde `0W` (`D3cold`) | Pantalla negra / sin auto-despertar | **`~1.5–2 s`** auto-despertar → `2560×1440 @ 164.96 Hz` (DP 1.2) |
| Desconexión Thunderbolt 2 / MiniDP → vuelta a `0W` | Atascada en `D0` (fuga `pm_runtime` / `DPMS=On`) | **`~4–5 s`** a `D3cold` (`0W`) limpio, sin rebotes |
| `gpu-run glxinfo -B` desde `0W` (cero `pkexec`) | Bloqueo `atombios` / `Cannot create addrlib` | **`1.19 s`** → `R9 M370X (2048MB, OpenGL 4.6 ACO)` → `0W` en `5.0 s` |
| Arranque e inicio de sesión GDM (`plymouth` + `card2`) | Pausa de `10.3 s` + `card2: InvalidArgs` | **`10.07 s`** arranque total (`3.26 s` Plymouth), **0 `InvalidArgs`** |
| Frecuencia de CPU con AMD activa | Limitada a **`800 MHz`** (SMC `BD_PROCHOT`, iGPU `200 MHz`) | **`3700 MHz`** turbo (`PROCHOT_NOW=0`), silencioso `2160/2000 RPM` en Intel |
| S3 `deep` (`Auto/Off`, `AMD/On` y tapa cerrada) | `CORBRP=65535`, `ring gfx -110`, calentamiento con TB2 | **0 errores**, S3 frío (`PEG1`/`PEG0` desactivados) |

---

## Errores exactos solucionados (índice de búsqueda)

- `Unable to change power state from D3cold to D0, device inaccessible` / `D3hot to D0`
- `[drm:atom_op_jump [amdgpu]] *ERROR* atombios stuck in loop for more than 20secs aborting`
- `amdgpu asic init failed` / `ring gfx test failed (-110)` / `GPU Recovery Failed: -110`
- `MESA: error: amdgpu: Cannot create addrlib.`
- `ring sdma1 timeout` / `ASIC reset failed -22`
- `snd_hda_intel 0000:01:00.1: CORB reset timeout#2, CORBRP = 65535`
- `Cache Line Size: 1020 bytes` / `MaxPayload 16384 bytes` en `01:00.1` tras S3
- `Failed to open gpu '/dev/dri/card2': Invalid argument` (monitor externo negro)
- La AMD no entra en `D3cold` (`amdgpu_pmops_runtime_checks` `-EBUSY`, fuga en `amdgpu_display_crtc_set_config`, `SOUND_POWER_SAVE_ON_PRF=0`, bucle de despertar por `current_link_speed`)
- Lag extremo / CPU clavada en `800 MHz` (`798 MHz`) e iGPU en `200 MHz` con AMD activa (**Apple SMC `BD_PROCHOT`**)
- Calentamiento del MacBook en suspensión con tapa cerrada y monitor Thunderbolt (`PEG1` wakeup)
- `MODE_CLOCK_HIGH` (pantalla interna negra `2880x1800@60Hz` en Intel `i915` — corregido por `mbp115-ddi4`)

> [!CAUTION]
> - **NUNCA hagas `unbind` de `snd_hda_intel` (`0000:01:00.1`) mientras la dGPU esté en `D3cold` / `0xffffffff`:** bloquea el apagado/reinicio en estado `D` ininterrumpible.
> - **NUNCA leas `0000:01:00.0/current_link_speed` cuando `runtime_status != active`:** el kernel despierta inmediatamente la GPU desde `D3cold`.

---

## Inicio rápido (`MacBookPro11,5`)

```bash
# 1. Medición segura (sin tocar controladores)
sudo bash tools/probe-gmux-power.sh --report --power-off-after

# 2. Opcional: corregir pantalla negra en Intel (MODE_CLOCK_HIGH)
sudo bash tools/install-ddi4-dkms.sh

# 3. Instalar DKMS apple-gmux-mbp115 v2.0 (actualiza v1.0 automáticamente; mantén kernel de respaldo)
sudo bash tools/install-gmux-dkms.sh

# 4. Instalar suite de conmutación + hook S3 + ventiladores GPU/VRM + extensión GNOME 50/51
sudo bash gpu-switcher/install.sh --with-sleep-hook --with-fan-ctl

# Reinicia (o cierra e inicia sesión en GNOME Wayland) y activa:
gnome-extensions enable gpu-switcher@mbp115-live-gpu
```

**Ajustes recomendados complementarios:**
- **TLP:** configura `SOUND_POWER_SAVE_ON_PRF=1` y `RUNTIME_PM_DENYLIST="01:00.0 01:00.1"` en `/etc/tlp.d/` para que el audio `01:00.1` no impida `D3cold` al estar enchufado.
- **Evitar calentamiento con tapa cerrada y Thunderbolt:** desactiva `PEG1`, `PEG0`, `RP03`, `RP04`, `XHC1` y `ARPT` en `/proc/acpi/wakeup` (manteniendo `LID0` y `EC`), y permite el modo clamshell solo con monitor externo **y** cargador conectados.
- **Monitores de alta frecuencia:** Thunderbolt 2 / MiniDP en la R9 M370X es DisplayPort 1.2 (HBR2, límite `720.00 MHz` / `17.28 Gbps`), soportando `2560×1440 @ 165 Hz` (`699.5 MHz`) de forma nativa; `180 Hz` (`720.2 MHz`) excede DP 1.2.

Consulta la documentación técnica completa en inglés [`README.md`](README.md), los parches (`patches/0001`–`0003`), las guías de contribución [`CONTRIBUTING.md`](CONTRIBUTING.md) y la Skill para agentes de IA [`skills/macbook-gpu-port/SKILL.md`](skills/macbook-gpu-port/SKILL.md).
