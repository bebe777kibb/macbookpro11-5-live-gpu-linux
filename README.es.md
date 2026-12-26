# Conmutación de GPU en vivo, auto-despertar Thunderbolt y arreglos S3/térmicos en `MacBookPro11,5` bajo Linux (MacBook Pro 15" Mid 2015)

[English](README.md) · [Русский](README.ru.md) · [中文](README.zh-CN.md) · **Español**

**Conmutación híbrida estilo macOS sin reiniciar (`D3cold 0W ↔ D0 activo`), despertar automático al conectar monitores externos por Thunderbolt 2 / MiniDP / HDMI, suspensión profunda S3 limpia y corrección del estrangulamiento térmico SMC `BD_PROCHOT` en MacBook Pro (Retina, 15-inch, Mid 2015, `A1398`, `MacBookPro11,5`: Intel Iris Pro 5200 + AMD Radeon R9 M370X 2GB / Venus XT) bajo Linux (Arch Linux, CachyOS, Omarchy, Fedora, Ubuntu).**

### Novedades en `v2.1.0`
- **Despertar Thunderbolt 2 / MiniDP en menos de 1 segundo (`0.92 s` desde `0W` `D3cold`) y arranque de `amdgpu` 6.2× más rápido (`0.19 s`):**
  - **Eliminada la espera oculta de ~540 ms en `card2-eDP-2` (`disable_muxed_edp=1`):** mientras el panel Retina interno está en Intel (`force_igd=1`), silencia el sondeo HPD/DRM del `eDP-2` inactivo de la AMD (`polled=0`, `DRM_FORCE_OFF`; se restaura automáticamente al cambiar a AMD), eliminando el bucle de `300 ms` `mdelay(1)` + `~240 ms` de timeout AUX en cada despertar y sondeo del compositor.
  - **Omisión segura de códecs heredados `UVD`/`VCE` (`skip_dgpu_codecs=1`, sin taint ni cambios en GRUB):** `kprobe` temporal en `amdgpu_device_ip_block_add` (desactivado al cargar `amdgpu`, con triple protección DMI + tarea PCI exacta + `copy_from_kernel_nofault()` verificando versión y nombre `"uvd_v3_1"`/`"vce_v1_0"`), ahorrando `~660 ms` en cada despertar y eliminando los avisos `VCE busy` (reversible con `apple_gmux.skip_dgpu_codecs=0`; Intel `i965` gestiona VA-API).
  - **Ruta HPD sin colisiones + autosuspensión de `2000 ms`:** elimina el `msleep(150)` innecesario, evita la contención de `mode_config.mutex` entre `gmux_dpms_sanitize` y `gmux_hotplug_work_fn`, ajusta PCIe ready a `46–51 ms` y reduce el apagado en ~1 s sin rebotes.
- **Notificación nativa del sistema al conectar un monitor en modo Solo Intel (`mbp-gpu-sync` + `probe_displays`):** Muestra una notificación nativa (`org.freedesktop.Notifications` en **ES / EN / RU / ZH**) con **`Cambiar a Auto y activar`** (un solo `pkexec` atómico → **`0.98 s`** hasta imagen) e **`Ignorar`** (máquina de estados plug/unplug sin duplicados al desconectar).
- **Corrección de conector zombi al cambiar rápido entre `DP-3 ↔ DP-4`:** `gmux_dpms_sanitize_work_fn` comprueba el CRTC activo en lugar de solo `!conn->encoder`, asegurando el regreso a `D3cold` (`0W`).

<details>
<summary>Anteriormente en <code>v2.0.0</code> (Base)</summary>

- `AMDGPU_RUNPM_PX` nativo (`D3cold 0W`) sin recompilar `amdgpu.ko`, auto-despertar HPD, `gpu-run` sin `pkexec`, gracia GDM, guardia autoadaptable para la fuga en `amdgpu_display_crtc_set_config()` y ventiladores GPU + VRM + CPU (`mbp-fan-ctl`, solución SMC `BD_PROCHOT`).

</details>

> **Alcance:** El panel interno Retina eDP permanece en la **Intel Iris Pro 5200** (`force_igd=1` + `mbp115-ddi4`), mientras la **AMD R9 M370X** duerme en `D3cold` (`0W`) y despierta en vivo sin reiniciar para monitores externos (Thunderbolt 2 / MiniDP / HDMI), `gpu-run` y `DRI_PRIME`.
>
> **Aviso legal (`GPL-2.0-only`, AS-IS):** Probado **únicamente** en un `MacBookPro11,5` físico (**Intel Core i7-4870HQ**, `Linux 7.4.0-3-cachyos`, GNOME Shell `51.2` Wayland; la variante BTO **Core i7-4980HQ** comparte exactamente la misma placa base, Iris Pro 5200, R9 M370X y `gmux` v4.0.20). Mantén siempre un kernel de respaldo en el gestor de arranque. Ver [`DISCLAIMER.md`](DISCLAIMER.md).

---

## Resultados medidos (`MacBookPro11,5`, `v2.1.0`)

### Comparativa de aceleración (`v2.0.0 → v2.1.0`, `journalctl -o short-precise`)

| Escenario | `v2.0.0` | `v2.1.0` | Mejora |
| --- | --- | --- | --- |
| Inicialización de `amdgpu` al arrancar | `1.18 s` | **`0.19 s`** | **6.2× más rápido** |
| Conexión Thunderbolt 2 / MiniDP desde `0W` (`Auto` → Mutter GBM) | `~3.0 s` | **`0.92 s`** (`0.77 s` HPD kernel) | **3× más rápido** |
| Botón **`Cambiar a Auto y activar`** (Solo Intel) → Mutter GBM | `3.21 s` *(dos `pkexec`)* | **`0.98 s`** *(1 clic, 1 `pkexec`)* | **3.3× más rápido** |
| Detección de desconexión en el kernel (`gmux-hotplug`) | `589 ms` | **`31–75 ms`** | **8–19× más rápido** |
| Retorno a `D3cold` (`0W`) tras apagar CRTC / `gpu-run` | `~3.6–5.0 s` | **`2.0–2.6 s`** | **~1.5–2× más rápido** |
| `gpu-run glxinfo -B` en frío desde `0W` (cero `pkexec`) | `1.19–1.34 s` | **`0.87 s`** (`46–51 ms` PCI listo) | **~1.4–1.5× más rápido** |
| Cambio rápido `DP-3 ↔ DP-4` → retorno a `0W` | Podía quedar en `D0` (`dpms=On`) | **`D3cold` (`0W`) en `2.63 s`** | **Corregido** |
| Avisos `VCE busy` al despertar | Presentes | **0** *(anular: `skip_dgpu_codecs=0`)* | **Eliminado** |
| Suspensión nocturna S3 `deep` (`6.5 h` reales) | 0 errores | **`−0.47%` batería (`~0.07%/h`), 0 despertares** | **Verificado** |

| Comparativa global | Antes (`apple-gmux` stock + `mbpfan`) | Después (`v2.1.0`: `apple-gmux-mbp115` + `mbp-fan-ctl`) |
| --- | --- | --- |
| Enlace PCIe Gen 3 x8 listo (`01:00.0` + `01:00.1`) | Carrera (~6 ms GPE) | **`46–51 ms`** (`gpu=0x68211002 aud=0xaab01002`) |
| Estado en reposo con GNOME 51 Wayland abriendo `card2` | Atascada en `D0` (~8–12W) o `OFF` rompía monitores | **`D3cold` (`0W`, `DynOff`)** — `5004/5000 ms` sin despertares |
| Frecuencia de CPU con AMD activa | Limitada a **`800 MHz`** (SMC `BD_PROCHOT`, iGPU `200 MHz`) | **`3700 MHz`** turbo (`PROCHOT_NOW=0`), silencioso `2160/2000 RPM` en Intel |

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

# 3. Instalar DKMS apple-gmux-mbp115 v2.1 (actualiza v2.0/v1.0 automáticamente; mantén kernel de respaldo)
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
