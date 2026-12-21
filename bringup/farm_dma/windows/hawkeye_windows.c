// SPDX-License-Identifier: GPL-2.0-only
/*
 * Linux skips class-zero devices during normal PCI resource sorting.
 * On the reserved Farm bus only, ask the kernel to allocate the known
 * missing resources. No address arguments, MMIO, decode or bus mastering.
 * Linux releases these allocations when this temporary endpoint is removed.
 */
#include <linux/module.h>
#include <linux/pci.h>
#include <linux/sizes.h>

static bool empty_bar(struct pci_dev *dev, int i, unsigned int size, bool wide)
{
	struct resource *res = &dev->resource[i];
	unsigned long flags = IORESOURCE_MEM | IORESOURCE_SIZEALIGN;
	u32 value, attr = wide ? PCI_BASE_ADDRESS_MEM_TYPE_64 | PCI_BASE_ADDRESS_MEM_PREFETCH : 0;

	if (wide)
		flags |= IORESOURCE_MEM_64 | IORESOURCE_PREFETCH;
	return !res->parent && !res->child && !res->start && resource_size(res) == size &&
	       (res->flags & ~IORESOURCE_UNSET) == (flags | attr) &&
	       !pci_read_config_dword(dev, PCI_BASE_ADDRESS_0 + i * 4, &value) && value == attr;
}

static bool link_ok(struct pci_dev *dev)
{
	u16 status;

	return pci_is_pcie(dev) &&
	       !pcie_capability_read_word(dev, PCI_EXP_LNKSTA, &status) &&
	       (status & (PCI_EXP_LNKSTA_CLS | PCI_EXP_LNKSTA_NLW | PCI_EXP_LNKSTA_LT)) ==
	       (PCI_EXP_LNKSTA_CLS_8_0GB | PCI_EXP_LNKSTA_NLW_X8);
}

static int assign_windows(struct pci_dev *dev)
{
	struct pci_dev *port = pci_upstream_bridge(dev);
	bool dma = dev->device == 0xe001;
	int i, rc;
	u32 live;
	u16 command;

	if (!port || strcmp(pci_name(port), "0000:00:01.1") ||
	    port->vendor != 0x8086 || port->device != 0x1905 ||
	    pci_read_config_dword(port, PCI_VENDOR_ID, &live) || live != 0x19058086 ||
	    !list_is_singular(&dev->bus->devices) || !link_ok(port) || !link_ok(dev) ||
	    strcmp(pci_name(dev), "0000:02:00.0") || dev->vendor != 0x1172 ||
	    (!dma && dev->device != 0xa148) || dev->class >> 8 ||
	    pci_read_config_dword(dev, PCI_VENDOR_ID, &live) ||
	    live != (((u32)dev->device << 16) | 0x1172) ||
	    pci_read_config_dword(dev, PCI_CLASS_REVISION, &live) || live >> 16 ||
	    dev->dev.driver || atomic_read(&dev->enable_cnt) || dev->is_busmaster ||
	    pci_read_config_word(dev, PCI_COMMAND, &command) || command)
		return -ENODEV;

	/* Verify all BARs, including high dwords and unused placeholders. */
	for (i = 0; i < PCI_STD_NUM_BARS; i++) {
		if ((dma && (i == 0 || i == 4)) || (!dma && i == 2)) {
			if (!empty_bar(dev, i, dma ? (i ? SZ_32K : SZ_512) : SZ_4K, dma))
				return -EINVAL;
		} else if (pci_resource_len(dev, i) ||
			   pci_read_config_dword(dev, PCI_BASE_ADDRESS_0 + i * 4, &live) || live) {
			return -EINVAL;
		}
	}
	if (!dma)
		return pci_assign_resource(dev, 2);
	rc = pci_assign_resource(dev, 4);
	return rc ? rc : pci_assign_resource(dev, 0);
}

static int __init windows_init(void)
{
	struct pci_dev *dev;
	int rc = -ENODEV;

	pci_lock_rescan_remove();
	dev = pci_get_domain_bus_and_slot(0, 2, PCI_DEVFN(0, 0));
	if (dev) {
		device_lock(&dev->dev);
		rc = assign_windows(dev);
		device_unlock(&dev->dev);
		pci_dev_put(dev);
	}
	pci_unlock_rescan_remove();
	return rc;
}

static void __exit windows_exit(void)
{
}

module_init(windows_init);
module_exit(windows_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Farm HawkEye class-zero BAR allocation for an idle PIO or DMA design");
