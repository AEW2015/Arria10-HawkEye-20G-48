"""Offline descriptor and receipt tests. The C harness has no device access."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
SOURCE = HERE if (HERE / "vendor_bandwidth.h").is_file() else HERE.parent / "pcie_probe"

# Model the two independent LAST_DESC queues, host mapping and BAR4 RAM.
# Synthetic clock ticks make the distinction between DMA and wall time exact.
HARNESS = r"""
#define _GNU_SOURCE
#include <assert.h>
#include <endian.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { RD_CSR = 0, WR_CSR = 256, LAST_DESC = 16, MAPPING_BYTES = 65536,
       H2C_TABLE = 0, C2H_TABLE = 8192, DATA_BYTES = 16384 };
static const uint64_t iova = UINT64_C(0x123400000);
static uint32_t memory[MAPPING_BYTES / 4], ram[8192];
static unsigned count[2], ctrl[2], concurrent;
static uint64_t now, previous_read;
static const char *fault;

static void die(const char *why)
{
    fprintf(stderr, "%s\n", why);
    exit(1);
}

static uint64_t monotonic_ns(void)
{
    now += !strcmp(fault, "slow") ? 1000000 : 10000;
    return now;
}

static uint32_t read32(uint64_t reg)
{
    unsigned q = reg / 256;
    assert(q < 2);
    switch (reg % 256) {
    case 0x14: return !strcmp(fault, "limit") ? 63 : 127;
    case 0x18: return !strcmp(fault, "control") ? 0 : ctrl[q];
    case 0x10:
        if (!count[q])
            return !strcmp(fault, "busy") ? 7 : 255;
        return !strcmp(fault, "final") ? 7 : (count[q] - 1) % 128;
    default: abort();
    }
}

static void write32(uint64_t reg, uint32_t value)
{
    unsigned q = reg / 256;
    assert(q < 2);
    if (reg % 256 == 0x18) {
        assert(value == 1 && !count[q]);
        ctrl[q] = value;
        return;
    }
    assert(reg % 256 == LAST_DESC && ctrl[q] == 1);
    unsigned first = count[q] % 128;
    assert(value == first + 7 && value < 128);
    uint32_t *table = memory + q * 2048;
    if (!q)
        previous_read = now;
    else if (previous_read == now)
        concurrent++;
    for (unsigned id = first; id <= value; id++) {
        uint32_t *d = table + 128 + 8 * id;
        uint64_t src = le32toh(d[0]) | (uint64_t)le32toh(d[1]) << 32;
        uint64_t dst = le32toh(d[2]) | (uint64_t)le32toh(d[3]) << 32;
        uint64_t offset = (id - first) * 2048;
        uint64_t host = (q ? dst : src) - iova, card = q ? src : dst;
        assert(host == (q ? 32768 : 16384) + offset);
        assert(card == offset || card == 16384 + offset);
        assert(le32toh(d[4]) == ((id << 18) | 512) && !d[5] && !d[6] && !d[7]);
        assert(!table[id]);
        if (q)
            memcpy(memory + host / 4, ram + card / 4, 2048);
        else
            memcpy(ram + card / 4, memory + host / 4, 2048);
        if (q && id == 2 && ((!strcmp(fault, "readback") && card < 16384) ||
                             (!strcmp(fault, "c2h") && card >= 16384)))
            memory[host / 4 + 400] ^= 1;
        if (id == 3 && !strcmp(fault, "missing"))
            continue;
        table[id] = htole32(id == 2 && !strcmp(fault, "status") ? 2U : 1U);
    }
    count[q] += 8;
}

#include "vendor_bandwidth.h"

int main(int argc, char **argv)
{
    assert(argc == 2);
    fault = argv[1];
    vendor_enable_writeback(0);
    test_vendor_bandwidth(memory, 0);
    assert(count[0] == 98304 && count[1] == 98304);
    assert(concurrent == 3072);
    return 0;
}
"""


@unittest.skipUnless(shutil.which("cc"), "C compiler required for the in-memory DMA model")
class TestVendorBandwidth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.exe = Path(directory.name) / "model"
        subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-std=c11",
                        "-I", str(SOURCE), "-x", "c", "-", "-o", str(cls.exe)],
                       input=HARNESS, text=True, check=True, timeout=30)

    def model(self, fault):
        return subprocess.run([str(self.exe), fault], capture_output=True, text=True, timeout=15)

    def test_all_trials_and_wraps(self):
        run = self.model("none")
        self.assertEqual(run.returncode, 0, run.stderr)
        rows = run.stdout.splitlines()
        self.assertEqual(len(rows), 10)
        self.assertEqual(rows.pop(), "HAWKEYE_VENDOR_BANDWIDTH_PASS")
        for i, line in enumerate(rows):
            phase = ("H2C", "C2H", "DUPLEX")[i // 3]
            name, *tokens = line.split()
            fields = dict(token.split("=") for token in tokens)
            self.assertEqual(name, "HAWKEYE_VENDOR_" + phase)
            self.assertGreater(int(fields.pop("wall_ns")), 10240000)
            self.assertEqual(fields, dict(trial=str(i % 3 + 1), batches="1024", descriptors_per_batch="8",
                                          bytes_per_direction="16777216", elapsed_ns="10240000",
                                          GB_s="3.276800" if phase == "DUPLEX" else "1.638400",
                                          integrity="PASS"))

    def test_faults_never_publish_a_rate(self):
        for fault, expected in (("missing", "timed out"), ("status", "timed out"),
                                ("slow", "timing"), ("limit", "reset"), ("busy", "reset"),
                                ("control", "writeback"),
                                ("readback", "data mismatch"), ("c2h", "data mismatch"),
                                ("final", "descriptor mismatch")):
            with self.subTest(fault=fault):
                run = self.model(fault)
                self.assertEqual(run.returncode, 1)
                self.assertIn(expected, run.stderr)
                self.assertEqual(run.stdout, "")


if __name__ == "__main__":
    unittest.main()
