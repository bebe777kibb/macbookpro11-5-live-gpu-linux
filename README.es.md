# Conmutación de GPU en vivo, auto-despertar Thunderbolt y arreglos S3/térmicos en `MacBookPro11,5` bajo Linux (MacBook Pro 15" Mid 2015)

[English](README.md) · [Русский](README.ru.md) · [中文](README.zh-CN.md) · **Español**

**Conmutación híbrida estilo macOS sin reiniciar (`D3cold 0W ↔ D0 activo`), despertar automático al conectar monitores externos por Thunderbolt 2 / MiniDP / HDMI, suspensión profunda S3 limpia y corrección del estrangulamiento térmico SMC `BD_PROCHOT` en MacBook Pro (Retina, 15-inch, Mid 2015, `A1398`, `MacBookPro11,5`: Intel Iris Pro 5200 + AMD Radeon R9 M370X 2GB / Venus XT) bajo Linux (Arch Linux, CachyOS, Omarchy, Fedora, Ubuntu).**

### Novedades en `v2.1.1`
- **Guardia sin condiciones de carrera para el contador `pm_runtime` en `amdgpu_display_crtc_set_config()` (`apple-gmux-mbp115` `2.1.1`):**
  - **Causa corregida:** en `v2.0.0–v2.1.0`, el `kretprobe` comparaba `usage_count` a lo largo de toda la llamada `amdgpu_display_crtc_set_config()` (`~150 ms`). Si otra aplicación OpenGL/3D en la AMD liberaba un ioctl en mitad de la desconexión del monitor, `cnt_after < cnt_before` producía un falso negativo y filtraba la referencia de pantalla, dejando la AMD atrapada en `D0` hasta reiniciar incluso tras cerrar todas las apps o pasar a Solo Intel.
  - **Solución:** se añade un `kretprobe` ligero en `drm_crtc_helper_set_config()` que mide `post_cnt` justo al volver del helper (`~150 ms → ~150 ns`), más el cierre fijo `gmux_disp_leak_confirmed` para el `amdgpu.ko` cargado (ventana de carrera `0 ns` en desconexiones posteriores; sigue siendo no-op en futuros kernels corregidos) y protección si `pm_runtime_get_sync() < 0` falla antes del helper.
  - **También verificado en 4K@60Hz (`LG HDR 4K`, `DP-4`):** **`0.75–0.88 s`** desde `0W` hasta Mutter GBM, detección de desconexión en `74–75 ms`, retorno limpio a `D3cold` (`0W`) en `2.7–2.9 s`.

<details>
<summary>Anteriormente en <code>v2.1.0</code> (Despertar sub-1s y notificación nativa en Solo Intel)</summary>

- **Despertar Thunderbolt 2 / MiniDP en menos de 1 segundo (`0.92 s` desde `0W` `D3cold`) y arranque de `amdgpu` 6.2× más rápido (`0.19 s`):** `disable_muxed_edp=1` elimina ~540 ms en `eDP-2`; `skip_dgpu_codecs=1` omite `UVD`/`VCE` de forma segura (sin taint, ahorra ~660 ms, elimina `VCE busy`); ruta HPD sin colisiones + autosuspensión `2000 ms`; notificación nativa del sistema en modo Solo Intel (1 clic `0.98 s`); corrección de conector zombi al cambiar `DP-3 ↔ DP-4`.

</details>

<details>
<summary>Anteriormente en <code>v2.0.0</code> (Base)</summary>

- `AMDGPU_RUNPM_PX` nativo (`D3cold 0W`) sin recompilar `amdgpu.ko`, auto-despertar HPD, `gpu-run` sin `pkexec`, gracia GDM, guardia autoadaptable para la fuga en `amdgpu_display_crtc_set_config()` y ventiladores GPU + VRM + CPU (`mbp-fan-ctl`, solución SMC `BD_PROCHOT`).

</details>

> **Alcance:** El panel interno Retina eDP permanece en la **Intel Iris Pro 5200** (`force_igd=1` + `mbp115-ddi4`), mientras la **AMD R9 M370X** duerme en `D3cold` (`0W`) y despierta en vivo sin reiniciar para monitores externos (Thunderbolt 2 / MiniDP / HDMI), `gpu-run` y `DRI_PRIME`.
>
> **Aviso legal (`GPL-2.0-only`, AS-IS):** Probado **únicamente** en un `MacBookPro11,5` físico (**Intel Core i7-4870HQ**, `Linux 7.4.0-3-cachyos`, GNOME Shell `51.2` Wayland; la variante BTO **Core i7-4980HQ** comparte exactamente la misma placa base, Iris Pro 5200, R9 M370X y `gmux` v4.0.20). Mantén siempre un kernel de respaldo en el gestor de arranque. Ver [`DISCLAIMER.md`](DISCLAIMER.md).

---

## Resultados medidos (`MacBookPro11,5`, `v2.1.1`)

### Comparativa de aceleración (`v2.0.0 → v2.1.1`, `journalctl -o short-precise`)

| Escenario | `v2.0.0` | `v2.1.1` | Mejora |
| --- | --- | --- | --- |
| Inicialización de `amdgpu` al arrancar | `1.18 s` | **`0.19 s`** | **6.2× más rápido** |
| Conexión Thunderbolt 2 / MiniDP desde `0W` (`Auto` → Mutter GBM) | `~3.0 s` | **`0.75–0.92 s`** (`0.65–0.77 s` HPD kernel) | **3× más rápido** |
| Botón **`Cambiar a Auto y activar`** (Solo Intel) → Mutter GBM | `3.21 s` *(dos `pkexec`)* | **`0.98 s`** *(1 clic, 1 `pkexec`)* | **3.3× más rápido** |
| Detección de desconexión en el kernel (`gmux-hotplug`) | `589 ms` | **`31–75 ms`** | **8–19× más rápido** |
| Retorno a `D3cold` (`0W`) tras apagar CRTC / `gpu-run` | `~3.6–5.0 s` | **`2.0–2.8 s`** | **~1.5–2× más rápido** |
| `gpu-run glxinfo -B` en frío desde `0W` (cero `pkexec`) | `1.19–1.34 s` | **`0.87 s`** (`46–51 ms` PCI listo) | **~1.4–1.5× más rápido** |
| Cambio `DP-3 ↔ DP-4` o desconexión bajo carga 3D en AMD | Podía filtrar PM ref / quedar en `D0` | **`D3cold` (`0W`) fiable (ventana de carrera `0 ns`)** | **Corregido** |
| Avisos `VCE busy` al despertar | Presentes | **0** *(anular: `skip_dgpu_codecs=0`)* | **Eliminado** |
| Suspensión nocturna S3 `deep` (`6.5 h` reales) | 0 errores | **`−0.47%` batería (`~0.07%/h`), 0 despertares** | **Verificado** |

| Comparativa global | Antes (`apple-gmux` stock + `mbpfan`) | Después (`v2.1.1`: `apple-gmux-mbp115` + `mbp-fan-ctl`) |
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

# 3. Instalar DKMS apple-gmux-mbp115 v2.1.1 (actualiza v2.1/v2.0/v1.0 automáticamente; mantén kernel de respaldo)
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
