/* Shared benchmark for the 1172:e001 integrated Avalon-MM DMA example.
 * The caller supplies two reset, armed rings with per-descriptor writeback
 * enabled, plus one dedicated zeroed 64 KiB coherent DMA allocation.
 */
#ifndef HAWKEYE_VENDOR_BANDWIDTH_H
#define HAWKEYE_VENDOR_BANDWIDTH_H

#ifdef __KERNEL__
#include <linux/dma-mapping.h>
#include <linux/ktime.h>
#include <linux/sched.h>
#define vendor_le32(x) cpu_to_le32(x)
#define vendor_load(x) READ_ONCE(x)
#define vendor_ns() ktime_get_ns()
#define vendor_publish() dma_wmb()
#define vendor_acquire() dma_rmb()
#else
#include <errno.h>
#define vendor_le32(x) htole32(x)
#define vendor_load(x) __atomic_load_n(&(x), __ATOMIC_RELAXED)
#define vendor_ns() ((uint64_t)monotonic_ns())
#define vendor_publish() atomic_thread_fence(memory_order_seq_cst)
#define vendor_acquire() atomic_thread_fence(memory_order_seq_cst)
#endif

enum {
    VENDOR_PHASES = 3, VENDOR_TRIALS = 3, VENDOR_BATCHES = 1024,
    VENDOR_RING = 128, VENDOR_BLOCKS = 8, VENDOR_BLOCK_BYTES = 2048,
    VENDOR_BATCH_BYTES = VENDOR_BLOCKS * VENDOR_BLOCK_BYTES,
    VENDOR_RD_TABLE = 0, VENDOR_WR_TABLE = 0x2000,
    VENDOR_OUT = 0x4000, VENDOR_IN = 0x8000, VENDOR_MAPPING = 0x10000,
};

struct vendor_io {
    void *context;
    void *memory;
    uint64_t iova;
    void (*doorbell)(void *context, bool h2c, unsigned last);
};

struct vendor_result {
    uint64_t elapsed_ns, wall_ns;
};

struct vendor_ring {
    uint32_t *table;
    unsigned next;
};

/* The last ID is inclusive. Each engine independently wraps after ID 127.
 * Eight divides 128 so a submission never straddles the wrap point.
 */
static unsigned vendor_prepare(struct vendor_ring *ring, uint64_t src, uint64_t dst)
{
    unsigned i, last = ring->next + VENDOR_BLOCKS - 1;

    for (i = ring->next; i <= last; i++) {
        uint32_t *d = ring->table + VENDOR_RING + 8 * i;

        ring->table[i] = 0;
        d[0] = vendor_le32((uint32_t)src);
        d[1] = vendor_le32((uint32_t)(src >> 32));
        d[2] = vendor_le32((uint32_t)dst);
        d[3] = vendor_le32((uint32_t)(dst >> 32));
        d[4] = vendor_le32((i << 18) | (VENDOR_BLOCK_BYTES / 4));
        src += VENDOR_BLOCK_BYTES;
        dst += VENDOR_BLOCK_BYTES;
    }
    ring->next = (last + 1) % VENDOR_RING;
    return last;
}

/* Out-of-order status is legal. The last ID alone is not a fence. */
static bool vendor_done(const struct vendor_ring *ring, unsigned last)
{
    unsigned i;

    for (i = 0; i < VENDOR_BLOCKS; i++)
        if (vendor_load(ring->table[last - i]) != vendor_le32(1U))
            return false;
    return true;
}

static int vendor_submit(struct vendor_io *io, struct vendor_ring *rd, struct vendor_ring *wr,
                         unsigned rd_dst, unsigned wr_src, uint64_t *elapsed)
{
    unsigned r = rd ? vendor_prepare(rd, io->iova + VENDOR_OUT, rd_dst) : 0;
    unsigned w = wr ? vendor_prepare(wr, wr_src, io->iova + VENDOR_IN) : 0;
    uint64_t start, duration;

    vendor_publish();
    start = vendor_ns();
    if (rd)
        io->doorbell(io->context, true, r);
    if (wr)
        io->doorbell(io->context, false, w);
    while ((rd && !vendor_done(rd, r)) || (wr && !vendor_done(wr, w))) {
        if (vendor_ns() - start >= 2000000000ULL)
            return -ETIMEDOUT; /* Outstanding DMA may still own the allocation. */
#ifdef __KERNEL__
        cpu_relax();
#endif
    }
    vendor_acquire();
    duration = vendor_ns() - start;
    if (duration == 0 || duration >= 2000000000ULL)
        return -ERANGE;
    if (elapsed)
        *elapsed += duration;
    return 0;
}

static void vendor_fill(uint32_t *buffer, uint32_t seed)
{
    unsigned word;

    for (word = 0; word < VENDOR_BATCH_BYTES / 4; word++)
        buffer[word] = vendor_le32(seed ^ word);
}

static bool vendor_matches(const uint32_t *buffer, uint32_t seed)
{
    unsigned word;

    for (word = 0; word < VENDOR_BATCH_BYTES / 4; word++)
        if (buffer[word] != vendor_le32(seed ^ word))
            return false;
    return true;
}

/* Only the central submission is timed. The other direction seeds the
 * upper 16 KiB or reads back the lower 16 KiB outside the timed interval.
 * Both staging operations and all word comparisons are included in wall_ns.
 */
static int vendor_batch(struct vendor_io *io, struct vendor_ring *rd, struct vendor_ring *wr,
                        unsigned phase, unsigned serial, uint64_t *elapsed)
{
    uint32_t *out = (uint32_t *)io->memory + VENDOR_OUT / 4;
    uint32_t *in = (uint32_t *)io->memory + VENDOR_IN / 4;
    uint32_t host = 0x5b230000U ^ (serial << 12);
    uint32_t card = 0xe0010000U ^ (serial << 12);
    bool h2c = phase != 1, c2h = phase != 0;
    int rc;

    if (c2h) {
        vendor_fill(out, card);
        rc = vendor_submit(io, rd, NULL, VENDOR_BATCH_BYTES, 0, NULL);
        if (rc)
            return rc;
        vendor_fill(in, ~card);
    }
    if (h2c)
        vendor_fill(out, host);
    rc = vendor_submit(io, h2c ? rd : NULL, c2h ? wr : NULL, 0, VENDOR_BATCH_BYTES, elapsed);
    if (rc)
        return rc;
    if (c2h && !vendor_matches(in, card))
        return -EIO;
    if (h2c) {
        vendor_fill(in, ~host);
        rc = vendor_submit(io, NULL, wr, 0, 0, NULL);
        if (rc)
            return rc;
        if (!vendor_matches(in, host))
            return -EIO;
    }
    return 0;
}

static int vendor_run(struct vendor_io *io,
                      struct vendor_result result[VENDOR_PHASES][VENDOR_TRIALS])
{
    struct vendor_ring rd = {(uint32_t *)io->memory + VENDOR_RD_TABLE / 4, 0};
    struct vendor_ring wr = {(uint32_t *)io->memory + VENDOR_WR_TABLE / 4, 0};
    uint64_t start = vendor_ns();
    unsigned phase, trial, batch, serial = 0;

    for (phase = 0; phase < VENDOR_PHASES; phase++) {
        for (trial = 0; trial < VENDOR_TRIALS; trial++) {
            uint64_t wall = vendor_ns(), elapsed = 0;

            for (batch = 0; batch < VENDOR_BATCHES; batch++) {
                int rc = vendor_batch(io, &rd, &wr, phase, serial++, &elapsed);

                if (rc)
                    return rc;
#ifdef __KERNEL__
                cond_resched();
#endif
                if (vendor_ns() - start > 30000000000ULL)
                    return -ERANGE;
            }
            result[phase][trial].elapsed_ns = elapsed;
            result[phase][trial].wall_ns = vendor_ns() - wall;
        }
    }
    return 0;
}

#ifndef __KERNEL__
static void vendor_doorbell(void *context, bool h2c, unsigned last)
{
    uint64_t control = *(uint64_t *)context;
    write32(control + (h2c ? RD_CSR : WR_CSR) + LAST_DESC, last);
}

static void vendor_enable_writeback(uint64_t control)
{
    for (unsigned i = 0; i < 2; i++) {
        uint64_t regs = control + (i ? WR_CSR : RD_CSR);
        if (read32(regs + LAST_DESC) != 0xff ||
            read32(regs + 0x14) != VENDOR_RING - 1 || read32(regs + 0x18) != 0)
            die("Vendor DMA rings are not at reset. Reload the test SOF.");
    }
    for (unsigned i = 0; i < 2; i++) {
        uint64_t regs = control + (i ? WR_CSR : RD_CSR);
        write32(regs + 0x18, 1);
        if (read32(regs + 0x18) != 1)
            die("Could not enable per-descriptor completion writeback");
    }
}

static void test_vendor_bandwidth(void *memory, uint64_t control)
{
    static const char *names[] = {"H2C", "C2H", "DUPLEX"};
    struct vendor_io io = {&control, memory, iova, vendor_doorbell};
    struct vendor_result results[VENDOR_PHASES][VENDOR_TRIALS];
    const unsigned bytes = VENDOR_BATCHES * VENDOR_BATCH_BYTES;
    _Static_assert(MAPPING_BYTES == (int)VENDOR_MAPPING && H2C_TABLE == (int)VENDOR_RD_TABLE &&
                   C2H_TABLE == (int)VENDOR_WR_TABLE && DATA_BYTES == (int)VENDOR_BATCH_BYTES,
                   "Mismatched vendor DMA memory layout");
    int rc = vendor_run(&io, results);
    if (rc == -ETIMEDOUT)
        die("Vendor DMA completion timed out. Reload the test SOF before retrying.");
    if (rc == -EIO)
        die("Vendor DMA data mismatch");
    if (rc)
        die("Vendor DMA timing out of range");
    if (read32(control + RD_CSR + LAST_DESC) != VENDOR_RING - 1 ||
        read32(control + WR_CSR + LAST_DESC) != VENDOR_RING - 1)
        die("Vendor DMA final descriptor mismatch");
    for (unsigned phase = 0; phase < VENDOR_PHASES; phase++) {
        for (unsigned trial = 0; trial < VENDOR_TRIALS; trial++) {
            struct vendor_result r = results[phase][trial];
            double gb_s = (phase == 2 ? 2.0 : 1.0) * bytes / r.elapsed_ns;
            printf("HAWKEYE_VENDOR_%s trial=%u batches=%u descriptors_per_batch=%u"
                   " bytes_per_direction=%u elapsed_ns=%" PRIu64 " wall_ns=%" PRIu64
                   " GB_s=%.6f integrity=PASS\n",
                   names[phase], trial + 1, VENDOR_BATCHES, VENDOR_BLOCKS, bytes,
                   r.elapsed_ns, r.wall_ns, gb_s);
        }
    }
    puts("HAWKEYE_VENDOR_BANDWIDTH_PASS");
}
#endif
#endif
