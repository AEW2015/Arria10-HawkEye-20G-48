"""Offline host dispatcher tests. No VFIO, PCI or DMA device access."""

import contextlib
import hashlib
import io
import json
from subprocess import CompletedProcess
import unittest
from unittest.mock import patch

if __package__:
    from . import host_test, test_pcie, test_scatter_log
else:
    import host_test, test_pcie, test_scatter_log


def output(text, rc=0, error=""):
    return CompletedProcess([], rc, text.encode(), error.encode())


def vendor_output(elapsed=8388608, wall=25165824):
    return "".join(
        f"HAWKEYE_VENDOR_{phase} trial={trial} batches=1024 descriptors_per_batch=8 "
        f"bytes_per_direction=16777216 elapsed_ns={elapsed} wall_ns={wall} "
        f"GB_s={(33554432 if phase == 'DUPLEX' else 16777216) / elapsed:.6f} integrity=PASS\n"
        for phase in ("H2C", "C2H", "DUPLEX") for trial in (1, 2, 3)
    ) + "HAWKEYE_VENDOR_BANDWIDTH_PASS\n"


class TestHost(unittest.TestCase):
    def setUp(self):
        bench = test_pcie.TestPcie()
        self.addCleanup(bench.doCleanups)
        bench.setUp()
        self.bench = bench

    def test_read_only_and_missing_group(self):
        with patch.object(host_test, "run_dma") as dma:
            result = host_test.run("native")
            self.assertEqual(result["transfer"], "NOT_RUN")
            self.assertEqual(result["status"], "PASS")
            self.assertNotIn("boot_id", result["pcie"])
            result = host_test.run("native", transfer=True)
            self.assertEqual(result["transfer"], "BLOCKED")
            self.assertIn("IOMMU", result["reason"])
            group = self.bench.pci.parent / "32"
            group.mkdir()
            (self.bench.device / "iommu_group").symlink_to(group)
            self.assertIn("vfio-pci", host_test.run("native", transfer=True)["reason"])
            dma.assert_not_called()

    def test_stale_bar_and_wrong_id(self):
        with patch.object(host_test, "run_dma") as dma, patch.object(host_test.pio, "run") as pio:
            self.assertEqual(host_test.run("pcie-pio", transfer=True)["transfer"], "BLOCKED")
            cfg = self.bench.device / "config"
            data = bytearray(cfg.read_bytes())
            data[16:20] = bytes(4)
            cfg.write_bytes(data)
            result = host_test.run("pcie-native", transfer=True)
            self.assertEqual(result["transfer"], "BLOCKED")
            self.assertIn("BAR0", result["reason"])
            dma.assert_not_called()
            pio.assert_not_called()

    def test_pio_dispatch(self):
        self.bench.image(0xa148, {2: (0xdf200000, 4096, 0x40200)})
        with patch.object(host_test.pio, "run", return_value={"status": "PASS"}) as pio:
            self.assertEqual(host_test.run("pcie-pio", transfer=True)["status"], "PASS")
            pio.assert_called_once_with(self.bench.device.name, write_restore=True,
                                        upstream=self.bench.port.name, link="gen3x8")

    def test_native_marker(self):
        self.assertEqual(host_test.decode("pcie-native", output("HAWKEYE_NATIVE_DMA_PASS"), 1)["status"], "PASS")
        with self.assertRaises(ValueError):
            host_test.decode("pcie-native", output("HAWKEYE_NATIVE_DMA_PASS", error="cleanup failed"), 1)

    def test_vendor_bandwidth_dispatch(self):
        self.bench.image(0xe001, {0: (0x1d0008000, 512, 0x14220c), 4: (0x1d0000000, 32768, 0x14220c)})
        with patch.object(host_test, "prerequisites"), patch.object(host_test.os, "geteuid", return_value=1000), \
                patch.object(host_test.subprocess, "run", side_effect=[output(""), output(vendor_output())]) as run:
            result = host_test.run("pcie-dma", transfer=True)
        compile_call, transfer = run.call_args_list
        data = compile_call.kwargs["input"]
        self.assertNotIn(b'#include "vendor_bandwidth.h"', data)
        self.assertIn(b"vendor_submit(", data)
        self.assertEqual(transfer.args[0][1:], ["--vendor-bandwidth", self.bench.device.name])
        self.assertEqual(result["transfer"], "PASS")
        info = result["evidence"]
        self.assertEqual(info["source_sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(len(info["phases"]), 9)
        self.assertEqual(info["phases"][0]["gb_s"], 2.0)
        duplex = info["phases"][-1]
        self.assertEqual(duplex["phase"], "DUPLEX")
        self.assertEqual(duplex["gb_s"], 4.0)
        self.assertEqual(duplex["direction_gb_s"], 2.0)
        self.assertAlmostEqual(duplex["wall_gb_s"], 4 / 3)

    def test_vendor_complete_receipt_required(self):
        log = vendor_output()
        for invalid in (log.replace("trial=2", "trial=1", 1), log.replace("GB_s=4.", "GB_s=2."),
                        log.replace("16777216", "16384"), log.replace("integrity=PASS", "integrity=FAIL", 1),
                        log.rsplit("\n", 2)[0], "HAWKEYE_DMA_SMOKE_PASS",
                        vendor_output(wall=5000000), vendor_output(wall=4_000_000_000)):
            with self.assertRaises(ValueError):
                host_test.decode("pcie-dma", output(invalid), 8, "gen3x8")
        for result in (output(log, rc=1), output(log, error="cleanup failed")):
            with self.assertRaises(ValueError):
                host_test.decode("pcie-dma", result, 8, "gen3x8")
        slower = output(vendor_output(elapsed=25_165_824, wall=70_000_000))
        self.assertEqual(host_test.decode("pcie-dma", slower, 1, "gen3x1")["status"], "PASS")
        with self.assertRaises(ValueError):
            host_test.decode("pcie-dma", slower, 1, "gen2x1")

    def test_dma_cleanup_required(self):
        def simulated_dma(profile, host):
            if dirty:
                cfg = self.bench.device / "config"
                data = bytearray(cfg.read_bytes())
                data[4] = 4
                cfg.write_bytes(data)
            return output("HAWKEYE_NATIVE_DMA_PASS"), "mock"

        for dirty in (False, True):
            with patch.object(host_test, "prerequisites"), patch.object(host_test, "run_dma", simulated_dma):
                result = host_test.run("pcie-native", transfer=True)
            self.assertEqual(result["postflight"]["state_restored"], not dirty)
            self.assertEqual(result["transfer"], "FAIL" if dirty else "PASS")

    def test_scatter(self):
        result = host_test.decode("native", output(test_scatter_log.LOG), 8)
        self.assertEqual(len(result["trials"]), 3)
        self.assertAlmostEqual(result["trials"][0]["gb_s"], 6.7108864)
        with self.assertRaises(ValueError):
            host_test.decode("native", output(test_scatter_log.LOG), 1)
        with self.assertRaises(ValueError):
            host_test.decode("native", output(test_scatter_log.LOG, rc=1), 8)

    def test_json_cli(self):
        with patch("sys.argv", ["host_test.py", "native", "--json"]), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(host_test.main(), 0)
        self.assertEqual(json.loads(out.getvalue())["transfer"], "NOT_RUN")
