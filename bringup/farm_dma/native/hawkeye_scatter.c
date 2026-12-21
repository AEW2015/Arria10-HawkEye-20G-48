// SPDX-License-Identifier: GPL-2.0-only
/*
 * One-shot native DMA qualification for a trusted 5B23 on the Farm.
 * Adapted from the GPL-2.0-only HawkEye hawkeye_native_diag.c (08073ea).
 * 2026-12-18: omit codec/firmware modes, verify live BAR mapping and
 * expose timing and retirement evidence via read-only module parameters.
 */
#include <linux/delay.h>
#include <linux/dma-mapping.h>
#include <linux/iopoll.h>
#include <linux/ktime.h>
#include <linux/math64.h>
#include <linux/module.h>
#include <linux/pci.h>
#include <linux/sizes.h>
#include <linux/slab.h>

#ifndef HAWKEYE_PI
#define DRIVER "hawkeye_scatter"
#define HAWKEYE_BDF "0000:02:00.0"
#define ROOT_BDF "0000:00:01.1"
#endif
#define HEND 0x48454e44U
#define HSG1 0x48534731U
#define GUARD 0xa5a5a5a5U
#define SG_N 64
#define SG_SWEEPS 32
#define SG_TRIALS 3
#define SG_BUFFER_SIZE (SZ_64K + SZ_4K)
#define SG_TOTAL_BYTES (96ULL * SZ_1M)
#ifndef HAWKEYE_PI
#define SG_MAX_NS (SG_TOTAL_BYTES * 650 / (512 * 8))
#else
/* Compare exact wire rates before rounding to whole B/s for reporting.
 * 80% of Gen2 x1 is 2/5 byte/ns. Gen3 is 512/650 byte/ns per lane.
 */
static bool pi_rate_met(u64 elapsed)
{
	return elapsed <= (gen == 2 ? SG_TOTAL_BYTES * 5 / 2 :
			   div_u64(SG_TOTAL_BYTES * 650, 512 * lanes));
}
#endif

enum {
	NATIVE_ID = 0x000, NATIVE_STATUS = 0x008, NATIVE_ADDR = 0x010,
	NATIVE_PATTERN = 0x020, NATIVE_START = 0x028,
	SG_ADDR = 0x100, SG_BYTES = 0x110, SG_DESC = 0x118, SG_MARK = 0x120,
	SG_SEED = 0x130, SG_START = 0x138, SG_STATUS = 0x140,
	SG_ID = 0x148, SG_COMPLETED = 0x150,
	BUSY = BIT(0), DONE = BIT(1), FAILED = BIT(2),
};

#ifndef HAWKEYE_PI
static char *bdf;
module_param(bdf, charp, 0444);
MODULE_PARM_DESC(bdf, "Explicit HawkEye farm endpoint, 0000:02:00.0");
#endif
static bool scatter;
module_param(scatter, bool, 0444);
MODULE_PARM_DESC(scatter, "Run the three 96 MiB generated-pattern C2H trials after duplex smoke");
static unsigned long long elapsed_ns[SG_TRIALS];
static unsigned int payload;
static bool hold;
static bool started;
static int result = -ENODEV;
#ifdef HAWKEYE_PI
static int get_times(char *buf, const struct kernel_param *kp)
{
	return scnprintf(buf, PAGE_SIZE, "%llu,%llu,%llu\n",
			 elapsed_ns[0], elapsed_ns[1], elapsed_ns[2]);
}
static const struct kernel_param_ops pi_times = { .get = get_times };
module_param_cb(elapsed_ns, &pi_times, NULL, 0444);
module_param_cb(payload, &pi_uint, &payload, 0444);
module_param_cb(hold, &pi_bool, &hold, 0444);
module_param_cb(result, &pi_int, &result, 0444);
#else
module_param_array(elapsed_ns, ullong, NULL, 0444);
module_param(payload, uint, 0444);
module_param(hold, bool, 0444);
module_param(result, int, 0444);
#endif
MODULE_PARM_DESC(result, "Diagnostics status as a negative errno or zero");

struct dma_area {
	__le32 *words;
	dma_addr_t address;
};

struct diagnostic {
	struct pci_dev *pdev;
	void __iomem *bar;
	u16 initial_command;
	struct dma_area marker;
	struct dma_area segments[SG_N];
	bool quarantined;
};

static void write_address(void __iomem *bar, unsigned int reg, dma_addr_t address)
{
	writel(lower_32_bits(address), bar + reg);
	writel(upper_32_bits(address), bar + reg + 8);
}

static int allocate_area(struct diagnostic *diag, struct dma_area *area, size_t bytes)
{
	area->words = dma_alloc_coherent(&diag->pdev->dev, bytes, &area->address, GFP_KERNEL);
	if (!area->words)
		return -ENOMEM;
	if (!area->address || !IS_ALIGNED(area->address, SZ_4K))
		return -EIO;
	return 0;
}

static void release_area(struct diagnostic *diag, struct dma_area *area, size_t bytes)
{
	if (area->words)
		dma_free_coherent(&diag->pdev->dev, bytes, area->words, area->address);
}

static int check_words(struct diagnostic *diag, struct dma_area *area, unsigned int count,
		       unsigned int payload_count, u32 seed, unsigned int start)
{
	unsigned int index;

	for (index = start; index < count; index++) {
		u32 actual = le32_to_cpu(READ_ONCE(area->words[index]));
		u32 expected = index < payload_count ? seed ^ index : GUARD;

		if (actual != expected) {
			dev_err(&diag->pdev->dev,
				"DMA mismatch offset=%#x expected=%#x actual=%#x\n",
				index * 4, expected, actual);
			return -EILSEQ;
		}
	}
	return 0;
}

static int duplex_smoke(struct diagnostic *diag, bool *fenced)
{
	const u32 expected = 0x51d125aa;
	const unsigned int prefix_words = 16;
	struct dma_area *marker = &diag->marker;
	u32 status;
	int ret;

	memset(marker->words, 0xa5, SZ_4K);
	write_address(diag->bar, NATIVE_ADDR, marker->address + prefix_words * 4);
	writel(expected, diag->bar + NATIVE_PATTERN);
	dma_wmb();
	*fenced = false;
	writel(1, diag->bar + NATIVE_START);
	ret = readl_poll_timeout(diag->bar + NATIVE_STATUS, status,
				 status & (DONE | FAILED), 10, 250000);
	if (ret || status != DONE)
		return ret ?: -EIO;
	/* This state follows a successful FPGA read completion of the posted DWORD. */
	dma_rmb();
	*fenced = true;
	if (le32_to_cpu(READ_ONCE(marker->words[prefix_words])) != expected ||
	    check_words(diag, marker, prefix_words, 0, 0, 0) ||
	    check_words(diag, marker, SZ_4K / 4, 0, 0, prefix_words + 1))
		return -EILSEQ;
	dev_info(&diag->pdev->dev, "HAWKEYE_NATIVE_DUPLEX_SMOKE_PASS bytes_each=4\n");
	return 0;
}

static int verify_scatter(struct diagnostic *diag, u32 seed)
{
	unsigned int index;
	int ret;

	for (index = 0; index < SG_N; index++) {
		unsigned int words = (SZ_64K >> (index & 1)) / 4;
		u32 pattern = seed ^ (index << 24) ^ ((SG_SWEEPS - 1) << 16);

		ret = check_words(diag, &diag->segments[index], SG_BUFFER_SIZE / 4, words,
				  pattern, 0);
		if (ret) {
			dev_err(&diag->pdev->dev, "DMA scatter segment=%u\n", index);
			return ret;
		}
	}
	return check_words(diag, &diag->marker, SZ_4K / 4, 0, 0, 1);
}

static int run_scatter(struct diagnostic *diag, bool *fenced, unsigned int mps)
{
	unsigned int index, trial;
	bool rate_met = true;

	for (index = 0; index < SG_N; index++) {
		write_address(diag->bar, SG_ADDR, diag->segments[index].address);
		writel(SZ_64K >> (index & 1), diag->bar + SG_BYTES);
		writel(index, diag->bar + SG_DESC);
	}
	write_address(diag->bar, SG_MARK, diag->marker.address);
	for (trial = 0; trial < SG_TRIALS; trial++) {
		u32 seed = 0xd3002222 ^ (trial << 16);
		u32 expected_marker = seed ^ 0x5b23a149;
		u64 start, elapsed, bps;
		bool trial_met;
		u32 status, completed;
		int ret;

#ifdef HAWKEYE_PI
		if (!pi_link(diag->pdev))
			return -ENOLINK;
#endif
		for (index = 0; index < SG_N; index++)
			memset(diag->segments[index].words, 0xa5, SG_BUFFER_SIZE);
		memset(diag->marker.words, 0xa5, SZ_4K);
		writel(seed, diag->bar + SG_SEED);
		dma_wmb();
		*fenced = false;
		start = ktime_get_ns();
		writel((SG_SWEEPS << 16) | SG_N | (mps >= 256 ? BIT(8) : 0),
		       diag->bar + SG_START);
		while (le32_to_cpu(READ_ONCE(diag->marker.words[0])) != expected_marker) {
			if (ktime_get_ns() - start > 2ULL * NSEC_PER_SEC)
				return -ETIMEDOUT;
			cpu_relax();
		}
		elapsed = ktime_get_ns() - start;
		dma_rmb();
		status = readl(diag->bar + SG_STATUS);
		completed = readl(diag->bar + SG_COMPLETED);
		if (status != DONE || completed != SG_N * SG_SWEEPS || !elapsed)
			return -EIO;
		/* Marker is posted last in the same PCIe ordering domain. */
		*fenced = true;
		ret = verify_scatter(diag, seed);
		if (ret)
			return ret;
		bps = div64_u64(SG_TOTAL_BYTES * NSEC_PER_SEC, elapsed);
#ifdef HAWKEYE_PI
		if (!pi_link(diag->pdev) || bps > (gen == 2 ? 500000000ULL :
		    div_u64(1000000000ULL * 128 * lanes, 130)))
			return -EIO;
		trial_met = pi_rate_met(elapsed);
#else
		trial_met = elapsed <= SG_MAX_NS;
#endif
		elapsed_ns[trial] = elapsed;
		rate_met &= trial_met;
		dev_info(&diag->pdev->dev,
			 "HAWKEYE_NATIVE_SCATTER trial=%u bytes=%llu elapsed_ns=%llu bytes_per_sec=%llu integrity=PASS rate_gate=%s\n",
			 trial + 1, SG_TOTAL_BYTES, elapsed, bps,
			 trial_met ? "PASS" : "FAIL");
	}
	return rate_met ? 0 : -ERANGE;
}

static void clear_addresses(struct diagnostic *diag)
{
	unsigned int index;

	write_address(diag->bar, NATIVE_ADDR, 0);
	if (scatter) {
		write_address(diag->bar, SG_ADDR, 0);
		writel(0, diag->bar + SG_BYTES);
		for (index = 0; index < SG_N; index++)
			writel(index, diag->bar + SG_DESC);
		write_address(diag->bar, SG_MARK, 0);
	}
	readl(diag->bar + NATIVE_ID);
}

static int restore_command(struct pci_dev *pdev, u16 initial)
{
	u16 command;

	pci_disable_device(pdev);
	if (pci_read_config_word(pdev, PCI_COMMAND, &command) || command == U16_MAX)
		return -EIO;
	if (command != initial && (command ^ initial) != PCI_COMMAND_MEMORY)
		return -EIO;
	if (command != initial && pci_write_config_word(pdev, PCI_COMMAND, initial))
		return -EIO;
	if (pci_read_config_word(pdev, PCI_COMMAND, &command) || command != initial)
		return -EIO;
	return 0;
}

static int native_probe(struct pci_dev *pdev, const struct pci_device_id *id)
{
#ifndef HAWKEYE_PI
	struct pci_dev *root = pci_upstream_bridge(pdev);
#endif
	unsigned int index, mps;
	struct diagnostic *diag;
	bool fenced = true;
#ifdef HAWKEYE_PI
	u64 old_mask = dma_get_mask(&pdev->dev), old_coherent = pdev->dev.coherent_dma_mask;
	u16 command;
#else
	u16 link, command;
	u32 raw, ident;
#endif
	int ret;

#ifdef HAWKEYE_PI
	if (started || strcmp(pci_name(pdev), bdf) || atomic_read(&pdev->enable_cnt) ||
	    pdev->is_busmaster || !topology(pdev) || !pci_wait_for_pending_transaction(pdev))
		return -ENODEV;
	target_Bps = target_rate();
#else
	if (strcmp(pci_name(pdev), bdf) || !root || strcmp(pci_name(root), ROOT_BDF) ||
	    root->vendor != 0x8086 || root->device != 0x1905)
		return -ENODEV;
	if (started || atomic_read(&pdev->enable_cnt) ||
	    pci_read_config_dword(pdev, PCI_VENDOR_ID, &ident) || ident != 0xa1491172 ||
	    pci_read_config_dword(pdev, PCI_BASE_ADDRESS_0, &raw) ||
	    (raw & ~PCI_BASE_ADDRESS_MEM_MASK) || raw != pci_bus_address(pdev, 0) ||
	    !pci_resource_start(pdev, 0) || pci_resource_len(pdev, 0) != SZ_4K ||
	    !(pci_resource_flags(pdev, 0) & IORESOURCE_MEM) ||
	    pcie_capability_read_word(pdev, PCI_EXP_LNKSTA, &link) ||
	    (link & PCI_EXP_LNKSTA_CLS) != PCI_EXP_LNKSTA_CLS_8_0GB ||
	    (link & PCI_EXP_LNKSTA_NLW) != PCI_EXP_LNKSTA_NLW_X8)
		return -ENODEV;
#endif
	if (pci_read_config_word(pdev, PCI_COMMAND, &command) || command == U16_MAX ||
	    command & (PCI_COMMAND_IO | PCI_COMMAND_MASTER))
		return -EBUSY;
	started = true;

	diag = kzalloc(sizeof(*diag), GFP_KERNEL);
	if (!diag)
		return -ENOMEM;
	diag->pdev = pdev;
	diag->initial_command = command;
	ret = pci_enable_device_mem(pdev);
	if (ret)
		goto free_diag;
#ifdef HAWKEYE_PI
	ret = pci_request_selected_regions_exclusive(pdev, BIT(0), DRIVER);
#else
	ret = pci_request_region(pdev, 0, DRIVER);
#endif
	if (ret)
		goto disable;
	diag->bar = pci_iomap(pdev, 0, SZ_4K);
	if (!diag->bar) {
		ret = -ENOMEM;
		goto release_bar;
	}
	mps = pcie_get_mps(pdev);
	payload = mps;
	if (mps < 128 || readl(diag->bar + NATIVE_ID) != HEND ||
	    readl(diag->bar + NATIVE_STATUS) & (BUSY | FAILED) ||
	    (scatter && (readl(diag->bar + SG_ID) != HSG1 ||
			 readl(diag->bar + SG_STATUS) & (BUSY | FAILED)))) {
		ret = -ENODEV;
		goto unmap;
	}
#ifdef HAWKEYE_PI
	ret = dma_set_mask_and_coherent(&pdev->dev, pi_dma_mask);
#else
	ret = dma_set_mask_and_coherent(&pdev->dev, DMA_BIT_MASK(64));
#endif
	if (ret)
		goto unmap;
	ret = allocate_area(diag, &diag->marker, SZ_4K);
	if (ret)
		goto free_dma;
	for (index = 0; scatter && index < SG_N; index++) {
		ret = allocate_area(diag, &diag->segments[index], SG_BUFFER_SIZE);
		if (ret)
			goto free_dma;
	}
#ifdef HAWKEYE_PI
	if (!topology(pdev)) {
		ret = -ENOLINK;
		goto free_dma;
	}
#endif
	pci_set_master(pdev);
	if (pci_read_config_word(pdev, PCI_COMMAND, &command) || command == U16_MAX ||
	    (command & (PCI_COMMAND_IO | PCI_COMMAND_MEMORY | PCI_COMMAND_MASTER)) !=
	    (PCI_COMMAND_MEMORY | PCI_COMMAND_MASTER)) {
		ret = -EIO;
		goto stop;
	}
	usleep_range(1000, 1500);
#ifdef HAWKEYE_PI
	ret = duplex_smoke(diag, &fenced);
	smoke_pass = !ret;
#else
	dev_info(&pdev->dev, "HAWKEYE_NATIVE_BEGIN gen=3 lanes=8 mps=%u mrrs=%u scatter=%d\n",
		 mps, pcie_get_readrq(pdev), scatter);
	ret = duplex_smoke(diag, &fenced);
#endif
	if (!ret && scatter)
		ret = run_scatter(diag, &fenced, mps);
stop:
	pci_clear_master(pdev);
#ifdef HAWKEYE_PI
	if (!pci_wait_for_pending_transaction(pdev) || !topology(pdev))
		fenced = false;
#endif
	if (!fenced || pci_read_config_word(pdev, PCI_COMMAND, &command) ||
	    (command & PCI_COMMAND_MASTER)) {
		/* An unobserved fence leaves in-flight DMA possible. Retain all buffers. */
		hold = true;
		diag->quarantined = true;
		pci_dev_get(pdev);
		__module_get(THIS_MODULE);
		pci_set_drvdata(pdev, diag);
		result = ret ?: -EIO;
		dev_err(&pdev->dev, "Unconfirmed DMA retirement, buffers retained\n");
		return 0;
	}
	clear_addresses(diag);
free_dma:
	for (index = 0; scatter && index < SG_N; index++)
		release_area(diag, &diag->segments[index], SG_BUFFER_SIZE);
	release_area(diag, &diag->marker, SZ_4K);
#ifdef HAWKEYE_PI
	if (dma_set_mask(&pdev->dev, old_mask) ||
	    dma_set_coherent_mask(&pdev->dev, old_coherent)) {
		hold = true;
		ret = -EIO;
	}
#endif
unmap:
	pci_iounmap(pdev, diag->bar);
release_bar:
	pci_release_region(pdev, 0);
disable:
	if (restore_command(pdev, diag->initial_command)) {
		hold = true;
		ret = -EIO;
	}
free_diag:
	kfree(diag);
	result = ret;
	dev_info(&pdev->dev, "HAWKEYE_NATIVE_FINISH result=%d quarantined=0\n", result);
	return 0;
}

static void native_remove(struct pci_dev *pdev)
{
	struct diagnostic *diag = pci_get_drvdata(pdev);

	if (diag && diag->quarantined)
		pci_clear_master(pdev);
}

static const struct pci_device_id native_ids[] = {
	{ PCI_DEVICE(0x1172, 0xa149) },
	{ }
};

static struct pci_driver native_driver = {
	.name = DRIVER,
	.id_table = native_ids,
	.probe = native_probe,
	.remove = native_remove,
	.driver = { .probe_type = PROBE_FORCE_SYNCHRONOUS, .suppress_bind_attrs = true },
};

static int __init native_init(void)
{
#ifdef HAWKEYE_PI
	if (!pi_target())
		return -ENODEV;
#else
	if (!bdf || strcmp(bdf, HAWKEYE_BDF))
		return -EINVAL;
#endif
	/* Restrict this one-shot module to the initial synchronous probe. */
	{
		int rc = pci_register_driver(&native_driver);

		started = true;
		return rc;
	}
}

static void __exit native_exit(void)
{
	pci_unregister_driver(&native_driver);
}

module_init(native_init);
module_exit(native_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("One-shot bounded HawkEye native PCIe DMA diagnostics");
