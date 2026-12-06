/* Linux VFIO exerciser for this repository's 1172:e001 on-chip DMA image. */
#define _GNU_SOURCE
#include <endian.h>
#include <fcntl.h>
#include <inttypes.h>
#include <linux/pci_regs.h>
#include <linux/vfio.h>
#include <stdbool.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

enum {
    BAR_CONTROL = VFIO_PCI_BAR0_REGION_INDEX,
    BAR_MEMORY = VFIO_PCI_BAR4_REGION_INDEX,
    RD_CSR = 0x000, WR_CSR = 0x100,
    RC_TABLE_LOW = 0x00, RC_TABLE_HIGH = 0x04,
    EP_FIFO_LOW = 0x08, EP_FIFO_HIGH = 0x0c, LAST_DESC = 0x10,
    RD_FIFO = 0x01000000, WR_FIFO = 0x01002000,
    BLOCK_BYTES = 2048, BLOCKS = 8, DATA_BYTES = BLOCK_BYTES * BLOCKS,
    RING_ENTRIES = 128,
    H2C_TABLE = 0, C2H_TABLE = 0x2000,
    H2C_PAYLOAD = 0x4000, C2H_PAYLOAD = 0x8000,
    MAPPING_BYTES = 0x10000,
};

static const uint64_t iova = UINT64_C(0x10000000);
static int device = -1;
static uint64_t config_base;
static uint16_t original_command;
static bool command_changed;

static void restore_command(void)
{
    if (command_changed) {
        uint16_t command = htole16(original_command & ~PCI_COMMAND_MASTER);
        if (pwrite(device, &command, sizeof(command), config_base + PCI_COMMAND) != sizeof(command))
            fprintf(stderr, "Could not clear PCI bus mastering before closing VFIO\n");
    }
}

static void die(const char *reason)
{
    fprintf(stderr, "%s\n", reason);
    exit(EXIT_FAILURE);
}

static void sysdie(const char *operation)
{
    perror(operation);
    exit(EXIT_FAILURE);
}

static uint64_t region(unsigned index, uint64_t minimum)
{
    struct vfio_region_info info = {.argsz = sizeof(info), .index = index};
    if (ioctl(device, VFIO_DEVICE_GET_REGION_INFO, &info) < 0)
        sysdie("VFIO_DEVICE_GET_REGION_INFO");
    if (info.size < minimum || !(info.flags & VFIO_REGION_INFO_FLAG_READ) ||
        !(info.flags & VFIO_REGION_INFO_FLAG_WRITE))
        die("Expected a readable, writable VFIO region of sufficient size");
    return info.offset;
}

static uint32_t read32(uint64_t offset)
{
    uint32_t value;
    if (pread(device, &value, sizeof(value), offset) != sizeof(value))
        sysdie("VFIO register read");
    return le32toh(value);
}

static void write32(uint64_t offset, uint32_t value)
{
    value = htole32(value);
    if (pwrite(device, &value, sizeof(value), offset) != sizeof(value))
        sysdie("VFIO register write");
}

static int open_endpoint(const char *bdf, int container)
{
    unsigned domain, bus, slot, function;
    char canonical[16], path[128], target[128], group_path[sizeof(target) + 16];
    if (sscanf(bdf, "%x:%x:%x.%x", &domain, &bus, &slot, &function) != 4 ||
        domain > 0xffff || bus > 0xff || slot > 0x1f || function > 7)
        die("Use a full PCI address such as 0000:02:00.0");
    snprintf(canonical, sizeof(canonical), "%04x:%02x:%02x.%x", domain, bus, slot, function);
    if (strcmp(bdf, canonical))
        die("Use the canonical lowercase PCI address");
    snprintf(path, sizeof(path), "/sys/bus/pci/devices/%s/iommu_group", bdf);
    ssize_t length = readlink(path, target, sizeof(target) - 1);
    if (length < 0)
        sysdie("Read PCI IOMMU group");
    target[length] = '\0';
    char *group_name = strrchr(target, '/');
    if (!group_name || !group_name[1] || strlen(group_name) >= sizeof(group_path) - 12 ||
        strspn(group_name + 1, "0123456789") != strlen(group_name + 1))
        die("Invalid IOMMU group");
    snprintf(group_path, sizeof(group_path), "/dev/vfio/%s", group_name + 1);
    int group = open(group_path, O_RDWR | O_CLOEXEC);
    if (group < 0)
        sysdie("Open VFIO group");
    struct vfio_group_status status = {.argsz = sizeof(status)};
    if (ioctl(group, VFIO_GROUP_GET_STATUS, &status) < 0)
        sysdie("VFIO_GROUP_GET_STATUS");
    if (!(status.flags & VFIO_GROUP_FLAGS_VIABLE))
        die("Bind the endpoint to vfio-pci in a viable IOMMU group");
    if (ioctl(group, VFIO_GROUP_SET_CONTAINER, &container) < 0 ||
        ioctl(container, VFIO_SET_IOMMU, VFIO_TYPE1_IOMMU) < 0)
        sysdie("Initialize VFIO Type 1 IOMMU");
    int fd = ioctl(group, VFIO_GROUP_GET_DEVICE_FD, bdf);
    if (fd < 0)
        sysdie("Open VFIO PCI function");
    return fd;
}

static void make_table(uint32_t *table, unsigned first, uint64_t source, uint64_t dest)
{
    for (unsigned n = 0; n < BLOCKS; n++) {
        unsigned id = first + n;
        /* 128 completion words precede the 32-byte descriptor records. */
        table[id] = 0;
        uint32_t *record = table + RING_ENTRIES + id * 8;
        uint64_t src = source + n * BLOCK_BYTES, dst = dest + n * BLOCK_BYTES;
        record[0] = htole32((uint32_t)src);
        record[1] = htole32((uint32_t)(src >> 32));
        record[2] = htole32((uint32_t)dst);
        record[3] = htole32((uint32_t)(dst >> 32));
        record[4] = htole32((BLOCK_BYTES / 4) | (id << 18));
    }
}

static void arm(uint64_t regs, uint64_t table, uint32_t fifo)
{
    write32(regs + RC_TABLE_LOW, (uint32_t)table);
    write32(regs + RC_TABLE_HIGH, (uint32_t)(table >> 32));
    write32(regs + EP_FIFO_LOW, fifo);
    write32(regs + EP_FIFO_HIGH, 0);
}

static int64_t monotonic_ns(void)
{
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t) < 0)
        sysdie("clock_gettime");
    return (int64_t)t.tv_sec * 1000000000 + t.tv_nsec;
}

static void test_phase(void *memory, uint64_t control, uint64_t scratch,
                       unsigned first, bool h2c, bool c2h)
{
    uint32_t *rd = (uint32_t *)((char *)memory + H2C_TABLE);
    uint32_t *wr = (uint32_t *)((char *)memory + C2H_TABLE);
    uint32_t *out = (uint32_t *)((char *)memory + H2C_PAYLOAD);
    uint32_t *in = (uint32_t *)((char *)memory + C2H_PAYLOAD);
    unsigned last = first + BLOCKS - 1;
    for (unsigned word = 0; word < DATA_BYTES / 4; word++) {
        if (h2c)
            out[word] = htole32(0x5b230000U ^ (first << 20) ^ word);
        if (c2h)
            write32(scratch + DATA_BYTES + word * 4, 0xa1480000U ^ (first << 20) ^ word);
        in[word] = 0;
    }
    if (c2h)
        (void)read32(scratch + DATA_BYTES);
    if (h2c)
        make_table(rd, first, iova + H2C_PAYLOAD, 0);
    if (c2h)
        make_table(wr, first, DATA_BYTES, iova + C2H_PAYLOAD);
    atomic_thread_fence(memory_order_seq_cst);
    int64_t start = monotonic_ns();
    if (h2c)
        write32(control + RD_CSR + LAST_DESC, last);
    if (c2h)
        write32(control + WR_CSR + LAST_DESC, last);
    while ((h2c && !((volatile uint32_t *)rd)[last]) ||
           (c2h && !((volatile uint32_t *)wr)[last])) {
        if (monotonic_ns() - start > INT64_C(2000000000))
            die("DMA completion timed out. Reload the test SOF before retrying.");
    }
    int64_t elapsed = monotonic_ns() - start;
    atomic_thread_fence(memory_order_seq_cst);

    for (unsigned word = 0; word < DATA_BYTES / 4; word++) {
        if (h2c && read32(scratch + word * 4) != le32toh(out[word])) {
            fprintf(stderr, "H2C mismatch at byte offset 0x%x\n", word * 4);
            exit(EXIT_FAILURE);
        }
        if (c2h && le32toh(in[word]) != (0xa1480000U ^ (first << 20) ^ word)) {
            fprintf(stderr, "C2H mismatch at byte offset 0x%x\n", word * 4);
            exit(EXIT_FAILURE);
        }
    }
    printf("%s PASS bytes_per_direction=%u elapsed_ns=%" PRId64 "\n",
           h2c && c2h ? "DUPLEX" : h2c ? "H2C" : "C2H", DATA_BYTES, elapsed);
}

int main(int argc, char **argv)
{
    if (argc != 2)
        die("Usage: dma_smoke DOMAIN:BUS:SLOT.FUNCTION");
    int container = open("/dev/vfio/vfio", O_RDWR | O_CLOEXEC);
    if (container < 0)
        sysdie("Open VFIO container");
    if (ioctl(container, VFIO_GET_API_VERSION) != VFIO_API_VERSION ||
        ioctl(container, VFIO_CHECK_EXTENSION, VFIO_TYPE1_IOMMU) <= 0)
        die("The Linux VFIO Type 1 IOMMU API is required");
    device = open_endpoint(argv[1], container);
    config_base = region(VFIO_PCI_CONFIG_REGION_INDEX, 64);
    if (read32(config_base) != UINT32_C(0xe0011172))
        die("Expected the HawkEye 1172:e001 DMA image");
    uint64_t control = region(BAR_CONTROL, 0x200);
    uint64_t scratch = region(BAR_MEMORY, 2 * DATA_BYTES);

    void *memory = mmap(NULL, MAPPING_BYTES, PROT_READ | PROT_WRITE,
                        MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (memory == MAP_FAILED)
        sysdie("Allocate DMA test buffers");
    struct vfio_iommu_type1_dma_map map = {
        .argsz = sizeof(map), .flags = VFIO_DMA_MAP_FLAG_READ | VFIO_DMA_MAP_FLAG_WRITE,
        .vaddr = (uintptr_t)memory, .iova = iova, .size = MAPPING_BYTES,
    };
    if (ioctl(container, VFIO_IOMMU_MAP_DMA, &map) < 0)
        sysdie("Map VFIO DMA buffers");

    uint16_t command;
    if (pread(device, &command, sizeof(command), config_base + PCI_COMMAND) != sizeof(command))
        sysdie("Read PCI command");
    original_command = le16toh(command);
    if (original_command & PCI_COMMAND_MASTER)
        die("Unexpected active bus master; use a freshly loaded DMA image");
    if (atexit(restore_command))
        die("Could not register PCI bus-master cleanup");
    command = htole16(original_command | PCI_COMMAND_MEMORY);
    command_changed = true;
    if (pwrite(device, &command, sizeof(command), config_base + PCI_COMMAND) != sizeof(command))
        sysdie("Enable PCI memory decoding");
    if ((read32(control + RD_CSR + LAST_DESC) & 0xff) != 0xff ||
        (read32(control + WR_CSR + LAST_DESC) & 0xff) != 0xff)
        die("DMA queues are not at reset. Reload the test SOF.");

    arm(control + RD_CSR, iova + H2C_TABLE, RD_FIFO);
    arm(control + WR_CSR, iova + C2H_TABLE, WR_FIFO);
    command = htole16(original_command | PCI_COMMAND_MEMORY | PCI_COMMAND_MASTER);
    if (pwrite(device, &command, sizeof(command), config_base + PCI_COMMAND) != sizeof(command))
        sysdie("Enable PCI bus mastering");
    test_phase(memory, control, scratch, 0, true, false);
    test_phase(memory, control, scratch, 0, false, true);
    test_phase(memory, control, scratch, BLOCKS, true, true);
    puts("HAWKEYE_DMA_SMOKE_PASS");
    return EXIT_SUCCESS;
}
