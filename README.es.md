# Conmutación de GPU en vivo sin reiniciar y arreglo S3 en MacBookPro11,5 (MacBook Pro 15" Mid 2015) en Linux

[English](README.md) · [Русский](README.ru.md) · [中文](README.zh-CN.md) · **Español**

**Conmutación dinámica estilo macOS de GPU discreta sin reiniciar (`0W ↔ ON`), suspensión profunda S3 limpia y offload PRIME en MacBook Pro (Retina, 15-inch, Mid 2015, `A1398`, `MacBookPro11,5`: Intel Iris Pro 5200 + AMD Radeon R9 M370X 2GB / Venus XT) bajo Linux (Arch Linux, CachyOS, Omarchy, Fedora, Ubuntu — alternativa sin reinicio a `0xbb/gpu-switch` / `dgpu-off`).**

Durante años, la comunidad Linux asumió que tras ejecutar `echo OFF > /sys/kernel/debug/vgaswitcheroo/switch` en un `MacBookPro11,5` era imposible volver a despertar la AMD R9 M370X sin reiniciar, y que tras la suspensión profunda S3 el primer renderizado 3D bloqueaba el controlador. Este repositorio documenta las **tres causas raíz medidas**, incluye el **parche/DKMS `apple-gmux` protegido por DMI** (`+226` líneas, con restauración de estado PCI tras S3), el módulo **`mbp115-ddi4`** contra pantalla negra, una **sonda segura de tiempos** para otros MacBook Pro, la **suite portátil + extensión GNOME 50/51** y una **Skill instalable para agentes de IA**.

> **Alcance:** El panel interno Retina eDP permanece en la **Intel Iris Pro 5200** (`force_igd=1` + `mbp115-ddi4`), mientras la **AMD R9 M370X** se enciende y apaga en caliente (`0W ↔ ON` sin reiniciar) para `gpu-run`, `DRI_PRIME` y monitores externos.
>
> **Aviso legal (`GPL-2.0-only`, AS-IS):** Probado **únicamente** en un `MacBookPro11,5` físico (**Intel Core i7-4870HQ**, `Linux 7.4.0-3-cachyos`, GNOME Shell `51.2` Wayland; la variante BTO **Core i7-4980HQ** comparte exactamente la misma placa base, Iris Pro 5200, R9 M370X y `gmux` v4.0.20). Mantén siempre un kernel de respaldo en tu gestor de arranque. Ver [`DISCLAIMER.md`](DISCLAIMER.md).

---

## Resultados medidos (`MacBookPro11,5`)

| Métrica | Antes (`apple-gmux` stock) | Después (`apple-gmux-mbp115`) |
| --- | --- | --- |
| Enlace PCIe Gen 3 x8 listo (`01:00.0` + `01:00.1`) | Condición de carrera (~6 ms GPE) | **`53 ms`** (`gpu=0x68211002 aud=0xaab01002`) |
| Encendido completo `OFF → ON` (GART + UVD + VCE + OpenGL 4.6 ACO) | Bloqueo `atombios` de 20 s → fallo | **`~1.36 s`** (sin reiniciar) |
| Apagado completo `ON → OFF` (`discrete → auto`, `0W`) | Se rompe al volver a encender | **`~0.76 s`** (inmediato) |
| S3 `deep` en `Auto` (`Off`) → despertar → activar AMD → `glxinfo -B` | `CORBRP = 65535`, `BAR0 = 0xffffc004`, `ring gfx timeout` | **0 errores, OpenGL 4.6 ACO `2048MB`** |
| S3 `deep` en `AMD` (`ON`, con `pre-suspend`) → despertar → `glxinfo -B` | `ring gfx test failed (-110)` / `GPU Recovery Failed: -110` | **0 errores, OpenGL 4.6 ACO `2048MB`** (`IRQ 68: 147 → 204`) |
| `refresh` local del demonio (0 llamadas a `pkexec`) | — | **`0.69–0.98 ms`** |

---

## Errores exactos solucionados (índice de búsqueda)

- `Unable to change power state from D3cold to D0, device inaccessible`
- `Unable to change power state from D3hot to D0, device inaccessible`
- `[drm:atom_op_jump [amdgpu]] *ERROR* atombios stuck in loop for more than 20secs aborting`
- `amdgpu asic init failed` / `ring gfx test failed (-110)`
- `MESA: error: amdgpu: Cannot create addrlib.`
- `ring sdma1 timeout` / `ASIC reset failed -22`
- `snd_hda_intel 0000:01:00.1: CORB reset timeout#2, CORBRP = 65535`
- `Cache Line Size: 1020 bytes` / `MaxPayload 16384 bytes` en `01:00.1` tras S3
- `Failed to open gpu '/dev/dri/card2'`
- `MODE_CLOCK_HIGH` (pantalla negra `2880x1800@60Hz` en Intel `i915` — corregido por `mbp115-ddi4`)

---

## Las tres causas raíz

1. **Carrera de encendido PCIe:** `apple-gmux.c` retorna tras ~6 ms (GPE), antes de que la R9 M370X y su audio HDMI aparezcan en PCIe Gen 3 (**39–55 ms**).
2. **Doble escritura `0x01`:** Escribir `0x01` en el puerto `0x50` cuando la dGPU ya está encendida (`0x03`) vuelve a cortar la alimentación (`0xffffffff`).
3. **Corrupción PCI `0xffffffff` en el audio `01:00.1` durante S3:** Al suspender con la dGPU apagada, `pci_pm_suspend_noirq()` guarda basura `0xffffffff` en `01:00.1` (`BAR0=0xffffc004`, `CLS=0xff`, `MaxPayload=16384`, `ExtSynch+`), causando `CORBRP = 65535`, `FatalErr+`/`UnsupReq+` y `amdgpu ring gfx timeout` tras despertar. `apple-gmux-mbp115` guarda un `pci_saved_state` limpio antes del primer apagado y lo restaura automáticamente tras S3 antes de que `amdgpu` y `snd_hda_intel` accedan al hardware.

> [!CAUTION]
> **NUNCA hagas `unbind` de `snd_hda_intel` (`0000:01:00.1`) mientras la dGPU esté en `D3cold` / `0xffffffff`:** `azx_remove()` entra en estado `D` ininterrumpible y bloquea el reinicio/apagado.

---

## Inicio rápido (`MacBookPro11,5`)

```bash
# 1. Medición segura (sin tocar controladores)
sudo bash tools/probe-gmux-power.sh --report --power-off-after

# 2. Opcional: corregir pantalla negra en Intel (MODE_CLOCK_HIGH)
sudo bash tools/install-ddi4-dkms.sh

# 3. Instalar DKMS apple-gmux-mbp115 (conserva un kernel de respaldo)
sudo bash tools/install-gmux-dkms.sh

# 4. Opcional: suite de conmutación + hook S3 + extensión GNOME 50/51
sudo bash gpu-switcher/install.sh --with-sleep-hook
# En GNOME Wayland, cierra e inicia sesión una vez y activa:
gnome-extensions enable gpu-switcher@mbp115-live-gpu
```

Consulta la documentación principal en inglés [`README.md`](README.md), las guías de contribución [`CONTRIBUTING.md`](CONTRIBUTING.md) y la Skill para agentes de IA [`skills/macbook-gpu-port/SKILL.md`](skills/macbook-gpu-port/SKILL.md).
