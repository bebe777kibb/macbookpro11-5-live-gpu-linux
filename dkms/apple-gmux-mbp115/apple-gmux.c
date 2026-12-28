// SPDX-License-Identifier: GPL-2.0-only
/*
 *  Gmux driver for Apple laptops
 *
 *  Copyright (C) Canonical Ltd. <seth.forshee@canonical.com>
 *  Copyright (C) 2010-2012 Andreas Heider <andreas@meetr.de>
 *  Copyright (C) 2015 Lukas Wunner <lukas@wunner.de>
 *  Copyright (C) 2023 Orlando Chamberlain <orlandoch.dev@gmail.com>
 */

#define pr_fmt(fmt) KBUILD_MODNAME ": " fmt

#include <linux/module.h>
#include <linux/kernel.h>
#include <linux/init.h>
#include <linux/backlight.h>
#include <linux/acpi.h>
#include <linux/pnp.h>
#include <linux/apple-gmux.h>
#include <linux/slab.h>
#include <linux/delay.h>
#include <linux/pci.h>
#include <linux/pm_runtime.h>
#include <linux/kprobes.h>
#include <linux/workqueue.h>
#include <linux/dmi.h>
#include <linux/uaccess.h>
#include <linux/version.h>
#include <linux/vga_switcheroo.h>
#include <linux/vgaarb.h>
#include <linux/debugfs.h>
#include <drm/drm_connector.h>
#include <drm/drm_crtc.h>
#include <drm/drm_device.h>
#include <drm/drm_drv.h>
#include <drm/drm_encoder.h>
#include <drm/drm_mode_object.h>
#include <drm/drm_modeset_lock.h>
#include <drm/drm_probe_helper.h>
#include <acpi/video.h>
#include <asm/io.h>

/**
 * DOC: Overview
 *
 * gmux is a microcontroller built into the MacBook Pro to support dual GPUs:
 * A `Lattice XP2`_ on pre-retinas, a `Renesas R4F2113`_ on pre-T2 retinas.
 *
 * On T2 Macbooks, the gmux is part of the T2 Coprocessor's SMC. The SMC has
 * an I2C connection to a `NXP PCAL6524` GPIO expander, which enables/disables
 * the voltage regulators of the discrete GPU, drives the display panel power,
 * and has a GPIO to switch the eDP mux. The Intel CPU can interact with
 * gmux through MMIO, similar to how the main SMC interface is controlled.
 *
 * (The MacPro6,1 2013 also has a gmux, however it is unclear why since it has
 * dual GPUs but no built-in display.)
 *
 * gmux is connected to the LPC bus of the southbridge. Its I/O ports are
 * accessed differently depending on the microcontroller: Driver functions
 * to access a pre-retina gmux are infixed ``_pio_``, those for a pre-T2
 * retina gmux are infixed ``_index_``, and those on T2 Macs are infixed
 * with ``_mmio_``.
 *
 * .. _Lattice XP2:
 *     http://www.latticesemi.com/en/Products/FPGAandCPLD/LatticeXP2.aspx
 * .. _Renesas R4F2113:
 *     http://www.renesas.com/products/mpumcu/h8s/h8s2100/h8s2113/index.jsp
 * .. _NXP PCAL6524:
 *     https://www.nxp.com/docs/en/data-sheet/PCAL6524.pdf
 */

struct apple_gmux_config;

struct apple_gmux_data {
	struct pnp_dev *pnp;
	u8 __iomem *iomem_base;
	unsigned long iostart;
	unsigned long iolen;
	const struct apple_gmux_config *config;
	struct mutex index_lock;

	struct backlight_device *bdev;

	/* switcheroo data */
	acpi_handle dhandle;
	int gpe;
	bool external_switchable;
	enum vga_switcheroo_client_id switch_state_display;
	enum vga_switcheroo_client_id switch_state_ddc;
	enum vga_switcheroo_client_id switch_state_external;
	enum vga_switcheroo_state power_state;
	struct completion powerchange_done;

	/* dGPU PCI state cache across S3 suspend/resume */
	struct pci_saved_state *dgpu_saved_state;
	struct pci_saved_state *aud_saved_state;
	bool s3_resumed;

	/* External display hotplug wake (DynOff -> DynPwr) */
	struct work_struct hotplug_work;
	struct work_struct power_uevent_work;
	atomic_t in_power_switch;
	atomic_t force_probe;
	atomic_t hotplug_in_progress;
	unsigned long last_power_change_jiffies;
	u8 last_hotplug_status;

	/* debugfs data */
	u8 selected_port;
	struct dentry *debug_dentry;
};

static struct apple_gmux_data *apple_gmux_data;

static bool force_igd;
module_param(force_igd, bool, 0444);
MODULE_PARM_DESC(force_igd, "Switch gpu to igd on module load. Make sure that you have apple-set-os set up and the iGPU is in `lspci -s 00:02.0`. (default: false) (bool)");

static bool runpm_px = true;
module_param(runpm_px, bool, 0444);
MODULE_PARM_DESC(runpm_px, "Enable native amdgpu vga_switcheroo runtime PM (DynOff/DynPwr) on quirked MacBook Pros without recompiling amdgpu (default: true)");

static bool hotplug_wake = true;
module_param(hotplug_wake, bool, 0644);
MODULE_PARM_DESC(hotplug_wake, "Wake runtime-suspended dGPU automatically on gmux external display hotplug interrupt (default: true)");

static int runpm_autosuspend_ms = 2000;
module_param(runpm_autosuspend_ms, int, 0644);
MODULE_PARM_DESC(runpm_autosuspend_ms, "Runtime PM autosuspend delay in ms applied to quirked dGPU on amdgpu load/resume (-1 keeps driver default 5000 ms; default: 2000)");

static bool disable_muxed_edp = true;
module_param(disable_muxed_edp, bool, 0644);
MODULE_PARM_DESC(disable_muxed_edp, "Disable DRM HPD/connector probing on the quirked dGPU's inactive eDP connector while the internal panel is muxed to iGPU, avoiding ~540 ms panel-power spin-waits per wake (default: true)");

static bool skip_dgpu_codecs = true;
module_param(skip_dgpu_codecs, bool, 0444);
MODULE_PARM_DESC(skip_dgpu_codecs, "Skip legacy uvd_v3_1/vce_v1_0 codec IP blocks on quirked MacBook Pro dGPU (iGPU handles VA-API; saves ~660 ms per wake and prevents VCE busy warnings; set 0 to re-enable AMD VA-API; default: true)");

static bool si_dpm_fix_dc_mclk = true;
module_param(si_dpm_fix_dc_mclk, bool, 0644);
MODULE_PARM_DESC(si_dpm_fix_dc_mclk, "Prevent si_dpm from clamping MCLK/vddci to max_clock_voltage_on_dc (305 MHz / 875 mV) while displays are active on MacBookPro11,5, eliminating AC/DC flicker on crtc-1 (default: true)");

static bool si_dpm_fix_dc_sclk;
module_param(si_dpm_fix_dc_sclk, bool, 0644);
MODULE_PARM_DESC(si_dpm_fix_dc_sclk, "Also keep SCLK uncapped across AC/DC transitions while displays are active on MacBookPro11,5 (default: false)");

static bool si_dpm_s3_ac_resync = true;
module_param(si_dpm_s3_ac_resync, bool, 0644);
MODULE_PARM_DESC(si_dpm_s3_ac_resync, "Resync amdgpu AC/DC DPM state via amdgpu_pm_acpi_event_handler() after S3 resume on MacBookPro11,5, preventing post-S3 305/305 MHz lockup (default: true)");

struct apple_gmux_config {
	u8 (*read8)(struct apple_gmux_data *gmux_data, int port);
	void (*write8)(struct apple_gmux_data *gmux_data, int port, u8 val);
	u32 (*read32)(struct apple_gmux_data *gmux_data, int port);
	void (*write32)(struct apple_gmux_data *gmux_data, int port, u32 val);
	const struct vga_switcheroo_handler *gmux_handler;
	enum vga_switcheroo_handler_flags_t handler_flags;
	unsigned long resource_type;
	bool read_version_as_u32;
	char *name;
};

#define GMUX_INTERRUPT_ENABLE		0xff
#define GMUX_INTERRUPT_DISABLE		0x00

#define GMUX_INTERRUPT_STATUS_ACTIVE	0
#define GMUX_INTERRUPT_STATUS_DISPLAY	(1 << 0)
#define GMUX_INTERRUPT_STATUS_POWER	(1 << 2)
#define GMUX_INTERRUPT_STATUS_HOTPLUG	(1 << 3)

#define GMUX_BRIGHTNESS_MASK		0x00ffffff
#define GMUX_MAX_BRIGHTNESS		GMUX_BRIGHTNESS_MASK

# define MMIO_GMUX_MAX_BRIGHTNESS	0xffff

static u8 gmux_pio_read8(struct apple_gmux_data *gmux_data, int port)
{
	return inb(gmux_data->iostart + port);
}

static void gmux_pio_write8(struct apple_gmux_data *gmux_data, int port,
			       u8 val)
{
	outb(val, gmux_data->iostart + port);
}

static u32 gmux_pio_read32(struct apple_gmux_data *gmux_data, int port)
{
	return inl(gmux_data->iostart + port);
}

static void gmux_pio_write32(struct apple_gmux_data *gmux_data, int port,
			     u32 val)
{
	int i;
	u8 tmpval;

	for (i = 0; i < 4; i++) {
		tmpval = (val >> (i * 8)) & 0xff;
		outb(tmpval, gmux_data->iostart + port + i);
	}
}

static int gmux_index_wait_ready(struct apple_gmux_data *gmux_data)
{
	int i = 200;
	u8 gwr = inb(gmux_data->iostart + GMUX_PORT_WRITE);

	while (i && (gwr & 0x01)) {
		inb(gmux_data->iostart + GMUX_PORT_READ);
		gwr = inb(gmux_data->iostart + GMUX_PORT_WRITE);
		udelay(100);
		i--;
	}

	return !!i;
}

static int gmux_index_wait_complete(struct apple_gmux_data *gmux_data)
{
	int i = 200;
	u8 gwr = inb(gmux_data->iostart + GMUX_PORT_WRITE);

	while (i && !(gwr & 0x01)) {
		gwr = inb(gmux_data->iostart + GMUX_PORT_WRITE);
		udelay(100);
		i--;
	}

	if (gwr & 0x01)
		inb(gmux_data->iostart + GMUX_PORT_READ);

	return !!i;
}

static u8 gmux_index_read8(struct apple_gmux_data *gmux_data, int port)
{
	u8 val;

	mutex_lock(&gmux_data->index_lock);
	gmux_index_wait_ready(gmux_data);
	outb((port & 0xff), gmux_data->iostart + GMUX_PORT_READ);
	gmux_index_wait_complete(gmux_data);
	val = inb(gmux_data->iostart + GMUX_PORT_VALUE);
	mutex_unlock(&gmux_data->index_lock);

	return val;
}

static void gmux_index_write8(struct apple_gmux_data *gmux_data, int port,
			      u8 val)
{
	mutex_lock(&gmux_data->index_lock);
	outb(val, gmux_data->iostart + GMUX_PORT_VALUE);
	gmux_index_wait_ready(gmux_data);
	outb(port & 0xff, gmux_data->iostart + GMUX_PORT_WRITE);
	gmux_index_wait_complete(gmux_data);
	mutex_unlock(&gmux_data->index_lock);
}

static u32 gmux_index_read32(struct apple_gmux_data *gmux_data, int port)
{
	u32 val;

	mutex_lock(&gmux_data->index_lock);
	gmux_index_wait_ready(gmux_data);
	outb((port & 0xff), gmux_data->iostart + GMUX_PORT_READ);
	gmux_index_wait_complete(gmux_data);
	val = inl(gmux_data->iostart + GMUX_PORT_VALUE);
	mutex_unlock(&gmux_data->index_lock);

	return val;
}

static void gmux_index_write32(struct apple_gmux_data *gmux_data, int port,
			       u32 val)
{
	int i;
	u8 tmpval;

	mutex_lock(&gmux_data->index_lock);

	for (i = 0; i < 4; i++) {
		tmpval = (val >> (i * 8)) & 0xff;
		outb(tmpval, gmux_data->iostart + GMUX_PORT_VALUE + i);
	}

	gmux_index_wait_ready(gmux_data);
	outb(port & 0xff, gmux_data->iostart + GMUX_PORT_WRITE);
	gmux_index_wait_complete(gmux_data);
	mutex_unlock(&gmux_data->index_lock);
}

static int gmux_mmio_wait(struct apple_gmux_data *gmux_data)
{
	int i = 200;
	u8 gwr = ioread8(gmux_data->iomem_base + GMUX_MMIO_COMMAND_SEND);

	while (i && gwr) {
		gwr = ioread8(gmux_data->iomem_base + GMUX_MMIO_COMMAND_SEND);
		udelay(100);
		i--;
	}

	return !!i;
}

static u8 gmux_mmio_read8(struct apple_gmux_data *gmux_data, int port)
{
	u8 val;

	mutex_lock(&gmux_data->index_lock);
	gmux_mmio_wait(gmux_data);
	iowrite8((port & 0xff), gmux_data->iomem_base + GMUX_MMIO_PORT_SELECT);
	iowrite8(GMUX_MMIO_READ | sizeof(val),
		gmux_data->iomem_base + GMUX_MMIO_COMMAND_SEND);
	gmux_mmio_wait(gmux_data);
	val = ioread8(gmux_data->iomem_base);
	mutex_unlock(&gmux_data->index_lock);

	return val;
}

static void gmux_mmio_write8(struct apple_gmux_data *gmux_data, int port,
			      u8 val)
{
	mutex_lock(&gmux_data->index_lock);
	gmux_mmio_wait(gmux_data);
	iowrite8(val, gmux_data->iomem_base);

	iowrite8(port & 0xff, gmux_data->iomem_base + GMUX_MMIO_PORT_SELECT);
	iowrite8(GMUX_MMIO_WRITE | sizeof(val),
		gmux_data->iomem_base + GMUX_MMIO_COMMAND_SEND);

	gmux_mmio_wait(gmux_data);
	mutex_unlock(&gmux_data->index_lock);
}

static u32 gmux_mmio_read32(struct apple_gmux_data *gmux_data, int port)
{
	u32 val;

	mutex_lock(&gmux_data->index_lock);
	gmux_mmio_wait(gmux_data);
	iowrite8((port & 0xff), gmux_data->iomem_base + GMUX_MMIO_PORT_SELECT);
	iowrite8(GMUX_MMIO_READ | sizeof(val),
		gmux_data->iomem_base + GMUX_MMIO_COMMAND_SEND);
	gmux_mmio_wait(gmux_data);
	val = ioread32be(gmux_data->iomem_base);
	mutex_unlock(&gmux_data->index_lock);

	return val;
}

static void gmux_mmio_write32(struct apple_gmux_data *gmux_data, int port,
			       u32 val)
{
	mutex_lock(&gmux_data->index_lock);
	iowrite32be(val, gmux_data->iomem_base);
	iowrite8(port & 0xff, gmux_data->iomem_base + GMUX_MMIO_PORT_SELECT);
	iowrite8(GMUX_MMIO_WRITE | sizeof(val),
		gmux_data->iomem_base + GMUX_MMIO_COMMAND_SEND);
	gmux_mmio_wait(gmux_data);
	mutex_unlock(&gmux_data->index_lock);
}

static u8 gmux_read8(struct apple_gmux_data *gmux_data, int port)
{
	return gmux_data->config->read8(gmux_data, port);
}

static void gmux_write8(struct apple_gmux_data *gmux_data, int port, u8 val)
{
	return gmux_data->config->write8(gmux_data, port, val);
}

static u32 gmux_read32(struct apple_gmux_data *gmux_data, int port)
{
	return gmux_data->config->read32(gmux_data, port);
}

static void gmux_write32(struct apple_gmux_data *gmux_data, int port,
			     u32 val)
{
	return gmux_data->config->write32(gmux_data, port, val);
}

/**
 * DOC: Backlight control
 *
 * On single GPU MacBooks, the PWM signal for the backlight is generated by
 * the GPU. On dual GPU MacBook Pros by contrast, either GPU may be suspended
 * to conserve energy. Hence the PWM signal needs to be generated by a separate
 * backlight driver which is controlled by gmux. The earliest generation
 * MBP5 2008/09 uses a `TI LP8543`_ backlight driver. Newer models
 * use a `TI LP8545`_ or a TI LP8548.
 *
 * .. _TI LP8543: https://www.ti.com/lit/ds/symlink/lp8543.pdf
 * .. _TI LP8545: https://www.ti.com/lit/ds/symlink/lp8545.pdf
 */

static int gmux_get_brightness(struct backlight_device *bd)
{
	struct apple_gmux_data *gmux_data = bl_get_data(bd);
	return gmux_read32(gmux_data, GMUX_PORT_BRIGHTNESS) &
	       GMUX_BRIGHTNESS_MASK;
}

static int gmux_update_status(struct backlight_device *bd)
{
	struct apple_gmux_data *gmux_data = bl_get_data(bd);
	u32 brightness = backlight_get_brightness(bd);

	gmux_write32(gmux_data, GMUX_PORT_BRIGHTNESS, brightness);

	return 0;
}

static const struct backlight_ops gmux_bl_ops = {
	.options = BL_CORE_SUSPENDRESUME,
	.get_brightness = gmux_get_brightness,
	.update_status = gmux_update_status,
};

/**
 * DOC: Graphics mux
 *
 * On pre-retinas, the LVDS outputs of both GPUs feed into gmux which muxes
 * either of them to the panel. One of the tricks gmux has up its sleeve is
 * to lengthen the blanking interval of its output during a switch to
 * synchronize it with the GPU switched to. This allows for a flicker-free
 * switch that is imperceptible by the user (`US 8,687,007 B2`_).
 *
 * On retinas, muxing is no longer done by gmux itself, but by a separate
 * chip which is controlled by gmux. The chip is triple sourced, it is
 * either an `NXP CBTL06142`_, `TI HD3SS212`_ or `Pericom PI3VDP12412`_.
 * The panel is driven with eDP instead of LVDS since the pixel clock
 * required for retina resolution exceeds LVDS' limits.
 *
 * Pre-retinas are able to switch the panel's DDC pins separately.
 * This is handled by a `TI SN74LV4066A`_ which is controlled by gmux.
 * The inactive GPU can thus probe the panel's EDID without switching over
 * the entire panel. Retinas lack this functionality as the chips used for
 * eDP muxing are incapable of switching the AUX channel separately (see
 * the linked data sheets, Pericom would be capable but this is unused).
 * However the retina panel has the NO_AUX_HANDSHAKE_LINK_TRAINING bit set
 * in its DPCD, allowing the inactive GPU to skip the AUX handshake and
 * set up the output with link parameters pre-calibrated by the active GPU.
 *
 * The external DP port is only fully switchable on the first two unibody
 * MacBook Pro generations, MBP5 2008/09 and MBP6 2010. This is done by an
 * `NXP CBTL06141`_ which is controlled by gmux. It's the predecessor of the
 * eDP mux on retinas, the difference being support for 2.7 versus 5.4 Gbit/s.
 *
 * The following MacBook Pro generations replaced the external DP port with a
 * combined DP/Thunderbolt port and lost the ability to switch it between GPUs,
 * connecting it either to the discrete GPU or the Thunderbolt controller.
 * Oddly enough, while the full port is no longer switchable, AUX and HPD
 * are still switchable by way of an `NXP CBTL03062`_ (on pre-retinas
 * MBP8 2011 and MBP9 2012) or two `TI TS3DS10224`_ (on pre-t2 retinas) under
 * the control of gmux. Since the integrated GPU is missing the main link,
 * external displays appear to it as phantoms which fail to link-train.
 *
 * gmux receives the HPD signal of all display connectors and sends an
 * interrupt on hotplug. On generations which cannot switch external ports,
 * the discrete GPU can then be woken to drive the newly connected display.
 * The ability to switch AUX on these generations could be used to improve
 * reliability of hotplug detection by having the integrated GPU poll the
 * ports while the discrete GPU is asleep, but currently we do not make use
 * of this feature.
 *
 * Our switching policy for the external port is that on those generations
 * which are able to switch it fully, the port is switched together with the
 * panel when IGD / DIS commands are issued to vga_switcheroo. It is thus
 * possible to drive e.g. a beamer on battery power with the integrated GPU.
 * The user may manually switch to the discrete GPU if more performance is
 * needed.
 *
 * On all newer generations, the external port can only be driven by the
 * discrete GPU. If a display is plugged in while the panel is switched to
 * the integrated GPU, *both* GPUs will be in use for maximum performance.
 * To decrease power consumption, the user may manually switch to the
 * discrete GPU, thereby suspending the integrated GPU.
 *
 * gmux' initial switch state on bootup is user configurable via the EFI
 * variable ``gpu-power-prefs-fa4ce28d-b62f-4c99-9cc3-6815686e30f9`` (5th byte,
 * 1 = IGD, 0 = DIS). Based on this setting, the EFI firmware tells gmux to
 * switch the panel and the external DP connector and allocates a framebuffer
 * for the selected GPU.
 *
 * .. _US 8,687,007 B2: https://pimg-fpiw.uspto.gov/fdd/07/870/086/0.pdf
 * .. _NXP CBTL06141:   https://www.nxp.com/documents/data_sheet/CBTL06141.pdf
 * .. _NXP CBTL06142:   https://www.nxp.com/documents/data_sheet/CBTL06141.pdf
 * .. _TI HD3SS212:     https://www.ti.com/lit/ds/symlink/hd3ss212.pdf
 * .. _Pericom PI3VDP12412: https://www.pericom.com/assets/Datasheets/PI3VDP12412.pdf
 * .. _TI SN74LV4066A:  https://www.ti.com/lit/ds/symlink/sn74lv4066a.pdf
 * .. _NXP CBTL03062:   http://pdf.datasheetarchive.com/indexerfiles/Datasheets-SW16/DSASW00308511.pdf
 * .. _TI TS3DS10224:   https://www.ti.com/lit/ds/symlink/ts3ds10224.pdf
 */

static void gmux_read_switch_state(struct apple_gmux_data *gmux_data)
{
	if (gmux_read8(gmux_data, GMUX_PORT_SWITCH_DDC) == 1)
		gmux_data->switch_state_ddc = VGA_SWITCHEROO_IGD;
	else
		gmux_data->switch_state_ddc = VGA_SWITCHEROO_DIS;

	if (gmux_read8(gmux_data, GMUX_PORT_SWITCH_DISPLAY) & 1)
		gmux_data->switch_state_display = VGA_SWITCHEROO_DIS;
	else
		gmux_data->switch_state_display = VGA_SWITCHEROO_IGD;

	if (gmux_read8(gmux_data, GMUX_PORT_SWITCH_EXTERNAL) == 2)
		gmux_data->switch_state_external = VGA_SWITCHEROO_IGD;
	else
		gmux_data->switch_state_external = VGA_SWITCHEROO_DIS;
}

static void gmux_write_switch_state(struct apple_gmux_data *gmux_data)
{
	if (gmux_data->switch_state_ddc == VGA_SWITCHEROO_IGD)
		gmux_write8(gmux_data, GMUX_PORT_SWITCH_DDC, 1);
	else
		gmux_write8(gmux_data, GMUX_PORT_SWITCH_DDC, 2);

	if (gmux_data->switch_state_display == VGA_SWITCHEROO_IGD)
		gmux_write8(gmux_data, GMUX_PORT_SWITCH_DISPLAY, 2);
	else
		gmux_write8(gmux_data, GMUX_PORT_SWITCH_DISPLAY, 3);

	if (gmux_data->switch_state_external == VGA_SWITCHEROO_IGD)
		gmux_write8(gmux_data, GMUX_PORT_SWITCH_EXTERNAL, 2);
	else
		gmux_write8(gmux_data, GMUX_PORT_SWITCH_EXTERNAL, 3);
}

#if IS_ENABLED(CONFIG_KPROBES) && defined(CONFIG_X86_64)
static void gmux_schedule_dpms_sanitize(unsigned int delay_ms);
static void gmux_on_s3_resume(void);
#else
static inline void gmux_schedule_dpms_sanitize(unsigned int delay_ms) {}
static inline void gmux_on_s3_resume(void) {}
#endif

static int gmux_switchto(enum vga_switcheroo_client_id id)
{
	apple_gmux_data->switch_state_ddc = id;
	apple_gmux_data->switch_state_display = id;
	if (apple_gmux_data->external_switchable)
		apple_gmux_data->switch_state_external = id;

	gmux_write_switch_state(apple_gmux_data);
	gmux_schedule_dpms_sanitize(0);

	return 0;
}

static int gmux_switch_ddc(enum vga_switcheroo_client_id id)
{
	enum vga_switcheroo_client_id old_ddc_owner =
		apple_gmux_data->switch_state_ddc;

	if (id == old_ddc_owner)
		return id;

	pr_debug("Switching DDC from %d to %d\n", old_ddc_owner, id);
	apple_gmux_data->switch_state_ddc = id;

	if (id == VGA_SWITCHEROO_IGD)
		gmux_write8(apple_gmux_data, GMUX_PORT_SWITCH_DDC, 1);
	else
		gmux_write8(apple_gmux_data, GMUX_PORT_SWITCH_DDC, 2);

	return old_ddc_owner;
}

/**
 * DOC: Power control
 *
 * gmux is able to cut power to the discrete GPU. It automatically takes care
 * of the correct sequence to tear down and bring up the power rails for
 * core voltage, VRAM and PCIe.
 */

struct gmux_dgpu_wait_quirk {
	u16 vendor;
	u8 bus;
	u8 slot;
	u8 fn;
	s8 aud_fn; /* -1 if no discrete HDMI audio sibling function */
	unsigned int timeout_ms;
	unsigned int settle_ms;
};

static const struct gmux_dgpu_wait_quirk gmux_wait_mbp115 = {
	.vendor = PCI_VENDOR_ID_ATI,
	.bus = 1,
	.slot = 0,
	.fn = 0,
	.aud_fn = 1,
	.timeout_ms = 1000,
	.settle_ms = 30,
};

/*
 * Only verified models belong in this table. To test another dual-GPU
 * MacBook Pro, measure power-on timing with tools/probe-gmux-power.sh --report
 * first, then submit a minimal PR adding its DMI_PRODUCT_NAME entry here.
 */
static const struct dmi_system_id gmux_dgpu_wait_quirks[] = {
	{
		.ident = "Apple MacBookPro11,5",
		.matches = {
			DMI_MATCH(DMI_SYS_VENDOR, "Apple Inc."),
			DMI_MATCH(DMI_PRODUCT_NAME, "MacBookPro11,5"),
		},
		.driver_data = (void *)&gmux_wait_mbp115,
	},
	{ }
};

static const struct gmux_dgpu_wait_quirk *gmux_get_dgpu_wait_quirk(void)
{
	const struct dmi_system_id *match = dmi_first_match(gmux_dgpu_wait_quirks);

	return match ? match->driver_data : NULL;
}

static bool gmux_pci_vendor_matches(u32 id, u16 expected_vendor)
{
	u16 vendor = id & 0xffff;

	if (id == ~0U || vendor == 0 || vendor == 0xffff)
		return false;
	return expected_vendor == 0 || vendor == expected_vendor;
}

static bool gmux_saved_state_valid(struct pci_dev *pdev, u16 expected_vendor)
{
	u32 vid_did = pdev->saved_config_space[0];
	u32 cls_dw = pdev->saved_config_space[3];
	u32 bar0 = pdev->saved_config_space[4];

	if (!pdev->state_saved)
		return false;
	if (!gmux_pci_vendor_matches(vid_did, expected_vendor))
		return false;
	if ((cls_dw & 0xff) == 0xff)
		return false;
	if (bar0 == 0 || bar0 == ~0U || (bar0 & 0xffff0000U) == 0xffff0000U)
		return false;
	return true;
}

static void gmux_capture_one_pci_state(struct pci_dev *pdev, u16 expected_vendor,
				       struct pci_saved_state **slot,
				       const char *label)
{
	if (!pdev || *slot)
		return;

	if (!gmux_saved_state_valid(pdev, expected_vendor)) {
		u32 vid = ~0U, bar0 = ~0U;
		u8 cls = 0xff;

		pci_read_config_dword(pdev, PCI_VENDOR_ID, &vid);
		pci_read_config_byte(pdev, PCI_CACHE_LINE_SIZE, &cls);
		pci_read_config_dword(pdev, PCI_BASE_ADDRESS_0, &bar0);
		if (!gmux_pci_vendor_matches(vid, expected_vendor) ||
		    cls == 0xff || bar0 == 0 || bar0 == ~0U ||
		    (bar0 & 0xffff0000U) == 0xffff0000U)
			return;
		if (pci_save_state(pdev))
			return;
		if (!gmux_saved_state_valid(pdev, expected_vendor))
			return;
	}

	*slot = pci_store_saved_state(pdev);
	if (*slot)
		pr_info("gmux-wait: cached pristine PCI state for %s (%s)\n",
			label, pci_name(pdev));
}

static void gmux_capture_dgpu_pci_states(struct apple_gmux_data *gmux_data,
					 const struct gmux_dgpu_wait_quirk *q)
{
	struct pci_dev *dgpu;
	struct pci_dev *aud = NULL;

	if (gmux_data->dgpu_saved_state &&
	    (q->aud_fn < 0 || gmux_data->aud_saved_state))
		return;
	if (gmux_read8(gmux_data, GMUX_PORT_DISCRETE_POWER) != 0x03)
		return;

	dgpu = pci_get_domain_bus_and_slot(0, q->bus, PCI_DEVFN(q->slot, q->fn));
	if (!dgpu)
		return;
	gmux_capture_one_pci_state(dgpu, q->vendor, &gmux_data->dgpu_saved_state, "dGPU");

	if (q->aud_fn >= 0) {
		aud = pci_get_domain_bus_and_slot(0, q->bus, PCI_DEVFN(q->slot, q->aud_fn));
		if (aud) {
			gmux_capture_one_pci_state(aud, q->vendor,
						   &gmux_data->aud_saved_state,
						   "dGPU audio");
			pci_dev_put(aud);
		}
	}
	pci_dev_put(dgpu);
}

static void gmux_restore_dgpu_pci_states(struct apple_gmux_data *gmux_data,
					 struct pci_dev *dgpu,
					 struct pci_dev *aud,
					 const struct gmux_dgpu_wait_quirk *q)
{
	bool force_reload = gmux_data->s3_resumed;

	gmux_data->s3_resumed = false;

	/*
	 * During S3 suspend while the dGPU is powered off (0xffffffff),
	 * pci_pm_suspend_noirq() can overwrite saved_config_space (especially on
	 * the companion HDMI audio function 01:00.1) with 0xffffffff garbage
	 * (BAR0=0xffffc004, DevCtl MaxPayload=16384, LnkCtl ExtSynch+, CLS=0xff).
	 * Reloading our pristine snapshot before drivers touch the endpoints
	 * prevents CORB reset timeouts, PCIe FatalErr/UnsupReq, and post-S3
	 * amdgpu ring gfx timeouts.
	 */
	if (dgpu && gmux_data->dgpu_saved_state &&
	    (force_reload || !gmux_saved_state_valid(dgpu, q->vendor))) {
		pci_load_saved_state(dgpu, gmux_data->dgpu_saved_state);
		pr_info("gmux-wait: reloaded pristine PCI state for dGPU (%s)\n",
			pci_name(dgpu));
	}

	if (aud && gmux_data->aud_saved_state &&
	    (force_reload || !gmux_saved_state_valid(aud, q->vendor))) {
		pci_load_saved_state(aud, gmux_data->aud_saved_state);
		pci_restore_state(aud);
		pci_load_saved_state(aud, gmux_data->aud_saved_state);
		pr_info("gmux-wait: restored pristine PCI state for dGPU audio (%s)\n",
			pci_name(aud));
	}
}

static void gmux_wait_dgpu_pci_ready(struct apple_gmux_data *gmux_data,
				     const struct gmux_dgpu_wait_quirk *q)
{
	struct pci_dev *dgpu;
	struct pci_dev *aud = NULL;
	unsigned long start_j = jiffies;
	unsigned long deadline = start_j + msecs_to_jiffies(q->timeout_ms);
	u32 gpu_id = ~0U;
	u32 aud_id = ~0U;
	bool gpu_ok = false;
	bool aud_ok = true;

	dgpu = pci_get_domain_bus_and_slot(0, q->bus, PCI_DEVFN(q->slot, q->fn));
	if (!dgpu)
		return;
	if (q->aud_fn >= 0) {
		aud = pci_get_domain_bus_and_slot(0, q->bus, PCI_DEVFN(q->slot, q->aud_fn));
		aud_ok = !aud;
	}

	while (time_before(jiffies, deadline)) {
		if (!gpu_ok) {
			pci_read_config_dword(dgpu, PCI_VENDOR_ID, &gpu_id);
			if (gmux_pci_vendor_matches(gpu_id, q->vendor))
				gpu_ok = true;
		}
		if (!aud_ok) {
			pci_read_config_dword(aud, PCI_VENDOR_ID, &aud_id);
			if (gmux_pci_vendor_matches(aud_id, q->vendor))
				aud_ok = true;
		}
		if (gpu_ok && aud_ok) {
			/* Settle rail & PCIe link before driver accesses MMIO/atombios */
			if (q->settle_ms)
				msleep(q->settle_ms);
			break;
		}
		usleep_range(3000, 5000);
	}

	pr_info("gmux-wait: dGPU PCI %s in %u ms (gpu=0x%08x aud=0x%08x)\n",
		(gpu_ok && aud_ok) ? "ready" : "timeout",
		jiffies_to_msecs(jiffies - start_j), gpu_id, aud_id);

	if (gpu_ok && aud_ok)
		gmux_restore_dgpu_pci_states(gmux_data, dgpu, aud, q);

	if (aud)
		pci_dev_put(aud);
	pci_dev_put(dgpu);
}

static bool gmux_dgpu_is_already_up(struct apple_gmux_data *gmux_data,
				    const struct gmux_dgpu_wait_quirk *q)
{
	struct pci_dev *dgpu;
	u32 gpu_id = ~0U;
	bool up;

	if (gmux_read8(gmux_data, GMUX_PORT_DISCRETE_POWER) != 0x03)
		return false;

	dgpu = pci_get_domain_bus_and_slot(0, q->bus, PCI_DEVFN(q->slot, q->fn));
	if (!dgpu)
		return false;
	pci_read_config_dword(dgpu, PCI_VENDOR_ID, &gpu_id);
	up = gmux_pci_vendor_matches(gpu_id, q->vendor);
	pci_dev_put(dgpu);
	return up;
}

#if IS_ENABLED(CONFIG_KPROBES) && defined(CONFIG_X86_64)
static void gmux_unblock_runpm_open_by_quirk(const struct gmux_dgpu_wait_quirk *q);
static void gmux_schedule_ac_resync_if_needed(unsigned int delay_ms);
#endif

static int gmux_set_discrete_state(struct apple_gmux_data *gmux_data,
				   enum vga_switcheroo_state state)
{
	const struct gmux_dgpu_wait_quirk *wait_q = gmux_get_dgpu_wait_quirk();

	atomic_inc(&gmux_data->in_power_switch);

	if (state == VGA_SWITCHEROO_ON) {
#if IS_ENABLED(CONFIG_KPROBES) && defined(CONFIG_X86_64)
		if (wait_q)
			gmux_unblock_runpm_open_by_quirk(wait_q);
#endif
		/* Avoid dropping power with 0x01 if dGPU is already alive on PCIe */
		if (wait_q && gmux_dgpu_is_already_up(gmux_data, wait_q)) {
			gmux_data->power_state = state;
			gmux_data->last_power_change_jiffies = jiffies;
			atomic_dec(&gmux_data->in_power_switch);
#if IS_ENABLED(CONFIG_KPROBES) && defined(CONFIG_X86_64)
			gmux_schedule_ac_resync_if_needed(300);
#endif
			pr_info("gmux-wait: dGPU already up, skipping 0x01 cycle\n");
			return 0;
		}
		reinit_completion(&gmux_data->powerchange_done);
		gmux_write8(gmux_data, GMUX_PORT_DISCRETE_POWER, 1);
		gmux_write8(gmux_data, GMUX_PORT_DISCRETE_POWER, 3);
		pr_debug("Discrete card powered up\n");
	} else {
		if (wait_q)
			gmux_capture_dgpu_pci_states(gmux_data, wait_q);
		reinit_completion(&gmux_data->powerchange_done);
		gmux_write8(gmux_data, GMUX_PORT_DISCRETE_POWER, 1);
		gmux_write8(gmux_data, GMUX_PORT_DISCRETE_POWER, 0);
		pr_debug("Discrete card powered down\n");
	}

	gmux_data->power_state = state;

	if (gmux_data->gpe >= 0 &&
	    !wait_for_completion_interruptible_timeout(&gmux_data->powerchange_done,
						       msecs_to_jiffies(200)))
		pr_warn("Timeout waiting for gmux switch to complete\n");

	if (state == VGA_SWITCHEROO_ON && wait_q) {
		gmux_wait_dgpu_pci_ready(gmux_data, wait_q);
		gmux_schedule_dpms_sanitize(300);
	}

	gmux_data->last_power_change_jiffies = jiffies;
	atomic_dec(&gmux_data->in_power_switch);
	schedule_work(&gmux_data->power_uevent_work);

	return 0;
}

#if IS_ENABLED(CONFIG_KPROBES) && defined(CONFIG_X86_64)
#include "si_dpm_offsets.h"
/*
 * Stable AMD_IS_PX flag from drivers/gpu/drm/amd/amdgpu/amdgpu_drv.h.
 * Setting AMD_IS_PX on the quirked Apple dGPU during amdgpu_pci_probe() causes
 * stock amdgpu.ko to natively register vga_switcheroo_init_domain_pm_ops() and
 * AMDGPU_RUNPM_PX (DynOff <-> DynPwr) with zero amdgpu recompilation.
 */
#define GMUX_AMD_IS_PX_FLAG	0x00040000UL
#define GMUX_ATOM_PP_CAP_HWDC	0x00000020U

struct gmux_amd_clk_volt_limits {
	u32 sclk;
	u32 mclk;
	u16 vddc;
	u16 vddci;
};

typedef void (*gmux_acpi_ev_fn_t)(void *adev);

#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 18, 0)
#define GMUX_SYSTEM_WQ	system_percpu_wq
#else
#define GMUX_SYSTEM_WQ	system_wq
#endif

static struct pci_device_id gmux_px_pci_id;
static struct task_struct *gmux_px_probing_task;
static bool gmux_px_kp_armed;
static bool gmux_px_applied;
static bool gmux_ip_kp_armed;
static bool gmux_skipped_uvd;
static bool gmux_skipped_vce;
static bool gmux_autosuspend_tuned;
static bool gmux_edp_silenced;
static u8 gmux_saved_edp_polled;
static bool gmux_disp_krp_armed;
static bool gmux_crtc_helper_krp_armed;
static bool gmux_dev_resume_kp_armed;
static bool gmux_dev_prepare_kp_armed;
static bool gmux_rt_susp_krp_armed;
static bool gmux_si_pre_kp_armed;
static bool gmux_si_orig_dc_valid;
static bool gmux_si_dc_patched;
static bool gmux_si_dc_logged;
static struct gmux_amd_clk_volt_limits gmux_si_orig_dc;
static void *gmux_runpm_adev;
static gmux_acpi_ev_fn_t gmux_acpi_event_fn;
static bool gmux_need_ac_resync;
static struct drm_device *gmux_runpm_ddev;
static bool gmux_disp_ref_held;
static bool gmux_disp_leak_confirmed;
static struct task_struct *gmux_disp_active_task;
static struct drm_device *gmux_disp_active_ddev;
static atomic_t gmux_disp_post_helper_cnt = ATOMIC_INIT(-1);
static DEFINE_SPINLOCK(gmux_disp_ref_lock);
static bool gmux_mod_nb_registered;
static unsigned long gmux_px_old_flags;
static unsigned long gmux_px_new_flags;

/*
 * Binary-stable prefix of drivers/gpu/drm/amd/amdgpu/amdgpu_ip.h's
 * struct amdgpu_ip_block_version (unchanged across Linux 4.x-7.x).
 * Always read via copy_from_kernel_nofault() and cross-checked against
 * both (type, major, minor) and the exact ASCII funcs->name string.
 */
struct gmux_amdgpu_ip_ver {
	u32 type;
	u32 major;
	u32 minor;
	u32 rev;
	const void *funcs;
};

#define GMUX_AMD_IP_TYPE_UVD	8U
#define GMUX_AMD_IP_TYPE_VCE	9U

static void gmux_clear_changing_switch_state(struct drm_device *ddev,
					     int expected_rpm_status)
{
	if (!ddev || !ddev->dev)
		return;
	if (READ_ONCE(ddev->dev->power.runtime_status) != expected_rpm_status)
		return;
	if (READ_ONCE(ddev->switch_power_state) == DRM_SWITCH_POWER_CHANGING)
		WRITE_ONCE(ddev->switch_power_state,
			   DRM_SWITCH_POWER_DYNAMIC_OFF);
}

static void gmux_cache_and_unblock_runpm_ddev(struct pci_dev *dgpu)
{
	struct drm_device *ddev;

	if (!dgpu)
		return;
	ddev = pci_get_drvdata(dgpu);
	if (!ddev || ddev->dev != &dgpu->dev)
		return;
	WRITE_ONCE(gmux_runpm_ddev, ddev);
	gmux_clear_changing_switch_state(ddev, RPM_RESUMING);
}

static void gmux_unblock_runpm_open_by_quirk(const struct gmux_dgpu_wait_quirk *q)
{
	struct pci_dev *dgpu;

	dgpu = pci_get_domain_bus_and_slot(0, q->bus, PCI_DEVFN(q->slot, q->fn));
	if (!dgpu)
		return;
	gmux_cache_and_unblock_runpm_ddev(dgpu);
	pci_dev_put(dgpu);
}

static void gmux_dpms_sanitize_work_fn(struct work_struct *work);
static DECLARE_DELAYED_WORK(gmux_dpms_sanitize_work, gmux_dpms_sanitize_work_fn);

static void gmux_schedule_dpms_sanitize(unsigned int delay_ms)
{
	if (gmux_px_applied)
		mod_delayed_work(GMUX_SYSTEM_WQ, &gmux_dpms_sanitize_work,
				 msecs_to_jiffies(delay_ms));
}

static void gmux_schedule_ac_resync_if_needed(unsigned int delay_ms)
{
	if (si_dpm_s3_ac_resync && READ_ONCE(gmux_need_ac_resync))
		gmux_schedule_dpms_sanitize(delay_ms);
}

static void gmux_on_s3_resume(void)
{
	gmux_autosuspend_tuned = false;
	gmux_si_dc_logged = false;
	WRITE_ONCE(gmux_need_ac_resync, true);
	gmux_schedule_dpms_sanitize(1500);
}

static void gmux_dpms_sanitize_work_fn(struct work_struct *work)
{
	const struct gmux_dgpu_wait_quirk *q = gmux_get_dgpu_wait_quirk();
	struct pci_dev *dgpu;
	struct drm_device *ddev;
	struct drm_connector *conn;
	struct drm_connector_list_iter iter;
	unsigned int fixed = 0;
	int rpm_ret;

	if (!q)
		return;

	dgpu = pci_get_domain_bus_and_slot(0, q->bus, PCI_DEVFN(q->slot, q->fn));
	if (!dgpu)
		return;

	if (!dgpu->driver || !pm_runtime_enabled(&dgpu->dev)) {
		pci_dev_put(dgpu);
		return;
	}

	/*
	 * Never fight gmux_hotplug_work_fn over ddev->mode_config.mutex while an
	 * external display hotplug probe is actively running; defer cleanly.
	 */
	if (apple_gmux_data && atomic_read(&apple_gmux_data->hotplug_in_progress) > 0) {
		gmux_schedule_dpms_sanitize(400);
		pci_dev_put(dgpu);
		return;
	}

	/*
	 * If amdgpu is still inside amdgpu_pmops_runtime_resume() (RPM_RESUMING),
	 * pm_runtime_get_if_active() would return 0 and silently skip sanitization,
	 * leaving disconnected connectors at DPMS=On and blocking DynOff forever.
	 * Re-arm briefly until RPM_ACTIVE is reached.
	 */
	if (dgpu->dev.power.runtime_status == RPM_RESUMING) {
		gmux_schedule_dpms_sanitize(300);
		pci_dev_put(dgpu);
		return;
	}

#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 9, 0)
	rpm_ret = pm_runtime_get_if_active(&dgpu->dev);
#else
	rpm_ret = pm_runtime_get_if_active(&dgpu->dev, false);
#endif
	if (rpm_ret <= 0) {
		pci_dev_put(dgpu);
		return;
	}

	if (!gmux_autosuspend_tuned && runpm_autosuspend_ms >= 0) {
		pm_runtime_set_autosuspend_delay(&dgpu->dev, runpm_autosuspend_ms);
		gmux_autosuspend_tuned = true;
		pr_info("gmux-runpm: set dGPU autosuspend_delay_ms=%d\n",
			runpm_autosuspend_ms);
	}

	/*
	 * Under legacy amdgpu.dc=0, newly initialized disconnected connectors
	 * default to conn->dpms == DRM_MODE_DPMS_ON (0), while
	 * amdgpu_pmops_runtime_checks() returns -EBUSY if ANY connector has
	 * dpms == DRM_MODE_DPMS_ON (even when disconnected with no encoder).
	 * Flip idle disconnected connectors to DRM_MODE_DPMS_OFF so runtime PM
	 * can enter DynOff (0W).
	 *
	 * Also, while the internal Retina eDP panel is muxed to the iGPU
	 * (switch_state_display == VGA_SWITCHEROO_IGD), probing card2's inactive
	 * eDP connector spins in amdgpu_atombios_encoder_set_edp_panel_power()
	 * (300 ms mdelay(1) loop) + DPCD AUX timeouts (~540 ms wasted on EVERY
	 * runtime resume, hotplug probe, and compositor GETCONNECTOR). Setting
	 * polled=0 and force=DRM_FORCE_OFF on that muxed-away eDP connector
	 * eliminates the spin-wait while automatically restoring if switched to DIS.
	 */
	ddev = pci_get_drvdata(dgpu);
	if (ddev && ddev->dev == &dgpu->dev) {
		bool is_atomic = drm_drv_uses_atomic_modeset(ddev);
		bool want_edp_silent = disable_muxed_edp && apple_gmux_data &&
			apple_gmux_data->switch_state_display == VGA_SWITCHEROO_IGD;

		WRITE_ONCE(gmux_runpm_ddev, ddev);

		/*
		 * Upstream amdgpu_device_resume() does not call
		 * amdgpu_pm_acpi_event_handler(), and si_dpm_resume() does not
		 * resend PPSMC_MSG_RunningOnAC (0x17), leaving si_dpm stuck in
		 * 305/305 MHz DC limits after S3 resume on MacBookPro11,5.
		 */
		gmux_acpi_ev_fn_t acpi_fn = READ_ONCE(gmux_acpi_event_fn);

		if (si_dpm_s3_ac_resync && READ_ONCE(gmux_need_ac_resync) &&
		    acpi_fn) {
			void *adev = READ_ONCE(gmux_runpm_adev);
#if GMUX_SI_DPM_HAS_OFFSETS
			if (!adev)
				adev = (u8 *)ddev - GMUX_AMD_OFF_DDEV;
			if (((u8 *)adev + GMUX_AMD_OFF_DDEV) == (u8 *)ddev) {
				u8 ac_before = 0xff, ac_after = 0xff;

				copy_from_kernel_nofault(&ac_before,
							 (u8 *)adev + GMUX_AMD_OFF_AC_POWER,
							 1);
				WRITE_ONCE(gmux_need_ac_resync, false);
				acpi_fn(adev);
				copy_from_kernel_nofault(&ac_after,
							 (u8 *)adev + GMUX_AMD_OFF_AC_POWER,
							 1);
				pr_info("gmux-runpm: resynced amdgpu AC/DC DPM state after S3 (ac_power %u -> %u)\n",
					ac_before, ac_after);
			}
#else
			if (adev) {
				WRITE_ONCE(gmux_need_ac_resync, false);
				acpi_fn(adev);
				pr_info("gmux-runpm: resynced amdgpu AC/DC DPM state after S3\n");
			}
#endif
		}

		mutex_lock(&ddev->mode_config.mutex);
		drm_modeset_lock(&ddev->mode_config.connection_mutex, NULL);
		drm_connector_list_iter_begin(ddev, &iter);
		drm_for_each_connector_iter(conn, &iter) {
			bool conn_active = conn->encoder &&
				conn->encoder->crtc &&
				conn->encoder->crtc->enabled;

			if (conn->connector_type == DRM_MODE_CONNECTOR_eDP) {
				if (want_edp_silent && !conn_active) {
					if (!gmux_edp_silenced)
						gmux_saved_edp_polled = conn->polled;
					if (conn->polled != 0 ||
					    conn->force != DRM_FORCE_OFF) {
						conn->polled = 0;
						conn->force = DRM_FORCE_OFF;
						conn->status = connector_status_disconnected;
						gmux_edp_silenced = true;
						pr_info("gmux-runpm: disabled HPD probing on muxed-away dGPU connector %s\n",
							conn->name);
					}
				} else if (!want_edp_silent && gmux_edp_silenced) {
					conn->polled = gmux_saved_edp_polled;
					conn->force = DRM_FORCE_UNSPECIFIED;
					gmux_edp_silenced = false;
					pr_info("gmux-runpm: restored HPD probing on dGPU connector %s\n",
						conn->name);
				}
			}

			/*
			 * Under legacy non-atomic KMS (amdgpu.dc=0), rapid cable
			 * moves between Thunderbolt ports (DP-3 <-> DP-4) can leave
			 * a disconnected connector with a stale conn->encoder whose
			 * CRTC is already NULL/disabled while conn->dpms stays On,
			 * pinning amdgpu_runtime_idle_check_display() in -EBUSY.
			 * Check active CRTC (!conn_active) instead of !conn->encoder.
			 */
			if (!is_atomic &&
			    conn->status != connector_status_connected &&
			    !conn_active &&
			    conn->dpms == DRM_MODE_DPMS_ON) {
				conn->dpms = DRM_MODE_DPMS_OFF;
				if (ddev->mode_config.dpms_property)
					drm_object_property_set_value(
						&conn->base,
						ddev->mode_config.dpms_property,
						DRM_MODE_DPMS_OFF);
				fixed++;
			}
		}
		drm_connector_list_iter_end(&iter);
		drm_modeset_unlock(&ddev->mode_config.connection_mutex);
		mutex_unlock(&ddev->mode_config.mutex);

		if (fixed)
			pr_info("gmux-runpm: set DPMS=Off on %u idle disconnected dGPU connector(s)\n",
				fixed);
	}

	/* Do not push last_busy forward: sanitizing idle connectors is not GPU work. */
	pm_runtime_put_autosuspend(&dgpu->dev);
	pci_dev_put(dgpu);
}

struct gmux_disp_probe_data {
	struct drm_device *ddev;
	int cnt_before;
};

static int gmux_amdgpu_probe_pre(struct kprobe *p, struct pt_regs *regs)
{
	const struct gmux_dgpu_wait_quirk *q = gmux_get_dgpu_wait_quirk();
	struct pci_dev *pdev = (struct pci_dev *)regs->di;
	const struct pci_device_id *ent = (const struct pci_device_id *)regs->si;

	if (!q || !pdev || !ent || !pdev->bus ||
	    pdev->bus->number != q->bus ||
	    pdev->devfn != PCI_DEVFN(q->slot, q->fn) ||
	    (q->vendor && pdev->vendor != q->vendor)) {
		WRITE_ONCE(gmux_px_probing_task, NULL);
		return 0;
	}

	WRITE_ONCE(gmux_px_probing_task, current);

	if (!runpm_px || (ent->driver_data & GMUX_AMD_IS_PX_FLAG))
		return 0;

	gmux_px_pci_id = *ent;
	gmux_px_old_flags = ent->driver_data;
	gmux_px_pci_id.driver_data = ent->driver_data | GMUX_AMD_IS_PX_FLAG;
	gmux_px_new_flags = gmux_px_pci_id.driver_data;
	regs->si = (unsigned long)&gmux_px_pci_id;
	gmux_px_applied = true;
	return 0;
}

/*
 * Skip legacy uvd_v3_1 and vce_v1_0 codec IP blocks on the quirked MacBookPro11,5
 * dGPU ONLY during its own amdgpu_pci_probe(). Passing NULL to
 * amdgpu_device_ip_block_add() causes an immediate -EINVAL no-op (ignored by
 * si_set_ip_blocks(), matching upstream CHIP_HAINAN which ships without UVD/VCE).
 *
 * Triple-guarded: DMI quirk + exact PCI device task + copy_from_kernel_nofault()
 * verification of BOTH (type, major, minor) and exact ASCII funcs->name.
 * Never affects eGPUs or other GPUs, never taints the kernel, and degrades
 * gracefully to loading UVD/VCE normally if any future kernel changes layout.
 */
static int gmux_amdgpu_ip_add_pre(struct kprobe *p, struct pt_regs *regs)
{
	struct gmux_amdgpu_ip_ver ver;
	const void *ver_ptr = (const void *)regs->si;
	const char *name_ptr = NULL;
	char name[16] = {};

	if (!skip_dgpu_codecs || !ver_ptr)
		return 0;
	if (current != READ_ONCE(gmux_px_probing_task))
		return 0;
	if (copy_from_kernel_nofault(&ver, ver_ptr, sizeof(ver)))
		return 0;

	if (!((ver.type == GMUX_AMD_IP_TYPE_UVD && ver.major == 3 && ver.minor == 1) ||
	      (ver.type == GMUX_AMD_IP_TYPE_VCE && ver.major == 1 && ver.minor == 0)))
		return 0;
	if (!ver.funcs)
		return 0;
	if (copy_from_kernel_nofault(&name_ptr, ver.funcs, sizeof(name_ptr)) || !name_ptr)
		return 0;
	if (copy_from_kernel_nofault(name, name_ptr, sizeof(name) - 1))
		return 0;
	name[sizeof(name) - 1] = '\0';

	if (ver.type == GMUX_AMD_IP_TYPE_UVD && strcmp(name, "uvd_v3_1") == 0) {
		regs->si = 0;
		gmux_skipped_uvd = true;
	} else if (ver.type == GMUX_AMD_IP_TYPE_VCE && strcmp(name, "vce_v1_0") == 0) {
		regs->si = 0;
		gmux_skipped_vce = true;
	}
	return 0;
}

static int gmux_disp_set_config_entry(struct kretprobe_instance *ri,
				      struct pt_regs *regs)
{
	const struct gmux_dgpu_wait_quirk *q = gmux_get_dgpu_wait_quirk();
	struct drm_mode_set *set = (struct drm_mode_set *)regs->di;
	struct gmux_disp_probe_data *data = (struct gmux_disp_probe_data *)ri->data;
	struct drm_device *ddev;
	struct pci_dev *pdev;

	if (!q || !set || !set->crtc || !set->crtc->dev || !set->crtc->dev->dev)
		return 1;

	ddev = set->crtc->dev;
	if (!dev_is_pci(ddev->dev))
		return 1;
	pdev = to_pci_dev(ddev->dev);
	if (!pdev->bus ||
	    pdev->bus->number != q->bus ||
	    pdev->devfn != PCI_DEVFN(q->slot, q->fn) ||
	    (q->vendor && pdev->vendor != q->vendor))
		return 1;

	data->ddev = ddev;
	data->cnt_before = atomic_read(&ddev->dev->power.usage_count);
	atomic_set(&gmux_disp_post_helper_cnt, -1);
	WRITE_ONCE(gmux_disp_active_ddev, ddev);
	smp_wmb();
	WRITE_ONCE(gmux_disp_active_task, current);
	return 0;
}

static int gmux_crtc_helper_entry(struct kretprobe_instance *ri,
				  struct pt_regs *regs)
{
	if (current != READ_ONCE(gmux_disp_active_task))
		return 1;
	return 0;
}

static int gmux_crtc_helper_ret(struct kretprobe_instance *ri,
				struct pt_regs *regs)
{
	struct drm_device *ddev = READ_ONCE(gmux_disp_active_ddev);

	if (ddev && ddev->dev)
		atomic_set(&gmux_disp_post_helper_cnt,
			   atomic_read(&ddev->dev->power.usage_count));
	return 0;
}

static int gmux_disp_set_config_ret(struct kretprobe_instance *ri,
				    struct pt_regs *regs)
{
	struct gmux_disp_probe_data *data = (struct gmux_disp_probe_data *)ri->data;
	struct drm_device *ddev = data->ddev;
	struct drm_crtc *crtc;
	unsigned long flags;
	bool active = false;
	bool leaked;
	int post_cnt;
	int cnt_after;

	post_cnt = atomic_xchg(&gmux_disp_post_helper_cnt, -1);
	if (READ_ONCE(gmux_disp_active_task) == current) {
		WRITE_ONCE(gmux_disp_active_task, NULL);
		WRITE_ONCE(gmux_disp_active_ddev, NULL);
	}

	if (!ddev || !ddev->dev)
		return 0;

	/*
	 * If pm_runtime_get_sync() failed before drm_crtc_helper_set_config()
	 * even ran, amdgpu jumped straight to out: without touching
	 * have_disp_power_ref.
	 */
	if (gmux_crtc_helper_krp_armed && post_cnt < 0)
		return 0;

	drm_for_each_crtc(crtc, ddev) {
		if (crtc->enabled) {
			active = true;
			break;
		}
	}

	cnt_after = atomic_read(&ddev->dev->power.usage_count);

	spin_lock_irqsave(&gmux_disp_ref_lock, flags);
	if (active) {
		gmux_disp_ref_held = true;
	} else if (gmux_disp_ref_held) {
		gmux_disp_ref_held = false;
		/*
		 * Upstream amdgpu_display_crtc_set_config() (amdgpu.dc=0, Linux 6.7-7.4+)
		 * clears have_disp_power_ref when the last CRTC disables without dropping
		 * the held display runtime PM ref (only drops its own entry get_sync ref),
		 * leaking usage_count += 1 forever and blocking DynOff.
		 *
		 * Measuring post_cnt right after drm_crtc_helper_set_config() shrinks the
		 * self-adaptation window from ~150 ms to ~150 ns (immune to concurrent GPU
		 * apps dropping ioctl refs mid-modeset). Once confirmed on this loaded
		 * amdgpu.ko, gmux_disp_leak_confirmed latches true (0 ns race window).
		 * On fixed future kernels, cnt_after <= post_cnt - 2, so this is a no-op.
		 */
		if (gmux_disp_leak_confirmed)
			leaked = true;
		else if (post_cnt >= 0)
			leaked = (cnt_after >= post_cnt - 1);
		else
			leaked = (cnt_after >= data->cnt_before);

		if (leaked && cnt_after > 0) {
			gmux_disp_leak_confirmed = true;
			spin_unlock_irqrestore(&gmux_disp_ref_lock, flags);
			pm_runtime_mark_last_busy(ddev->dev);
			pm_runtime_put_autosuspend(ddev->dev);
			gmux_schedule_dpms_sanitize(100);
			pr_info("gmux-runpm: released leaked amdgpu_display_crtc_set_config PM ref (cnt %d -> %d)\n",
				cnt_after, atomic_read(&ddev->dev->power.usage_count));
			return 0;
		}
		spin_unlock_irqrestore(&gmux_disp_ref_lock, flags);
		gmux_schedule_dpms_sanitize(150);
		return 0;
	}
	spin_unlock_irqrestore(&gmux_disp_ref_lock, flags);
	if (!active)
		gmux_schedule_dpms_sanitize(150);
	return 0;
}

static struct kprobe gmux_amdgpu_kp = {
	.symbol_name = "amdgpu_pci_probe",
	.pre_handler = gmux_amdgpu_probe_pre,
};

static struct kprobe gmux_amdgpu_ip_kp = {
	.symbol_name = "amdgpu_device_ip_block_add",
	.pre_handler = gmux_amdgpu_ip_add_pre,
};

static struct kretprobe gmux_crtc_helper_krp = {
	.kp.symbol_name = "drm_crtc_helper_set_config",
	.entry_handler = gmux_crtc_helper_entry,
	.handler = gmux_crtc_helper_ret,
	.maxactive = 8,
};

static struct kretprobe gmux_disp_krp = {
	.kp.symbol_name = "amdgpu_display_crtc_set_config",
	.entry_handler = gmux_disp_set_config_entry,
	.handler = gmux_disp_set_config_ret,
	.data_size = sizeof(struct gmux_disp_probe_data),
	.maxactive = 8,
};

static void gmux_amdgpu_kp_arm(void)
{
	int ret;

	if (gmux_px_kp_armed)
		return;
	gmux_amdgpu_kp.addr = NULL;
	ret = register_kprobe(&gmux_amdgpu_kp);
	if (!ret) {
		gmux_px_kp_armed = true;
		pr_info("gmux-runpm: armed AMD_IS_PX probe hook for amdgpu\n");
	} else {
		pr_warn("gmux-runpm: failed to arm amdgpu_pci_probe kprobe (%d)\n", ret);
	}
}

static void gmux_amdgpu_kp_disarm(void)
{
	if (!gmux_px_kp_armed)
		return;
	unregister_kprobe(&gmux_amdgpu_kp);
	gmux_px_kp_armed = false;
}

static void gmux_amdgpu_ip_kp_arm(void)
{
	int ret;

	if (!skip_dgpu_codecs || gmux_ip_kp_armed)
		return;
	gmux_amdgpu_ip_kp.addr = NULL;
	ret = register_kprobe(&gmux_amdgpu_ip_kp);
	if (!ret) {
		gmux_ip_kp_armed = true;
	} else {
		pr_warn("gmux-runpm: failed to arm amdgpu_device_ip_block_add kprobe (%d)\n", ret);
	}
}

static void gmux_amdgpu_ip_kp_disarm(void)
{
	if (!gmux_ip_kp_armed)
		return;
	unregister_kprobe(&gmux_amdgpu_ip_kp);
	gmux_ip_kp_armed = false;
}

static int gmux_amdgpu_prepare_pre(struct kprobe *p, struct pt_regs *regs)
{
	struct drm_device *ddev = READ_ONCE(gmux_runpm_ddev);

	if (!ddev || (struct drm_device *)regs->di != ddev)
		return 0;
	gmux_clear_changing_switch_state(ddev, RPM_SUSPENDING);
	return 0;
}

static int gmux_amdgpu_resume_pre(struct kprobe *p, struct pt_regs *regs)
{
	struct drm_device *ddev = READ_ONCE(gmux_runpm_ddev);

	if (!ddev || (struct drm_device *)regs->di != ddev)
		return 0;
	gmux_clear_changing_switch_state(ddev, RPM_RESUMING);
	return 0;
}

static int gmux_rt_susp_ret(struct kretprobe_instance *ri, struct pt_regs *regs)
{
	struct drm_device *ddev = READ_ONCE(gmux_runpm_ddev);
	int ret = (int)regs_return_value(regs);

	/*
	 * Upstream amdgpu_pmops_runtime_suspend() (AMDGPU_RUNPM_PX) forgets to
	 * restore switch_power_state if prepare/suspend fails; restore ON here.
	 */
	if (ret != 0 && ddev &&
	    READ_ONCE(ddev->switch_power_state) == DRM_SWITCH_POWER_DYNAMIC_OFF)
		WRITE_ONCE(ddev->switch_power_state, DRM_SWITCH_POWER_ON);
	return 0;
}

static int gmux_si_dpm_pre_set_power_state_pre(struct kprobe *p,
						 struct pt_regs *regs)
{
	const struct gmux_dgpu_wait_quirk *q = gmux_get_dgpu_wait_quirk();
	u8 *adev = (u8 *)regs->di;
#if GMUX_SI_DPM_HAS_OFFSETS
	struct pci_dev *pdev = NULL;
	struct gmux_amd_clk_volt_limits dc, ac, target;
	u32 caps = 0, num_disp = 0;
	u8 ac_pwr = 0xff;
#endif

	if (!q || !adev)
		return 0;

#if GMUX_SI_DPM_HAS_OFFSETS
	if (copy_from_kernel_nofault(&pdev, adev + GMUX_AMD_OFF_PDEV, sizeof(pdev)) ||
	    !pdev)
		return 0;
	if (!pdev->bus ||
	    pdev->bus->number != q->bus ||
	    pdev->devfn != PCI_DEVFN(q->slot, q->fn) ||
	    (q->vendor && pdev->vendor != q->vendor))
		return 0;

	WRITE_ONCE(gmux_runpm_adev, adev);

	if (copy_from_kernel_nofault(&caps, adev + GMUX_AMD_OFF_PLATFORM_CAPS,
				     sizeof(caps)) ||
	    !(caps & GMUX_ATOM_PP_CAP_HWDC))
		return 0;
	if (copy_from_kernel_nofault(&dc, adev + GMUX_AMD_OFF_MAX_DC, sizeof(dc)) ||
	    copy_from_kernel_nofault(&ac, adev + GMUX_AMD_OFF_MAX_AC, sizeof(ac)) ||
	    copy_from_kernel_nofault(&num_disp, adev + GMUX_AMD_OFF_NUM_DISPLAY,
				     sizeof(num_disp)))
		return 0;
	copy_from_kernel_nofault(&ac_pwr, adev + GMUX_AMD_OFF_AC_POWER, 1);

	/* Strict sanity checks before ever touching amdgpu memory */
	if (ac.mclk < 80000 || ac.mclk > 200000 ||
	    ac.vddci < 800 || ac.vddci > 1250 ||
	    num_disp > 8)
		return 0;

	if (!gmux_si_orig_dc_valid) {
		if (dc.mclk < 15000 || dc.mclk > ac.mclk ||
		    dc.vddc < 700 || dc.vddc > 1300 ||
		    dc.vddci < 700 || dc.vddci > 1250)
			return 0;
		gmux_si_orig_dc = dc;
		gmux_si_orig_dc_valid = true;
	}

	if (si_dpm_fix_dc_mclk && num_disp > 0) {
		target = gmux_si_orig_dc;
		target.mclk = ac.mclk;
		target.vddci = ac.vddci;
		if (si_dpm_fix_dc_sclk && ac.sclk >= target.sclk && ac.sclk <= 150000)
			target.sclk = ac.sclk;
		if (gmux_si_orig_dc.vddc < 900 &&
		    ac.vddc >= 900 && ac.vddc <= 1300)
			target.vddc = 900;

		if (memcmp(&dc, &target, sizeof(target)) != 0) {
			memcpy(adev + GMUX_AMD_OFF_MAX_DC, &target, sizeof(target));
			gmux_si_dc_patched = true;
			if (!gmux_si_dc_logged) {
				gmux_si_dc_logged = true;
				pr_info("gmux-runpm: si_dpm DC limits %u/%u (%u/%u mV) -> %u/%u (%u/%u mV) [AC=%u/%u %u/%u mV, disp=%u, ac_pwr=%u, caps=0x%x]\n",
					gmux_si_orig_dc.sclk, gmux_si_orig_dc.mclk,
					gmux_si_orig_dc.vddc, gmux_si_orig_dc.vddci,
					target.sclk, target.mclk,
					target.vddc, target.vddci,
					ac.sclk, ac.mclk, ac.vddc, ac.vddci,
					num_disp, ac_pwr, caps);
			}
		}
	} else if (gmux_si_dc_patched &&
		   memcmp(&dc, &gmux_si_orig_dc, sizeof(dc)) != 0) {
		memcpy(adev + GMUX_AMD_OFF_MAX_DC, &gmux_si_orig_dc,
		       sizeof(gmux_si_orig_dc));
		gmux_si_dc_patched = false;
	}
#else
	/*
	 * Without BTF offsets we cannot patch DC limits, but capturing adev on
	 * the DMI-matched MacBookPro11,5 still lets S3 AC resync work cleanly.
	 */
	WRITE_ONCE(gmux_runpm_adev, adev);
#endif
	return 0;
}

static struct kprobe gmux_si_pre_kp = {
	.symbol_name = "si_dpm_pre_set_power_state",
	.pre_handler = gmux_si_dpm_pre_set_power_state_pre,
};

static struct kprobe gmux_dev_prepare_kp = {
	.symbol_name = "amdgpu_device_prepare",
	.pre_handler = gmux_amdgpu_prepare_pre,
};

static struct kprobe gmux_dev_resume_kp = {
	.symbol_name = "amdgpu_device_resume",
	.pre_handler = gmux_amdgpu_resume_pre,
};

static struct kretprobe gmux_rt_susp_krp = {
	.kp.symbol_name = "amdgpu_pmops_runtime_suspend",
	.handler = gmux_rt_susp_ret,
	.maxactive = 4,
};

static void gmux_disp_krp_arm(void)
{
	int ret;

	if (!gmux_dev_prepare_kp_armed) {
		gmux_dev_prepare_kp.addr = NULL;
		if (!register_kprobe(&gmux_dev_prepare_kp))
			gmux_dev_prepare_kp_armed = true;
	}
	if (!gmux_dev_resume_kp_armed) {
		gmux_dev_resume_kp.addr = NULL;
		if (!register_kprobe(&gmux_dev_resume_kp))
			gmux_dev_resume_kp_armed = true;
	}
	if (!gmux_rt_susp_krp_armed) {
		gmux_rt_susp_krp.kp.addr = NULL;
		if (!register_kretprobe(&gmux_rt_susp_krp))
			gmux_rt_susp_krp_armed = true;
	}
	if (gmux_dev_prepare_kp_armed && gmux_dev_resume_kp_armed &&
	    gmux_rt_susp_krp_armed)
		pr_info("gmux-runpm: armed DRM_SWITCH_POWER_CHANGING open-race guard\n");
	else
		pr_warn("gmux-runpm: partial DRM_SWITCH_POWER_CHANGING guard (prepare=%d resume=%d rt_susp=%d)\n",
			gmux_dev_prepare_kp_armed, gmux_dev_resume_kp_armed,
			gmux_rt_susp_krp_armed);

	if (!gmux_crtc_helper_krp_armed) {
		gmux_crtc_helper_krp.kp.addr = NULL;
		if (!register_kretprobe(&gmux_crtc_helper_krp))
			gmux_crtc_helper_krp_armed = true;
	}

	if (!gmux_si_pre_kp_armed &&
	    (GMUX_SI_DPM_HAS_OFFSETS || si_dpm_s3_ac_resync)) {
		gmux_si_pre_kp.addr = NULL;
		if (!register_kprobe(&gmux_si_pre_kp)) {
			gmux_si_pre_kp_armed = true;
			pr_info("gmux-runpm: armed si_dpm DC MCLK guard (btf_offsets=%d)\n",
				GMUX_SI_DPM_HAS_OFFSETS);
		}
	}

#if !IS_ENABLED(CONFIG_CFI) && !IS_ENABLED(CONFIG_CFI_CLANG)
	if (!gmux_acpi_event_fn) {
		struct kprobe tmp_kp = {
			.symbol_name = "amdgpu_pm_acpi_event_handler",
		};

		if (!register_kprobe(&tmp_kp)) {
			WRITE_ONCE(gmux_acpi_event_fn, (gmux_acpi_ev_fn_t)tmp_kp.addr);
			unregister_kprobe(&tmp_kp);
			pr_info("gmux-runpm: resolved amdgpu_pm_acpi_event_handler for S3 AC resync\n");
		}
	}
#endif

	if (gmux_disp_krp_armed)
		return;
	gmux_disp_krp.kp.addr = NULL;
	ret = register_kretprobe(&gmux_disp_krp);
	if (!ret) {
		gmux_disp_krp_armed = true;
		pr_info("gmux-runpm: armed amdgpu_display_crtc_set_config PM refcount guard\n");
	} else {
		pr_warn("gmux-runpm: failed to arm amdgpu_display_crtc_set_config kretprobe (%d)\n", ret);
	}
}

static void gmux_disp_krp_disarm(void)
{
	unsigned long flags;

	if (gmux_disp_krp_armed) {
		unregister_kretprobe(&gmux_disp_krp);
		gmux_disp_krp_armed = false;
	}
	if (gmux_crtc_helper_krp_armed) {
		unregister_kretprobe(&gmux_crtc_helper_krp);
		gmux_crtc_helper_krp_armed = false;
	}
	if (gmux_rt_susp_krp_armed) {
		unregister_kretprobe(&gmux_rt_susp_krp);
		gmux_rt_susp_krp_armed = false;
	}
	if (gmux_dev_resume_kp_armed) {
		unregister_kprobe(&gmux_dev_resume_kp);
		gmux_dev_resume_kp_armed = false;
	}
	if (gmux_dev_prepare_kp_armed) {
		unregister_kprobe(&gmux_dev_prepare_kp);
		gmux_dev_prepare_kp_armed = false;
	}
	if (gmux_si_pre_kp_armed) {
		unregister_kprobe(&gmux_si_pre_kp);
		gmux_si_pre_kp_armed = false;
	}
	WRITE_ONCE(gmux_acpi_event_fn, NULL);
	WRITE_ONCE(gmux_runpm_adev, NULL);
	WRITE_ONCE(gmux_need_ac_resync, false);
	gmux_si_orig_dc_valid = false;
	gmux_si_dc_patched = false;
	gmux_si_dc_logged = false;
	WRITE_ONCE(gmux_runpm_ddev, NULL);
	WRITE_ONCE(gmux_disp_active_task, NULL);
	WRITE_ONCE(gmux_disp_active_ddev, NULL);
	atomic_set(&gmux_disp_post_helper_cnt, -1);
	spin_lock_irqsave(&gmux_disp_ref_lock, flags);
	gmux_disp_ref_held = false;
	gmux_disp_leak_confirmed = false;
	spin_unlock_irqrestore(&gmux_disp_ref_lock, flags);
}

static int gmux_amdgpu_mod_notify(struct notifier_block *nb,
				  unsigned long action, void *data)
{
	struct module *mod = data;

	if (!mod || strcmp(mod->name, "amdgpu") != 0)
		return NOTIFY_DONE;

	if (action == MODULE_STATE_COMING) {
		gmux_px_applied = false;
		gmux_skipped_uvd = false;
		gmux_skipped_vce = false;
		gmux_autosuspend_tuned = false;
		gmux_edp_silenced = false;
		WRITE_ONCE(gmux_px_probing_task, NULL);
		gmux_amdgpu_kp_arm();
		gmux_amdgpu_ip_kp_arm();
		if (runpm_px)
			gmux_disp_krp_arm();
	} else if (action == MODULE_STATE_LIVE) {
		WRITE_ONCE(gmux_px_probing_task, NULL);
		gmux_amdgpu_ip_kp_disarm();
		if (gmux_skipped_uvd || gmux_skipped_vce)
			pr_info("gmux-runpm: skipped legacy dGPU codec IP blocks (%s%s%s; override: apple_gmux.skip_dgpu_codecs=0)\n",
				gmux_skipped_uvd ? "uvd_v3_1" : "",
				(gmux_skipped_uvd && gmux_skipped_vce) ? "+" : "",
				gmux_skipped_vce ? "vce_v1_0" : "");
		if (gmux_px_applied) {
			pr_info("gmux-runpm: enabled AMD_IS_PX runtime PM (DynOff/DynPwr), flags 0x%lx -> 0x%lx\n",
				gmux_px_old_flags, gmux_px_new_flags);
			gmux_amdgpu_kp_disarm();
			gmux_schedule_dpms_sanitize(300);
		} else {
			if (!runpm_px)
				gmux_amdgpu_kp_disarm();
			gmux_disp_krp_disarm();
		}
	} else if (action == MODULE_STATE_GOING) {
		gmux_px_applied = false;
		WRITE_ONCE(gmux_px_probing_task, NULL);
		gmux_amdgpu_ip_kp_disarm();
		gmux_amdgpu_kp_disarm();
		gmux_disp_krp_disarm();
		cancel_delayed_work_sync(&gmux_dpms_sanitize_work);
		gmux_edp_silenced = false;
	}

	return NOTIFY_DONE;
}

static struct notifier_block gmux_amdgpu_mod_nb = {
	.notifier_call = gmux_amdgpu_mod_notify,
	.priority = -100, /* run after kprobes/ftrace module setup */
};

static void gmux_runpm_hook_init(void)
{
	if ((!runpm_px && !skip_dgpu_codecs) || !gmux_get_dgpu_wait_quirk())
		return;
	if (!register_module_notifier(&gmux_amdgpu_mod_nb))
		gmux_mod_nb_registered = true;
}

static void gmux_runpm_hook_fini(void)
{
	gmux_px_applied = false;
	if (gmux_mod_nb_registered) {
		unregister_module_notifier(&gmux_amdgpu_mod_nb);
		gmux_mod_nb_registered = false;
	}
	WRITE_ONCE(gmux_px_probing_task, NULL);
	gmux_amdgpu_ip_kp_disarm();
	gmux_amdgpu_kp_disarm();
	gmux_disp_krp_disarm();
	cancel_delayed_work_sync(&gmux_dpms_sanitize_work);
}
#else
static inline void gmux_runpm_hook_init(void) {}
static inline void gmux_runpm_hook_fini(void) {}
#endif

static void gmux_power_uevent_work_fn(struct work_struct *work)
{
	struct apple_gmux_data *gmux_data =
		container_of(work, struct apple_gmux_data, power_uevent_work);
	char *envp[] = {
		"GMUX_EVENT=POWER",
		gmux_data->power_state == VGA_SWITCHEROO_ON ?
			"GMUX_POWER=ON" : "GMUX_POWER=OFF",
		NULL,
	};

	if (gmux_data->pnp)
		kobject_uevent_env(&gmux_data->pnp->dev.kobj, KOBJ_CHANGE, envp);
}

static bool gmux_dgpu_has_ext_connected(struct drm_device *ddev)
{
	struct drm_connector *conn;
	struct drm_connector_list_iter iter;
	bool found = false;

	mutex_lock(&ddev->mode_config.mutex);
	drm_connector_list_iter_begin(ddev, &iter);
	drm_for_each_connector_iter(conn, &iter) {
		if (conn->connector_type == DRM_MODE_CONNECTOR_eDP)
			continue;
		if (conn->status == connector_status_connected) {
			found = true;
			break;
		}
	}
	drm_connector_list_iter_end(&iter);
	mutex_unlock(&ddev->mode_config.mutex);
	return found;
}

static bool gmux_dgpu_has_crtc_enabled(struct drm_device *ddev)
{
	struct drm_crtc *crtc;
	bool active = false;

	drm_for_each_crtc(crtc, ddev) {
		if (crtc->enabled) {
			active = true;
			break;
		}
	}
	return active;
}

static void gmux_hotplug_work_fn(struct work_struct *work)
{
	struct apple_gmux_data *gmux_data =
		container_of(work, struct apple_gmux_data, hotplug_work);
	const struct gmux_dgpu_wait_quirk *q = gmux_get_dgpu_wait_quirk();
	bool forced = atomic_xchg(&gmux_data->force_probe, 0) != 0;
	u8 st = gmux_data->last_hotplug_status;
	char status_env[32];
	char *envp[] = {
		"GMUX_EVENT=HOTPLUG",
		status_env,
		NULL,
	};
	struct pci_dev *dgpu;
	struct drm_device *ddev;
	bool was_suspended;
	bool ext_now = false;
	bool changed = false;
	int ret;

	snprintf(status_env, sizeof(status_env), "GMUX_INT_STATUS=0x%02x", st);
	if (!forced && gmux_data->pnp)
		kobject_uevent_env(&gmux_data->pnp->dev.kobj, KOBJ_CHANGE, envp);

	if ((!forced && !hotplug_wake) || !q)
		return;

	/* Ignore spurious HPD pulses emitted during our own power transitions */
	if (!forced && gmux_data->last_power_change_jiffies &&
	    time_before(jiffies, gmux_data->last_power_change_jiffies + msecs_to_jiffies(800))) {
		pr_debug("gmux-hotplug: ignoring HPD bounce right after power transition (status=0x%02x)\n", st);
		return;
	}

	dgpu = pci_get_domain_bus_and_slot(0, q->bus, PCI_DEVFN(q->slot, q->fn));
	if (!dgpu)
		return;

	if (!pm_runtime_enabled(&dgpu->dev)) {
		pci_dev_put(dgpu);
		return;
	}

	was_suspended = pm_runtime_suspended(&dgpu->dev);
	pr_info("gmux-hotplug: %s (status=0x%02x, %s), probing %s via runtime PM\n",
		forced ? "manual probe" : "external HPD",
		st, was_suspended ? "suspended->wake" : "active", pci_name(dgpu));

	atomic_inc(&gmux_data->hotplug_in_progress);
	ret = pm_runtime_get_sync(&dgpu->dev);
	if (ret < 0) {
		pr_warn("gmux-hotplug: pm_runtime_get_sync(%s) failed: %d\n",
			pci_name(dgpu), ret);
		pm_runtime_put_noidle(&dgpu->dev);
		atomic_dec(&gmux_data->hotplug_in_progress);
		pci_dev_put(dgpu);
		return;
	}

	if (dgpu->driver) {
		ddev = pci_get_drvdata(dgpu);
		if (ddev && ddev->dev == &dgpu->dev) {
			if (was_suspended) {
				/*
				 * amdgpu_pmops_runtime_resume() already ran
				 * drm_helper_hpd_irq_event() and emitted HOTPLUG=1.
				 * If an external display is already detected, skip extra
				 * sleeps/probes so the compositor gets mode_config.mutex
				 * immediately. Otherwise probe immediately (0 ms delay)
				 * with progressive retries for slower Thunderbolt docks.
				 */
				ext_now = gmux_dgpu_has_ext_connected(ddev);
				if (!ext_now) {
					changed = drm_helper_hpd_irq_event(ddev);
					ext_now = gmux_dgpu_has_ext_connected(ddev);
					if (!changed && !ext_now) {
						msleep(200);
						changed = drm_helper_hpd_irq_event(ddev);
						ext_now = gmux_dgpu_has_ext_connected(ddev);
					}
					if (!changed && !ext_now) {
						msleep(350);
						changed = drm_helper_hpd_irq_event(ddev);
						ext_now = gmux_dgpu_has_ext_connected(ddev);
					}
				}
				if (!changed && ext_now && !gmux_dgpu_has_crtc_enabled(ddev)) {
					drm_kms_helper_hotplug_event(ddev);
					changed = true;
					pr_info("gmux-hotplug: forced HOTPLUG uevent to light up display (ext=%d)\n",
						ext_now);
				}
			} else {
				/* Already active (unplug or 2nd display): probe quickly */
				msleep(30);
				changed = drm_helper_hpd_irq_event(ddev);
				ext_now = gmux_dgpu_has_ext_connected(ddev);
				if (!changed && ext_now) {
					msleep(150);
					changed = drm_helper_hpd_irq_event(ddev);
					ext_now = gmux_dgpu_has_ext_connected(ddev);
					if (!changed && ext_now) {
						msleep(350);
						changed = drm_helper_hpd_irq_event(ddev);
						ext_now = gmux_dgpu_has_ext_connected(ddev);
					}
				}
				/*
				 * If amdgpu already flipped connector status before our poll ran
				 * (changed==0) while compositor CRTC state disagrees (either dead
				 * CRTC still enabled after unplug, or newly connected monitor
				 * still unlit after fast replug), emit an immediate hotplug uevent.
				 */
				if (!changed &&
				    ((!ext_now && gmux_dgpu_has_crtc_enabled(ddev)) ||
				     (ext_now && !gmux_dgpu_has_crtc_enabled(ddev)))) {
					drm_kms_helper_hotplug_event(ddev);
					changed = true;
					pr_info("gmux-hotplug: forced HOTPLUG uevent to sync CRTC (ext=%d)\n",
						ext_now);
				}
			}
			pr_info("gmux-hotplug: done (status=0x%02x, changed=%d, ext=%d)\n",
				st, changed, ext_now);
		}
	}

	atomic_dec(&gmux_data->hotplug_in_progress);
#if IS_ENABLED(CONFIG_KPROBES) && defined(CONFIG_X86_64)
	if (!ext_now || (si_dpm_s3_ac_resync && READ_ONCE(gmux_need_ac_resync)))
		gmux_schedule_dpms_sanitize(400);
#else
	if (!ext_now)
		gmux_schedule_dpms_sanitize(400);
#endif
	if (was_suspended || ext_now)
		pm_runtime_mark_last_busy(&dgpu->dev);
	pm_runtime_put_autosuspend(&dgpu->dev);
	pci_dev_put(dgpu);
}

static int gmux_probe_displays_set(const char *val, const struct kernel_param *kp)
{
	bool trigger = false;
	int ret;

	ret = kstrtobool(val, &trigger);
	if (ret)
		return ret;
	if (!trigger || !apple_gmux_data || !gmux_get_dgpu_wait_quirk())
		return 0;

	apple_gmux_data->last_hotplug_status = GMUX_INTERRUPT_STATUS_HOTPLUG;
	atomic_set(&apple_gmux_data->force_probe, 1);
	schedule_work(&apple_gmux_data->hotplug_work);
	return 0;
}

static const struct kernel_param_ops gmux_probe_displays_ops = {
	.set = gmux_probe_displays_set,
};

module_param_cb(probe_displays, &gmux_probe_displays_ops, NULL, 0200);
MODULE_PARM_DESC(probe_displays, "Write 1 to wake quirked dGPU and run a kernel DRM hotplug probe for external displays");

static int gmux_set_power_state(enum vga_switcheroo_client_id id,
				enum vga_switcheroo_state state)
{
	if (id == VGA_SWITCHEROO_IGD)
		return 0;

	return gmux_set_discrete_state(apple_gmux_data, state);
}

static enum vga_switcheroo_client_id gmux_get_client_id(struct pci_dev *pdev)
{
	/*
	 * Early Macbook Pros with switchable graphics use nvidia
	 * integrated graphics. Hardcode that the 9400M is integrated.
	 */
	if (pdev->vendor == PCI_VENDOR_ID_INTEL)
		return VGA_SWITCHEROO_IGD;
	else if (pdev->vendor == PCI_VENDOR_ID_NVIDIA &&
		 pdev->device == 0x0863)
		return VGA_SWITCHEROO_IGD;
	else
		return VGA_SWITCHEROO_DIS;
}

static const struct vga_switcheroo_handler gmux_handler_no_ddc = {
	.switchto = gmux_switchto,
	.power_state = gmux_set_power_state,
	.get_client_id = gmux_get_client_id,
};

static const struct vga_switcheroo_handler gmux_handler_ddc = {
	.switchto = gmux_switchto,
	.switch_ddc = gmux_switch_ddc,
	.power_state = gmux_set_power_state,
	.get_client_id = gmux_get_client_id,
};

static const struct apple_gmux_config apple_gmux_pio = {
	.read8 = &gmux_pio_read8,
	.write8 = &gmux_pio_write8,
	.read32 = &gmux_pio_read32,
	.write32 = &gmux_pio_write32,
	.gmux_handler = &gmux_handler_ddc,
	.handler_flags = VGA_SWITCHEROO_CAN_SWITCH_DDC,
	.resource_type = IORESOURCE_IO,
	.read_version_as_u32 = false,
	.name = "classic"
};

static const struct apple_gmux_config apple_gmux_index = {
	.read8 = &gmux_index_read8,
	.write8 = &gmux_index_write8,
	.read32 = &gmux_index_read32,
	.write32 = &gmux_index_write32,
	.gmux_handler = &gmux_handler_no_ddc,
	.handler_flags = VGA_SWITCHEROO_NEEDS_EDP_CONFIG,
	.resource_type = IORESOURCE_IO,
	.read_version_as_u32 = true,
	.name = "indexed"
};

static const struct apple_gmux_config apple_gmux_mmio = {
	.read8 = &gmux_mmio_read8,
	.write8 = &gmux_mmio_write8,
	.read32 = &gmux_mmio_read32,
	.write32 = &gmux_mmio_write32,
	.gmux_handler = &gmux_handler_no_ddc,
	.handler_flags = VGA_SWITCHEROO_NEEDS_EDP_CONFIG,
	.resource_type = IORESOURCE_MEM,
	.read_version_as_u32 = true,
	.name = "T2"
};


/**
 * DOC: Interrupt
 *
 * gmux is also connected to a GPIO pin of the southbridge and thereby is able
 * to trigger an ACPI GPE. ACPI name GMGP holds this GPIO pin's number. On the
 * MBP5 2008/09 it's GPIO pin 22 of the Nvidia MCP79, on following generations
 * it's GPIO pin 6 of the Intel PCH, on MMIO gmux's it's pin 21.
 *
 * The GPE merely signals that an interrupt occurred, the actual type of event
 * is identified by reading a gmux register.
 *
 * In addition to the GMGP name, gmux's ACPI device also has two methods GMSP
 * and GMLV. GMLV likely means "GMUX Level", and reads the value of the GPIO,
 * while GMSP likely means "GMUX Set Polarity", and seems to write to the GPIO's
 * value. On newer Macbooks (This was introduced with or sometime before the
 * MacBookPro14,3), the ACPI GPE method differentiates between the OS type: On
 * Darwin, only a notification is signaled, whereas on other OSes, the GPIO's
 * value is read and then inverted.
 *
 * Because Linux masquerades as Darwin, it ends up in the notification-only code
 * path. On MMIO gmux's, this seems to lead to us being unable to clear interrupts,
 * unless we call GMSP(0). Without this, there is a flood of status=0 interrupts
 * that can't be cleared. This issue seems to be unique to MMIO gmux's.
 */

static inline void gmux_disable_interrupts(struct apple_gmux_data *gmux_data)
{
	gmux_write8(gmux_data, GMUX_PORT_INTERRUPT_ENABLE,
		    GMUX_INTERRUPT_DISABLE);
}

static inline void gmux_enable_interrupts(struct apple_gmux_data *gmux_data)
{
	gmux_write8(gmux_data, GMUX_PORT_INTERRUPT_ENABLE,
		    GMUX_INTERRUPT_ENABLE);
}

static inline u8 gmux_interrupt_get_status(struct apple_gmux_data *gmux_data)
{
	return gmux_read8(gmux_data, GMUX_PORT_INTERRUPT_STATUS);
}

static void gmux_clear_interrupts(struct apple_gmux_data *gmux_data)
{
	u8 status;

	/* to clear interrupts write back current status */
	status = gmux_interrupt_get_status(gmux_data);
	gmux_write8(gmux_data, GMUX_PORT_INTERRUPT_STATUS, status);
	/* Prevent flood of status=0 interrupts */
	if (gmux_data->config == &apple_gmux_mmio)
		acpi_execute_simple_method(gmux_data->dhandle, "GMSP", 0);
}

static void gmux_notify_handler(acpi_handle device, u32 value, void *context)
{
	u8 status;
	struct pnp_dev *pnp = (struct pnp_dev *)context;
	struct apple_gmux_data *gmux_data = pnp_get_drvdata(pnp);

	status = gmux_interrupt_get_status(gmux_data);
	gmux_disable_interrupts(gmux_data);
	pr_debug("Notify handler called: status %d\n", status);

	gmux_clear_interrupts(gmux_data);
	gmux_enable_interrupts(gmux_data);

	if (status & GMUX_INTERRUPT_STATUS_POWER)
		complete(&gmux_data->powerchange_done);

	if ((status & GMUX_INTERRUPT_STATUS_HOTPLUG) &&
	    !atomic_read(&gmux_data->in_power_switch)) {
		gmux_data->last_hotplug_status = status;
		schedule_work(&gmux_data->hotplug_work);
	}
}

/**
 * DOC: Debugfs Interface
 *
 * gmux ports can be accessed from userspace as a debugfs interface. For example:
 *
 * # echo 4 > /sys/kernel/debug/apple_gmux/selected_port
 * # cat /sys/kernel/debug/apple_gmux/selected_port_data | xxd -p
 * 00000005
 *
 * Reads 4 bytes from port 4 (GMUX_PORT_VERSION_MAJOR).
 *
 * 1 and 4 byte writes are also allowed.
 */

static ssize_t gmux_selected_port_data_write(struct file *file,
		const char __user *userbuf, size_t count, loff_t *ppos)
{
	struct apple_gmux_data *gmux_data = file->private_data;

	if (*ppos)
		return -EINVAL;

	if (count == 1) {
		u8 data;

		if (copy_from_user(&data, userbuf, 1))
			return -EFAULT;

		gmux_write8(gmux_data, gmux_data->selected_port, data);
	} else if (count == 4) {
		u32 data;

		if (copy_from_user(&data, userbuf, 4))
			return -EFAULT;

		gmux_write32(gmux_data, gmux_data->selected_port, data);
	} else
		return -EINVAL;

	return count;
}

static ssize_t gmux_selected_port_data_read(struct file *file,
		char __user *userbuf, size_t count, loff_t *ppos)
{
	struct apple_gmux_data *gmux_data = file->private_data;
	u32 data;

	data = gmux_read32(gmux_data, gmux_data->selected_port);

	return simple_read_from_buffer(userbuf, count, ppos, &data, sizeof(data));
}

static const struct file_operations gmux_port_data_ops = {
	.open = simple_open,
	.write = gmux_selected_port_data_write,
	.read = gmux_selected_port_data_read
};

static void gmux_init_debugfs(struct apple_gmux_data *gmux_data)
{
	gmux_data->debug_dentry = debugfs_create_dir(KBUILD_MODNAME, NULL);

	debugfs_create_u8("selected_port", 0644, gmux_data->debug_dentry,
			&gmux_data->selected_port);
	debugfs_create_file("selected_port_data", 0644, gmux_data->debug_dentry,
			gmux_data, &gmux_port_data_ops);
}

static void gmux_fini_debugfs(struct apple_gmux_data *gmux_data)
{
	debugfs_remove_recursive(gmux_data->debug_dentry);
}

static int gmux_suspend(struct device *dev)
{
	struct pnp_dev *pnp = to_pnp_dev(dev);
	struct apple_gmux_data *gmux_data = pnp_get_drvdata(pnp);

	gmux_disable_interrupts(gmux_data);
	cancel_work_sync(&gmux_data->hotplug_work);
	cancel_work_sync(&gmux_data->power_uevent_work);
	return 0;
}

static int gmux_resume(struct device *dev)
{
	struct pnp_dev *pnp = to_pnp_dev(dev);
	struct apple_gmux_data *gmux_data = pnp_get_drvdata(pnp);

	gmux_data->s3_resumed = true;
	gmux_enable_interrupts(gmux_data);
	gmux_write_switch_state(gmux_data);
	if (gmux_data->power_state == VGA_SWITCHEROO_OFF)
		gmux_set_discrete_state(gmux_data, gmux_data->power_state);
	gmux_on_s3_resume();
	return 0;
}

static int is_thunderbolt(struct device *dev, void *data)
{
	return to_pci_dev(dev)->is_thunderbolt;
}

static int gmux_probe(struct pnp_dev *pnp, const struct pnp_device_id *id)
{
	struct apple_gmux_data *gmux_data;
	struct resource *res;
	struct backlight_device *bdev = NULL;
	u8 ver_major, ver_minor, ver_release;
	bool register_bdev = true;
	int ret = -ENXIO;
	acpi_status status;
	unsigned long long gpe;
	enum apple_gmux_type type;
	u32 version;

	if (apple_gmux_data)
		return -EBUSY;

	if (!apple_gmux_detect(pnp, &type)) {
		pr_info("gmux device not present\n");
		return -ENODEV;
	}

	gmux_data = kzalloc(sizeof(*gmux_data), GFP_KERNEL);
	if (!gmux_data)
		return -ENOMEM;
	gmux_data->pnp = pnp;
	INIT_WORK(&gmux_data->hotplug_work, gmux_hotplug_work_fn);
	INIT_WORK(&gmux_data->power_uevent_work, gmux_power_uevent_work_fn);
	atomic_set(&gmux_data->in_power_switch, 0);
	pnp_set_drvdata(pnp, gmux_data);

	switch (type) {
	case APPLE_GMUX_TYPE_MMIO:
		gmux_data->config = &apple_gmux_mmio;
		mutex_init(&gmux_data->index_lock);

		res = pnp_get_resource(pnp, IORESOURCE_MEM, 0);
		gmux_data->iostart = res->start;
		/* Although the ACPI table only allocates 8 bytes, we need 16. */
		gmux_data->iolen = 16;
		if (!request_mem_region(gmux_data->iostart, gmux_data->iolen,
					"Apple gmux")) {
			pr_err("gmux I/O already in use\n");
			goto err_free;
		}
		gmux_data->iomem_base = ioremap(gmux_data->iostart, gmux_data->iolen);
		if (!gmux_data->iomem_base) {
			pr_err("couldn't remap gmux mmio region");
			goto err_release;
		}
		goto get_version;
	case APPLE_GMUX_TYPE_INDEXED:
		gmux_data->config = &apple_gmux_index;
		mutex_init(&gmux_data->index_lock);
		break;
	case APPLE_GMUX_TYPE_PIO:
		gmux_data->config = &apple_gmux_pio;
		break;
	}

	res = pnp_get_resource(pnp, IORESOURCE_IO, 0);
	gmux_data->iostart = res->start;
	gmux_data->iolen = resource_size(res);

	if (!request_region(gmux_data->iostart, gmux_data->iolen,
			    "Apple gmux")) {
		pr_err("gmux I/O already in use\n");
		goto err_free;
	}

get_version:
	if (gmux_data->config->read_version_as_u32) {
		version = gmux_read32(gmux_data, GMUX_PORT_VERSION_MAJOR);
		ver_major = (version >> 24) & 0xff;
		ver_minor = (version >> 16) & 0xff;
		ver_release = (version >> 8) & 0xff;
	} else {
		ver_major = gmux_read8(gmux_data, GMUX_PORT_VERSION_MAJOR);
		ver_minor = gmux_read8(gmux_data, GMUX_PORT_VERSION_MINOR);
		ver_release = gmux_read8(gmux_data, GMUX_PORT_VERSION_RELEASE);
	}
	pr_info("Found gmux version %d.%d.%d [%s]\n", ver_major, ver_minor,
		ver_release, gmux_data->config->name);

#if IS_REACHABLE(CONFIG_ACPI_VIDEO)
	register_bdev = acpi_video_get_backlight_type() == acpi_backlight_apple_gmux;
#endif
	if (register_bdev) {
		struct backlight_properties props = {
			.type = BACKLIGHT_PLATFORM,
		};
		u32 max_brightness;

		/*
		 * Some iMacs incorrectly report 0x03ff as the maximum
		 * brightness even though the firmware accepts 0xffff at boot.
		 * Use the full brightness range for all MMIO gmux devices.
		 */
		if (type == APPLE_GMUX_TYPE_MMIO)
			max_brightness = MMIO_GMUX_MAX_BRIGHTNESS;
		else
			max_brightness = gmux_read32(gmux_data, GMUX_PORT_MAX_BRIGHTNESS);

		/*
		 * Keep the maximum brightness below 2^24 for compatibility with
		 * older gmux versions.
		 */
		if (max_brightness > GMUX_MAX_BRIGHTNESS) {
			dev_warn(&pnp->dev,
				 "Maximum brightness %#x exceeds limit, capping to %#x\n",
				 max_brightness, GMUX_MAX_BRIGHTNESS);
			max_brightness = GMUX_MAX_BRIGHTNESS;
		}
		props.max_brightness = max_brightness;

		bdev = backlight_device_register("gmux_backlight", &pnp->dev,
						 gmux_data, &gmux_bl_ops, &props);
		if (IS_ERR(bdev)) {
			ret = PTR_ERR(bdev);
			goto err_unmap;
		}

		gmux_data->bdev = bdev;
		bdev->props.brightness = gmux_get_brightness(bdev);
		backlight_update_status(bdev);
	}

	gmux_data->power_state = VGA_SWITCHEROO_ON;

	gmux_data->dhandle = ACPI_HANDLE(&pnp->dev);
	if (!gmux_data->dhandle) {
		pr_err("Cannot find acpi handle for pnp device %s\n",
		       dev_name(&pnp->dev));
		ret = -ENODEV;
		goto err_notify;
	}

	status = acpi_evaluate_integer(gmux_data->dhandle, "GMGP", NULL, &gpe);
	if (ACPI_SUCCESS(status)) {
		gmux_data->gpe = (int)gpe;

		status = acpi_install_notify_handler(gmux_data->dhandle,
						     ACPI_DEVICE_NOTIFY,
						     &gmux_notify_handler, pnp);
		if (ACPI_FAILURE(status)) {
			pr_err("Install notify handler failed: %s\n",
			       acpi_format_exception(status));
			ret = -ENODEV;
			goto err_notify;
		}

		status = acpi_enable_gpe(NULL, gmux_data->gpe);
		if (ACPI_FAILURE(status)) {
			pr_err("Cannot enable gpe: %s\n",
			       acpi_format_exception(status));
			goto err_enable_gpe;
		}
	} else {
		pr_warn("No GPE found for gmux\n");
		gmux_data->gpe = -1;
	}

	/*
	 * If Thunderbolt is present, the external DP port is not fully
	 * switchable. Force its AUX channel to the discrete GPU and keep
	 * switch_state_external synced so force_igd/resume never flip it back.
	 */
	gmux_data->external_switchable =
		!bus_for_each_dev(&pci_bus_type, NULL, NULL, is_thunderbolt);
	if (!gmux_data->external_switchable) {
		gmux_data->switch_state_external = VGA_SWITCHEROO_DIS;
		gmux_write8(gmux_data, GMUX_PORT_SWITCH_EXTERNAL, 3);
	}

	apple_gmux_data = gmux_data;
	init_completion(&gmux_data->powerchange_done);
	gmux_enable_interrupts(gmux_data);
	if (force_igd) {
		struct pci_dev *igpu;

		igpu = pci_get_domain_bus_and_slot(0, 0, PCI_DEVFN(2, 0));
		if (igpu) {
			pr_info("Switching to IGD\n");
			gmux_switchto(VGA_SWITCHEROO_IGD);
			vga_set_default_device(igpu);
			pci_dev_put(igpu);
		} else {
			pr_err("force_igd is true, but couldn't find iGPU at 00:02.0! Is apple-set-os working?\n");
		}
	}
	gmux_read_switch_state(gmux_data);
	if (gmux_get_dgpu_wait_quirk())
		gmux_capture_dgpu_pci_states(gmux_data, gmux_get_dgpu_wait_quirk());

	/*
	 * Retina MacBook Pros cannot switch the panel's AUX separately
	 * and need eDP pre-calibration. They are distinguishable from
	 * pre-retinas by having an "indexed" or "T2" gmux.
	 *
	 * Pre-retina MacBook Pros can switch the panel's DDC separately.
	 */
	ret = vga_switcheroo_register_handler(gmux_data->config->gmux_handler,
			gmux_data->config->handler_flags);
	if (ret) {
		pr_err("Failed to register vga_switcheroo handler\n");
		goto err_register_handler;
	}

	gmux_runpm_hook_init();
	gmux_init_debugfs(gmux_data);
	return 0;

err_register_handler:
	gmux_disable_interrupts(gmux_data);
	apple_gmux_data = NULL;
	if (gmux_data->gpe >= 0)
		acpi_disable_gpe(NULL, gmux_data->gpe);
err_enable_gpe:
	if (gmux_data->gpe >= 0)
		acpi_remove_notify_handler(gmux_data->dhandle,
					   ACPI_DEVICE_NOTIFY,
					   &gmux_notify_handler);
err_notify:
	backlight_device_unregister(bdev);
err_unmap:
	if (gmux_data->iomem_base)
		iounmap(gmux_data->iomem_base);
err_release:
	if (gmux_data->config->resource_type == IORESOURCE_MEM)
		release_mem_region(gmux_data->iostart, gmux_data->iolen);
	else
		release_region(gmux_data->iostart, gmux_data->iolen);
err_free:
	kfree(gmux_data);
	return ret;
}

static void gmux_remove(struct pnp_dev *pnp)
{
	struct apple_gmux_data *gmux_data = pnp_get_drvdata(pnp);

	vga_switcheroo_unregister_handler();
	gmux_disable_interrupts(gmux_data);
	if (gmux_data->gpe >= 0) {
		acpi_disable_gpe(NULL, gmux_data->gpe);
		acpi_remove_notify_handler(gmux_data->dhandle,
					   ACPI_DEVICE_NOTIFY,
					   &gmux_notify_handler);
	}
	cancel_work_sync(&gmux_data->hotplug_work);
	cancel_work_sync(&gmux_data->power_uevent_work);
	gmux_runpm_hook_fini();
	gmux_fini_debugfs(gmux_data);

	backlight_device_unregister(gmux_data->bdev);

	if (gmux_data->iomem_base) {
		iounmap(gmux_data->iomem_base);
		release_mem_region(gmux_data->iostart, gmux_data->iolen);
	} else
		release_region(gmux_data->iostart, gmux_data->iolen);
	kfree(gmux_data->dgpu_saved_state);
	kfree(gmux_data->aud_saved_state);
	apple_gmux_data = NULL;
	kfree(gmux_data);
}

static const struct pnp_device_id gmux_device_ids[] = {
	{ .id = GMUX_ACPI_HID },
	{ }
};

static const struct dev_pm_ops gmux_dev_pm_ops = {
	.suspend = gmux_suspend,
	.resume = gmux_resume,
};

static struct pnp_driver gmux_pnp_driver = {
	.name		= "apple-gmux",
	.probe		= gmux_probe,
	.remove		= gmux_remove,
	.id_table	= gmux_device_ids,
	.driver		= {
			.pm = &gmux_dev_pm_ops,
	},
};

module_pnp_driver(gmux_pnp_driver);
MODULE_AUTHOR("Seth Forshee <seth.forshee@canonical.com>");
MODULE_DESCRIPTION("Apple Gmux Driver");
MODULE_LICENSE("GPL");
MODULE_DEVICE_TABLE(pnp, gmux_device_ids);
