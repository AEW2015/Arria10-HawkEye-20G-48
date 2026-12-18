/* SPDX-License-Identifier: GPL-2.0-only */
/* Directly attached Raspberry Pi PCIe adapter. Never use with an unknown SOF. */
#ifndef HAWKEYE_PI_HOST_H
#define HAWKEYE_PI_HOST_H

#include <linux/delay.h>
#include <linux/dma-mapping.h>
#include <linux/math64.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/pci.h>
#include <linux/sizes.h>

#define HAWKEYE_PI
static char *bdf, *upstream;
module_param(bdf, charp, 0444);
module_param(upstream, charp, 0444);
MODULE_PARM_DESC(bdf, "Required lowercase PCI address of the sole matching HawkEye");
MODULE_PARM_DESC(upstream, "Required lowercase PCI address of its Broadcom root port");

static const struct kernel_param_ops pi_uint = { .get = param_get_uint };
static unsigned int gen, lanes;
module_param_cb(gen, &pi_uint, &gen, 0444);
module_param_cb(lanes, &pi_uint, &lanes, 0444);

/* BCM2712 can translate even low RAM to a PCI DMA address above 4 GiB.
 * Use the kernel DMA API for the entire address. The coherent allocation
 * need not equal PAGE_SIZE. The hardware still uses 4 KiB boundaries.
 */
static u64 pi_dma_mask;

static bool pi_controller(struct pci_dev *port)
{
	struct pci_host_bridge *bridge;
	struct device_node *node, *root;
	const char *model;
	bool pi;

	if (!pci_is_root_bus(port->bus) || port->vendor != PCI_VENDOR_ID_BROADCOM ||
	    !pci_is_pcie(port) || pci_pcie_type(port) != PCI_EXP_TYPE_ROOT_PORT ||
	    (port->class >> 8) != PCI_CLASS_BRIDGE_PCI)
		return false;
	bridge = pci_find_host_bridge(port->bus);
	if (!bridge)
		return false;
	node = dev_of_node(&bridge->dev);
	if (!node && bridge->dev.parent)
		node = dev_of_node(bridge->dev.parent);
	if (!node || !of_device_is_available(node))
		return false;
	root = of_find_node_by_path("/");
	if (!root)
		return false;
	pi = !of_property_read_string(root, "compatible", &model) &&
	     str_has_prefix(model, "raspberrypi,");
	of_node_put(root);
	if (!pi)
		return false;
	if (port->device == 0x2712 && of_machine_is_compatible("brcm,bcm2712") &&
	    of_device_is_compatible(node, "brcm,bcm2712-pcie") && sizeof(dma_addr_t) >= 8)
		pi_dma_mask = DMA_BIT_MASK(64);
	else if (port->device == 0x2711 && of_machine_is_compatible("brcm,bcm2711") &&
		 of_device_is_compatible(node, "brcm,bcm2711-pcie"))
		pi_dma_mask = DMA_BIT_MASK(32);
	else
		return false;
	return true;
}

static bool pi_target(void)
{
	struct pci_dev *dev = NULL, *port;
	unsigned int matches = 0;
	bool valid = false;

	if (!bdf || !upstream)
		return false;
	while ((dev = pci_get_device(0x1172, PI_DEVICE, dev))) {
		matches++;
		if (strcmp(pci_name(dev), bdf))
			continue;
		port = pci_upstream_bridge(dev);
		valid = port && !strcmp(pci_name(port), upstream) && pi_controller(port);
	}
	return matches == 1 && valid;
}

static bool pi_link(struct pci_dev *dev)
{
	struct pci_dev *port = pci_upstream_bridge(dev);
	u16 a, b;
	unsigned int speed, width;

	if (!port || pcie_capability_read_word(port, PCI_EXP_LNKSTA, &a) ||
	    pcie_capability_read_word(dev, PCI_EXP_LNKSTA, &b) ||
	    ((a | b) & PCI_EXP_LNKSTA_LT) ||
	    ((a ^ b) & (PCI_EXP_LNKSTA_CLS | PCI_EXP_LNKSTA_NLW)))
		return false;
	speed = a & PCI_EXP_LNKSTA_CLS;
	width = (a & PCI_EXP_LNKSTA_NLW) >> PCI_EXP_LNKSTA_NLW_SHIFT;
	if (!(speed == 2 && width == 1) &&
	    !(speed == 3 && (width == 1 || width == 2 || width == 4 || width == 8)))
		return false;
	if (!gen) {
		gen = speed;
		lanes = width;
	}
	return gen == speed && lanes == width;
}

/* Compare Linux's CPU-side window with the live Type 1 bridge in PCI space.
 * A prefetchable endpoint BAR can be routed by a normal memory window.
 */
static bool pi_bar(struct pci_dev *dev, struct pci_dev *port, int idx, u32 size, bool wide)
{
	struct resource *bar = &dev->resource[idx], *win = bar->parent;
	u64 addr = pci_bus_address(dev, idx);
	struct pci_bus_region region;
	bool pref = win == &port->resource[PCI_BRIDGE_RESOURCES + 2];
	int reg = pref ? PCI_PREF_MEMORY_BASE : PCI_MEMORY_BASE;
	u32 lo, hi, base_high = 0, limit_high = 0;
	u16 base, limit;

	if (!bar->start || !IS_ALIGNED(addr, size) || resource_size(bar) != size ||
	    resource_type(bar) != IORESOURCE_MEM || (bar->flags & IORESOURCE_DISABLED) ||
	    !!(bar->flags & IORESOURCE_MEM_64) != wide ||
	    !!(bar->flags & IORESOURCE_PREFETCH) != wide ||
	    (!pref && win != &port->resource[PCI_BRIDGE_RESOURCES + 1]) ||
	    !resource_contains(win, bar) ||
	    pci_read_config_dword(dev, PCI_BASE_ADDRESS_0 + 4 * idx, &lo) ||
	    pci_read_config_dword(dev, PCI_BASE_ADDRESS_0 + 4 * idx + 4, &hi) ||
	    lo != (lower_32_bits(addr) | (wide ? PCI_BASE_ADDRESS_MEM_TYPE_64 |
					  PCI_BASE_ADDRESS_MEM_PREFETCH : 0)) ||
	    hi != upper_32_bits(addr) || (!wide && hi) ||
	    pci_read_config_word(port, reg, &base) ||
	    pci_read_config_word(port, reg + 2, &limit))
		return false;
	if (pref && (base & 15) == PCI_PREF_RANGE_TYPE_64) {
		if ((limit & 15) != PCI_PREF_RANGE_TYPE_64 ||
		    pci_read_config_dword(port, PCI_PREF_BASE_UPPER32, &base_high) ||
		    pci_read_config_dword(port, PCI_PREF_LIMIT_UPPER32, &limit_high))
			return false;
	} else if ((base | limit) & 15) {
		return false;
	}
	pcibios_resource_to_bus(port->bus, &region, win);
	return region.start == (((u64)base_high << 32) | ((u64)(base & 0xfff0) << 16)) &&
	       region.end == (((u64)limit_high << 32) | ((u64)limit << 16) | (SZ_1M - 1)) &&
	       region.start <= addr && region.end >= addr + size - 1;
}

static bool topology(struct pci_dev *dev)
{
	struct pci_dev *port = pci_upstream_bridge(dev);
	u32 live, buses;
	u16 command;
	u8 header;
	int i;

	if (!port || strcmp(pci_name(port), upstream) || strcmp(pci_name(dev), bdf) ||
	    dev->vendor != 0x1172 || dev->device != PI_DEVICE || !pi_controller(port) ||
	    !pci_is_pcie(dev) || pci_pcie_type(dev) != PCI_EXP_TYPE_ENDPOINT ||
	    pci_read_config_dword(dev, PCI_VENDOR_ID, &live) || live != (PI_DEVICE << 16 | 0x1172) ||
	    pci_read_config_byte(dev, PCI_HEADER_TYPE, &header) || header != PCI_HEADER_TYPE_NORMAL ||
	    pci_read_config_dword(port, PCI_VENDOR_ID, &live) ||
	    live != ((u32)port->device << 16 | port->vendor) ||
	    pci_read_config_byte(port, PCI_HEADER_TYPE, &header) ||
	    (header & 0x7f) != PCI_HEADER_TYPE_BRIDGE ||
	    pci_read_config_dword(port, PCI_PRIMARY_BUS, &buses) ||
	    (u8)buses != port->bus->number || (u8)(buses >> 8) != dev->bus->number ||
	    (u8)(buses >> 16) < dev->bus->number ||
	    pci_read_config_word(port, PCI_COMMAND, &command) || command == U16_MAX ||
	    !(command & PCI_COMMAND_MEMORY) || !pi_link(dev))
		return false;
	for (i = 2; i < (PI_DEVICE == 0xe001 ? 4 : 6); i++) {
		if (pci_resource_len(dev, i) ||
		    pci_read_config_dword(dev, PCI_BASE_ADDRESS_0 + 4 * i, &live) || live)
			return false;
	}
	if (PI_DEVICE == 0xa149)
		return pi_bar(dev, port, 0, SZ_4K, false);
	return pi_bar(dev, port, 0, SZ_512, true) && pi_bar(dev, port, 4, SZ_32K, true) &&
	       !resource_overlaps(&dev->resource[0], &dev->resource[4]);
}
#endif
