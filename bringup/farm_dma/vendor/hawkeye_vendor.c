// SPDX-License-Identifier: GPL-2.0-only
/*
 * One attended run of the trusted 5B23 pcie-dma.sof on the Farm.
 * The operator must verify the bitfile and reserve the board before insertion.
 * No IOMMU isolation is assumed. Never run this with an unknown design.
 */
#include <linux/delay.h>
#include <linux/dma-mapping.h>
#include <linux/ktime.h>
#include <linux/module.h>
#include <linux/pci.h>
#include <linux/sched.h>
#include <linux/sizes.h>
#include "vendor_bandwidth.h"

#ifndef HAWKEYE_PI
#define DRIVER "hawkeye_vendor"
#define ENDPOINT "0000:02:00.0"
#define ROOT_PORT "0000:00:01.1"
#define VENDOR_DMA_MASK DMA_BIT_MASK(32)
#endif
#define BARS (BIT(0) | BIT(4))
#define ALLOCATION (VENDOR_MAPPING + 2 * SZ_4K)
#define GUARD 0xa5

enum {
	RD = 0x000, WR = 0x100,
	TABLE_LO = 0, TABLE_HI = 4, FIFO_LO = 8, FIFO_HI = 12,
	LAST = 0x10, LIMIT = 0x14, CONTROL = 0x18,
	RD_FIFO = 0x01000000, WR_FIFO = 0x01002000,
};

static struct {
	struct vendor_result times[VENDOR_PHASES][VENDOR_TRIALS];
	const char *stage;
	int rc;
	bool hold;
	bool done;
} report = { .stage = "probe", .rc = -ENODEV };

/* No setter, even at module insertion. A partial run can never publish a PASS. */
static int get_result(char *buf, const struct kernel_param *kp)
{
	static const char * const phases[] = { "H2C", "C2H", "DUPLEX" };
	unsigned int i, j;
	int n;

	if (!smp_load_acquire(&report.done))
		return -EAGAIN;
	if (report.rc)
		return scnprintf(buf, PAGE_SIZE,
				 "{\"status\":\"%s\",\"rc\":%d,\"stage\":\"%s\"}\n",
				 report.hold ? "HOLD" : "FAIL", report.rc, report.stage);

	n = scnprintf(buf, PAGE_SIZE,
		      "{\"status\":\"PASS\",\"rc\":0,\"bytes_per_direction\":%u",
		      (unsigned int)(VENDOR_BATCHES * VENDOR_BATCH_BYTES));
	for (i = 0; i < VENDOR_PHASES; i++) {
		n += scnprintf(buf + n, PAGE_SIZE - n, ",\"%s\":[", phases[i]);
		for (j = 0; j < VENDOR_TRIALS; j++) {
			const struct vendor_result *r = &report.times[i][j];

			n += scnprintf(buf + n, PAGE_SIZE - n, "%s[%llu,%llu]",
				       j ? "," : "", r->elapsed_ns, r->wall_ns);
		}
		n += scnprintf(buf + n, PAGE_SIZE - n, "]");
	}
	return n + scnprintf(buf + n, PAGE_SIZE - n, "}\n");
}

static const struct kernel_param_ops result_ops = { .get = get_result };
module_param_cb(result, &result_ops, NULL, 0444);
MODULE_PARM_DESC(result, "JSON. Each successful trial lists transfer and wall nanoseconds");

#ifndef HAWKEYE_PI
static bool identity(struct pci_dev *dev, u32 id, u8 type)
{
	u8 header;
	u16 link;
	u32 live;

	return dev->vendor == (u16)id && dev->device == (id >> 16) &&
	       !pci_read_config_dword(dev, PCI_VENDOR_ID, &live) && live == id &&
	       !pci_read_config_byte(dev, PCI_HEADER_TYPE, &header) &&
	       (header & 0x7f) == type && pci_is_pcie(dev) &&
	       !pcie_capability_read_word(dev, PCI_EXP_LNKSTA, &link) &&
	       (link & (PCI_EXP_LNKSTA_CLS | PCI_EXP_LNKSTA_NLW | PCI_EXP_LNKSTA_LT)) ==
	       (PCI_EXP_LNKSTA_CLS_8_0GB | PCI_EXP_LNKSTA_NLW_X8);
}

/* A prefetchable BAR may be routed through a regular memory window. Match
 * the actual Linux parent resource to the live Type 1 bridge registers.
 */
static bool routed(struct pci_dev *port, struct resource *bar)
{
	struct resource *window = bar->parent;
	struct pci_bus_region region;
	u16 base, limit;
	u32 hi_base = 0, hi_limit = 0;
	bool pref = window == &port->resource[PCI_BRIDGE_RESOURCES + 2];
	int reg = pref ? PCI_PREF_MEMORY_BASE : PCI_MEMORY_BASE;

	if ((!pref && window != &port->resource[PCI_BRIDGE_RESOURCES + 1]) ||
	    !resource_contains(window, bar) ||
	    pci_read_config_word(port, reg, &base) ||
	    pci_read_config_word(port, reg + 2, &limit))
		return false;
	if (pref && (base & 15) == PCI_PREF_RANGE_TYPE_64) {
		if ((limit & 15) != PCI_PREF_RANGE_TYPE_64 ||
		    pci_read_config_dword(port, PCI_PREF_BASE_UPPER32, &hi_base) ||
		    pci_read_config_dword(port, PCI_PREF_LIMIT_UPPER32, &hi_limit))
			return false;
	} else if ((base | limit) & 15) {
		return false;
	}
	pcibios_resource_to_bus(port->bus, &region, window);
	return region.start == (((u64)hi_base << 32) | ((u64)(base & 0xfff0) << 16)) &&
	       region.end == (((u64)hi_limit << 32) | ((u64)limit << 16) | (SZ_1M - 1));
}

static bool assigned(struct pci_dev *dev, struct pci_dev *port, int bar, u32 size)
{
	const unsigned long flags = IORESOURCE_MEM | IORESOURCE_MEM_64 | IORESOURCE_PREFETCH;
	struct resource *res = &dev->resource[bar];
	u64 address = pci_bus_address(dev, bar);
	int reg = PCI_BASE_ADDRESS_0 + bar * 4;
	u32 lo, hi;

	return (res->flags & (flags | IORESOURCE_DISABLED | IORESOURCE_UNSET)) == flags &&
	       resource_size(res) == size && res->start && address && IS_ALIGNED(address, size) &&
	       !pci_read_config_dword(dev, reg, &lo) &&
	       !pci_read_config_dword(dev, reg + 4, &hi) &&
	       lo == (lower_32_bits(address) | PCI_BASE_ADDRESS_MEM_TYPE_64 |
		      PCI_BASE_ADDRESS_MEM_PREFETCH) && hi == upper_32_bits(address) &&
	       routed(port, res);
}

static bool topology(struct pci_dev *dev)
{
	struct pci_dev *port = pci_upstream_bridge(dev);
	u16 command;
	u32 buses, bar2, bar3;

	return port && !strcmp(pci_name(port), ROOT_PORT) &&
	       identity(port, 0x19058086, PCI_HEADER_TYPE_BRIDGE) &&
	       !pci_read_config_dword(port, PCI_PRIMARY_BUS, &buses) &&
	       (buses & 0xffff) == 0x0200 && ((buses >> 16) & 255) >= 2 &&
	       !pci_read_config_word(port, PCI_COMMAND, &command) &&
	       command != U16_MAX && (command & PCI_COMMAND_MEMORY) &&
	       identity(dev, 0xe0011172, PCI_HEADER_TYPE_NORMAL) &&
	       !pci_read_config_dword(dev, PCI_BASE_ADDRESS_2, &bar2) && !bar2 &&
	       !pci_read_config_dword(dev, PCI_BASE_ADDRESS_3, &bar3) && !bar3 &&
	       !pci_resource_len(dev, 2) && !pci_resource_len(dev, 3) &&
	       assigned(dev, port, 0, SZ_512) && assigned(dev, port, 4, SZ_32K) &&
	       !resource_overlaps(&dev->resource[0], &dev->resource[4]);
}

#endif
static bool command_is(struct pci_dev *dev, u16 expected)
{
	u16 value;

	return !pci_read_config_word(dev, PCI_COMMAND, &value) && value == expected;
}

static bool controller_is(void __iomem *regs, dma_addr_t table, u32 fifo, u32 last)
{
	return readl(regs + LAST) == last && readl(regs + LIMIT) == VENDOR_RING - 1 &&
	       readl(regs + CONTROL) == !!table &&
	       readl(regs + TABLE_LO) == lower_32_bits(table) &&
	       readl(regs + TABLE_HI) == upper_32_bits(table) &&
	       readl(regs + FIFO_HI) == 0 && readl(regs + FIFO_LO) == fifo;
}

static void configure(void __iomem *regs, dma_addr_t table, u32 fifo)
{
	writel(lower_32_bits(table), regs + TABLE_LO);
	writel(upper_32_bits(table), regs + TABLE_HI);
	/* Writing FIFO_LO captures the descriptor table address in hardware. */
	writel(0, regs + FIFO_HI);
	writel(fifo, regs + FIFO_LO);
	/* Request a completion word for every descriptor, including out of order. */
	writel(!!table, regs + CONTROL);
}

struct bench {
	void __iomem *bar;
	u32 last[2];
};

static void ring(void *context, bool h2c, unsigned int last)
{
	struct bench *bench = context;

	bench->last[!h2c] = last;
	writel(last, bench->bar + (h2c ? RD : WR) + LAST);
}

/* Never free the coherent allocation or relinquish the device when a transfer
 * may still be in flight. There is deliberately no user-controlled release.
 */
static int hold(struct pci_dev *dev, int rc)
{
	report.hold = true;
	pci_dev_get(dev);
	__module_get(THIS_MODULE);
	dev_err(&dev->dev, "HOLD at %s (%d), keep board idle and retain module\n",
		report.stage, rc);
	return rc;
}

static int test(struct pci_dev *dev)
{
	struct bench bench = { .last = { 255, 255 } };
	struct vendor_io io = { .context = &bench, .doorbell = ring };
	const u64 old_mask = dma_get_mask(&dev->dev);
	const u64 old_coherent = dev->dev.coherent_dma_mask;
	dma_addr_t allocation;
	void *mem;
	u16 initial, active, value;
	int rc;

	report.stage = "topology";
	if (!topology(dev))
		return -ENODEV;
	report.stage = "idle";
	if (atomic_read(&dev->enable_cnt) || dev->is_busmaster ||
	    pci_read_config_word(dev, PCI_COMMAND, &initial) ||
	    (initial & (PCI_COMMAND_IO | PCI_COMMAND_MASTER)) ||
	    !pci_wait_for_pending_transaction(dev))
		return -EBUSY;
	report.stage = "enable";
	rc = pci_enable_device_mem(dev);
	if (rc)
		return rc;
	/* pci_enable_device_mem may also unmask legacy interrupts. */
	if (pci_read_config_word(dev, PCI_COMMAND, &active) ||
	    ((active ^ (initial | PCI_COMMAND_MEMORY)) & ~PCI_COMMAND_INTX_DISABLE) ||
	    !topology(dev)) {
		rc = -EIO;
		goto disable;
	}
	report.stage = "regions";
	rc = pci_request_selected_regions_exclusive(dev, BARS, DRIVER);
	if (rc)
		goto disable;
	bench.bar = pci_iomap(dev, 0, SZ_512);
	if (!bench.bar) {
		rc = -ENOMEM;
		goto release;
	}
	report.stage = "reset";
	if (!controller_is(bench.bar + RD, 0, 0, 255) ||
	    !controller_is(bench.bar + WR, 0, 0, 255)) {
		rc = -EBUSY;
		goto unmap;
	}
	report.stage = "allocate";
	rc = dma_set_mask_and_coherent(&dev->dev, VENDOR_DMA_MASK);
	if (rc)
		goto unmap;
	mem = dma_alloc_coherent(&dev->dev, ALLOCATION, &allocation, GFP_KERNEL);
	if (!mem) {
		rc = -ENOMEM;
		goto masks;
	}
	if (!allocation || !IS_ALIGNED(allocation, SZ_4K) ||
	    allocation > VENDOR_DMA_MASK - (ALLOCATION - 1)) {
		rc = -ERANGE;
		goto free;
	}
	memset(mem, GUARD, ALLOCATION);
	io.memory = mem + SZ_4K;
	io.iova = allocation + SZ_4K;
	memset(io.memory, 0, VENDOR_MAPPING);
	report.stage = "arm";
	configure(bench.bar + RD, io.iova + VENDOR_RD_TABLE, RD_FIFO);
	configure(bench.bar + WR, io.iova + VENDOR_WR_TABLE, WR_FIFO);
	if (!controller_is(bench.bar + RD, io.iova + VENDOR_RD_TABLE, RD_FIFO, 255) ||
	    !controller_is(bench.bar + WR, io.iova + VENDOR_WR_TABLE, WR_FIFO, 255) ||
	    !topology(dev) || !command_is(dev, active)) {
		rc = -EIO;
		goto disarm;
	}

	report.stage = "master";
	pci_set_master(dev);
	rc = -EIO;
	if (command_is(dev, active | PCI_COMMAND_MASTER)) {
		usleep_range(1000, 1500);
		report.stage = "transfer";
		rc = vendor_run(&io, report.times);
	}
	pci_clear_master(dev);
	if (!command_is(dev, active) || !pci_wait_for_pending_transaction(dev) ||
	    !topology(dev)) {
		report.stage = "retire";
		return hold(dev, -EIO);
	}
	if (rc == -ETIMEDOUT)
		return hold(dev, rc);
	dma_rmb();
	if (memchr_inv(mem, GUARD, SZ_4K) ||
	    memchr_inv(io.memory + VENDOR_MAPPING, GUARD, SZ_4K)) {
		report.stage = "guard";
		return hold(dev, -EILSEQ);
	}
disarm:
	configure(bench.bar + RD, 0, 0);
	configure(bench.bar + WR, 0, 0);
	if (!controller_is(bench.bar + RD, 0, 0, bench.last[0]) ||
	    !controller_is(bench.bar + WR, 0, 0, bench.last[1])) {
		report.stage = "disarm";
		return hold(dev, -EIO);
	}
free:
	dma_free_coherent(&dev->dev, ALLOCATION, mem, allocation);
masks:
	if (dma_set_mask(&dev->dev, old_mask) ||
	    dma_set_coherent_mask(&dev->dev, old_coherent)) {
		report.stage = "masks";
		rc = -EIO;
	}
unmap:
	pci_iounmap(dev, bench.bar);
release:
	pci_release_selected_regions(dev, BARS);
disable:
	pci_disable_device(dev);
	/* Only restore command flags on the same live function. Never repair BARs. */
	if (!topology(dev) || pci_read_config_word(dev, PCI_COMMAND, &value) ||
	    ((value ^ initial) & ~(PCI_COMMAND_MEMORY | PCI_COMMAND_INTX_DISABLE)) ||
	    (value != initial && pci_write_config_word(dev, PCI_COMMAND, initial)) ||
	    !command_is(dev, initial) || atomic_read(&dev->enable_cnt)) {
		report.stage = "restore";
		return hold(dev, -EIO);
	}
	return rc;
}

static atomic_t armed = ATOMIC_INIT(1);

static int probe(struct pci_dev *dev, const struct pci_device_id *id)
{
	if (strcmp(pci_name(dev), ENDPOINT) || !atomic_xchg(&armed, 0))
		return -ENODEV;
	report.rc = test(dev);
	smp_store_release(&report.done, true);
	return report.hold ? 0 : report.rc;
}

static const struct pci_device_id ids[] = {
	{ PCI_DEVICE(0x1172, 0xe001) },
	{}
};

/* No automatic module alias and no bind attribute. Only the first synchronous
 * probe during explicit insertion can exercise the device.
 */
static struct pci_driver driver = {
	.name = DRIVER,
	.id_table = ids,
	.probe = probe,
	.driver = { .probe_type = PROBE_FORCE_SYNCHRONOUS, .suppress_bind_attrs = true },
};

static int __init vendor_init(void)
{
	int rc;

#ifdef HAWKEYE_PI
	if (!pi_target())
		return -ENODEV;
#endif
	rc = pci_register_driver(&driver);

	if (atomic_xchg(&armed, 0))
		smp_store_release(&report.done, true);
	return rc;
}

static void __exit vendor_exit(void)
{
	pci_unregister_driver(&driver);
}

module_init(vendor_init);
module_exit(vendor_exit);
MODULE_LICENSE("GPL");
#ifdef HAWKEYE_PI
MODULE_DESCRIPTION("One-shot HawkEye integrated DMA check on Raspberry Pi");
#else
MODULE_DESCRIPTION("One-shot HawkEye integrated DMA check on the fixed 5B23 Farm slot");
#endif
