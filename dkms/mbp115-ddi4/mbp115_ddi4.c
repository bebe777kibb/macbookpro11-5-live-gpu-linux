// SPDX-License-Identifier: GPL-2.0-only
/*
 * mbp115_ddi4 - Set DDI_A_4_LANES on Intel Haswell (00:02.0) before i915 loads
 *
 * Workaround for missing upstream DMI quirk in Linux <= 7.3:
 *   "drm/i915/ddi: add DDI A force 4 lanes quirk for Apple MacBookPro11,5"
 *
 * When MacBookPro11,5 boots via Apple EFI on the discrete AMD GPU, firmware
 * never initializes Intel DDI Port A and leaves bit 4 (DDI_A_4_LANES) unset in
 * DDI_BUF_CTL_A (MMIO offset 0x64000). Without it, i915 caps Port A to 2 lanes
 * (4.32 Gbps), rejects the 2880x1800@60Hz Retina panel (8.1 Gbps) with
 * MODE_CLOCK_HIGH, and leaves the screen completely black.
 */

#include <linux/dmi.h>
#include <linux/io.h>
#include <linux/module.h>
#include <linux/pci.h>

#define INTEL_VENDOR_ID      0x8086
#define CRYSTALWELL_IGD_ID   0x0d26
#define DDI_BUF_CTL_A_OFF    0x64000
#define DDI_A_4_LANES_BIT    (1U << 4)

static int __init mbp115_ddi4_init(void)
{
	struct pci_dev *pdev;
	resource_size_t bar0;
	void __iomem *reg;
	u16 cmd = 0;
	bool enabled_here = false;
	u32 before, after;
	int ret;

	if (!dmi_match(DMI_PRODUCT_NAME, "MacBookPro11,5"))
		return 0;

	pdev = pci_get_domain_bus_and_slot(0, 0, PCI_DEVFN(2, 0));
	if (!pdev) {
		pr_warn("mbp115_ddi4: Intel iGPU 0000:00:02.0 not found\n");
		return 0;
	}

	if (pdev->vendor != INTEL_VENDOR_ID || pdev->device != CRYSTALWELL_IGD_ID) {
		pr_warn("mbp115_ddi4: unexpected PCI ID %04x:%04x, skipping\n",
			pdev->vendor, pdev->device);
		pci_dev_put(pdev);
		return 0;
	}

	if (pdev->driver) {
		pr_info("mbp115_ddi4: 0000:00:02.0 already bound to %s, skipping\n",
			pdev->driver->name);
		pci_dev_put(pdev);
		return 0;
	}

	pci_read_config_word(pdev, PCI_COMMAND, &cmd);
	if (!(cmd & PCI_COMMAND_MEMORY)) {
		ret = pci_enable_device_mem(pdev);
		if (ret) {
			pr_warn("mbp115_ddi4: pci_enable_device_mem failed (%d)\n", ret);
			pci_dev_put(pdev);
			return 0;
		}
		enabled_here = true;
	}

	bar0 = pci_resource_start(pdev, 0);
	if (!bar0 || pci_resource_len(pdev, 0) < DDI_BUF_CTL_A_OFF + 4) {
		pr_warn("mbp115_ddi4: invalid BAR0\n");
		goto out_put;
	}

	reg = ioremap(bar0 + DDI_BUF_CTL_A_OFF, 4);
	if (!reg) {
		pr_warn("mbp115_ddi4: ioremap failed\n");
		goto out_put;
	}

	before = readl(reg);
	if (before == 0xffffffffU) {
		pr_warn("mbp115_ddi4: BAR0 read 0xffffffff (powered off?), skipping\n");
	} else if (before & DDI_A_4_LANES_BIT) {
		pr_info("mbp115_ddi4: DDI_BUF_CTL_A already has 4 lanes (0x%08x)\n", before);
	} else {
		writel(before | DDI_A_4_LANES_BIT, reg);
		after = readl(reg);
		pr_info("mbp115_ddi4: forced DDI_A_4_LANES: 0x%08x -> 0x%08x\n",
			before, after);
	}

	iounmap(reg);

out_put:
	if (enabled_here)
		pci_disable_device(pdev);
	pci_dev_put(pdev);
	return 0;
}

static void __exit mbp115_ddi4_exit(void)
{
}

module_init(mbp115_ddi4_init);
module_exit(mbp115_ddi4_exit);

MODULE_LICENSE("GPL");
MODULE_AUTHOR("MacBookPro11,5 Linux Fix");
MODULE_DESCRIPTION("Force DDI_A_4_LANES on Apple MacBookPro11,5 before i915 init");
MODULE_VERSION("1.0");
