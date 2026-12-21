"""Exercise the checker with synthetic Linux sysfs trees, without a card."""

import contextlib
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import pcie
else:
    import pcie


class TestPcie(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.pci = Path(temporary.name) / "devices"
        self.pci.mkdir()
        override = patch.object(pcie, "PCI", self.pci)
        override.start()
        self.addCleanup(override.stop)
        self.port = self.pci.parent / "0000:00:01.1"
        self.device = self.port / "0000:02:00.0"
        self.device.mkdir(parents=True)
        for path in (self.device, self.port):
            (self.pci / path.name).symlink_to(path)
            (path / "current_link_speed").write_text("8.0 GT/s PCIe\n")
            (path / "current_link_width").write_text("8\n")
            (path / "vendor").write_text("0x1172" if path == self.device else "0x8086")
        (self.port / "device").write_text("0x1905")
        self.bridge()
        self.image(0xa149, {0: (0xdf200000, 4096, 0x40200)})

    def bridge(self, memory=(0xdf200000, 0xdf200000), prefetch=(0x1d0000000, 0x1d0000000)):
        data = bytearray(64)
        data[0x0e] = 0x81
        rows = ["0 0 0"] * 17
        # One MiB windows with distinct CPU and PCI bases where applicable.
        for row, offset, pair in ((-3, 0x20, memory), (-2, 0x24, prefetch)):
            if pair is None:
                continue
            host, bus = pair
            rows[row] = f"{host:#x} {host + 0xfffff:#x} {0x22201 if row == -2 else 0x200:#x}"
            low = (bus >> 16) & 0xfff0
            if row == -2:
                low |= 1
                struct.pack_into("<II", data, 0x28, bus >> 32, bus >> 32)
            struct.pack_into("<HH", data, offset, low, low)
        (self.port / "resource").write_text("\n".join(rows))
        (self.port / "config").write_bytes(data)

    def image(self, device_id, bars, bus_offset=0):
        (self.device / "device").write_text(hex(device_id))
        data = bytearray(64)
        struct.pack_into("<HH", data, 0, 0x1172, device_id)
        rows = ["0 0 0"] * 6
        for i, (start, size, flags) in bars.items():
            rows[i] = f"{start:#x} {start + size - 1:#x} {flags:#x}"
            struct.pack_into("<Q", data, 16 + 4 * i, (start - bus_offset) | (flags & 15))
        (self.device / "resource").write_text("\n".join(rows))
        (self.device / "config").write_bytes(data)

    def test_native(self):
        (self.device / "driver").symlink_to("../../drivers/vfio-pci")
        (self.device / "aer_dev_correctable").write_text("RxErr 3\nTOTAL_ERR_COR 4\n")
        (self.port / "aer_rootport_total_err_cor").write_text("5\n")
        report = pcie.check()
        self.assertEqual(report["status"], "PASS", report)
        self.assertEqual(report["driver"], "vfio-pci")
        self.assertEqual(report["profile"], "native")
        self.assertEqual(report["link_target"], "gen3")
        self.assertEqual(report["link_actual"], "gen3x8")
        self.assertEqual(pcie.check(link="gen3x8")["link_actual"], "gen3x8")
        self.assertEqual(pcie.check(link="gen3x1")["status"], "FAIL")
        self.assertEqual(report["aer"]["endpoint"]["aer_dev_correctable"], 4)
        self.assertEqual(report["aer"]["upstream"]["aer_rootport_total_err_cor"], 5)

    def test_pio_and_dma(self):
        self.image(0xa148, {2: (0xdf200000, 4096, 0x40200)})
        self.assertEqual(pcie.check(profile="pio")["status"], "PASS")
        self.assertEqual(pcie.check(self.device.name, profile="native")["status"], "FAIL")
        self.image(0xe001, {0: (0x1d0008000, 512, 0x14220c), 4: (0x1d0000000, 32768, 0x14220c)})
        report = pcie.check(profile="dma")
        self.assertEqual(report["status"], "PASS", report)
        self.assertEqual(report["bars"]["BAR4"]["live_address"], "0x1d0000000")
        self.image(0xe001, {0: (0x1d0008000, 512, 0x14220c)})
        self.assertEqual(pcie.check()["status"], "FAIL")

    def test_pi_translated_resource_and_x1(self):
        self.bridge((0x1b00000000, 0x40000000), None)
        self.image(0xa149, {0: (0x1b00001000, 4096, 0x40200)}, 0x1ac0000000)
        for path in (self.port, self.device):
            (path / "current_link_width").write_text("1")
            (path / "current_link_speed").write_text("5.0 GT/s PCIe")
        self.assertEqual(pcie.check()["status"], "FAIL")
        self.assertEqual(pcie.check(link="gen3x1")["status"], "FAIL")
        args = ["pcie.py", "--link", "gen2x1", "--json"]
        with patch("sys.argv", args), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(pcie.main(), 0)
        report = json.loads(out.getvalue())
        self.assertEqual(report["link_target"], "gen2x1")
        self.assertEqual(report["link_actual"], "gen2x1")
        self.assertEqual(report["bars"]["BAR0"]["bus_address"], "0x40001000")
        (self.port / "current_link_speed").write_text("8.0 GT/s PCIe")
        self.assertEqual(pcie.check(link="gen2x1")["status"], "FAIL")
        (self.device / "current_link_speed").write_text("8.0 GT/s PCIe")
        self.assertEqual(pcie.check(link="gen3x1")["link_actual"], "gen3x1")
        self.assertEqual(pcie.check()["status"], "PASS")

    def test_gen3_widths_cli(self):
        for width in (1, 2, 4, 8):
            for path in (self.device, self.port):
                (path / "current_link_width").write_text(str(width))
            actual = f"gen3x{width}"
            for target in (None, "gen3", actual):
                with self.subTest(width=width, target=target):
                    args = ["pcie.py", "--profile", "native", "--json"]
                    if target:
                        args.extend(["--link", target])
                    with patch("sys.argv", args), contextlib.redirect_stdout(io.StringIO()) as out:
                        self.assertEqual(pcie.main(), 0)
                    report = json.loads(out.getvalue())
                    self.assertEqual(report["status"], "PASS")
                    self.assertEqual(report["problems"], [])
                    self.assertEqual(report["link_target"], target or "gen3")
                    self.assertEqual(report["link_actual"], actual)
            for other in (1, 2, 4, 8):
                if other != width:
                    self.assertEqual(pcie.check(link=f"gen3x{other}")["status"], "FAIL")

    def test_gen3_x1_stale_bar(self):
        for path in (self.device, self.port):
            (path / "current_link_width").write_text("1")
        config = self.device / "config"
        data = bytearray(config.read_bytes())
        data[16:20] = bytes(4)
        config.write_bytes(data)
        report = pcie.check()
        self.assertEqual(report["link"], "PASS")
        self.assertEqual(report["link_actual"], "gen3x1")
        self.assertEqual(report["bars"]["BAR0"]["status"], "FAIL")
        self.assertEqual(report["status"], "FAIL")

    def test_gen3_requires_agreement_and_supported_width(self):
        for endpoint, upstream in ((1, 8), (8, 1), (2, 4), (4, 2), (3, 3), (16, 16)):
            with self.subTest(endpoint=endpoint, upstream=upstream):
                (self.device / "current_link_width").write_text(str(endpoint))
                (self.port / "current_link_width").write_text(str(upstream))
                report = pcie.check()
                self.assertEqual(report["link"], "FAIL")
                self.assertEqual(report["status"], "FAIL")
                self.assertNotIn("link_actual", report)

    def test_translation_mismatch_and_ambiguous_windows(self):
        self.bridge((0xdf200000, 0x40000000), None)
        self.assertEqual(pcie.check()["status"], "FAIL")
        self.bridge(None, None)
        self.assertEqual(pcie.check()["status"], "FAIL")
        self.bridge(prefetch=(0xdf200000, 0x1d0000000))
        self.assertEqual(pcie.check()["status"], "FAIL")
        self.bridge(prefetch=(0x1d0000000, 0xdf200000))
        self.assertEqual(pcie.check()["status"], "FAIL")
        self.bridge()
        data = bytearray((self.port / "config").read_bytes())
        struct.pack_into("<H", data, 0x22, 0xdf30)
        (self.port / "config").write_bytes(data)
        self.assertEqual(pcie.check()["status"], "ERROR")

    def test_translated_64bit_and_zero_bar(self):
        self.bridge(None, (0x1b00000000, 0x1d0000000))
        self.image(0xe001, {0: (0x1b00008000, 512, 0x14220c), 4: (0x1b00000000, 32768, 0x14220c)},
                   0x1b00000000 - 0x1d0000000)
        self.assertEqual(pcie.check()["status"], "PASS")
        self.bridge(None, (0x1b00000000, 0xd0000000))
        self.assertEqual(pcie.check()["status"], "FAIL")
        self.bridge((0xdf200000, 0), None)
        self.image(0xa149, {0: (0xdf200000, 4096, 0x40200)}, 0xdf200000)
        self.assertEqual(pcie.check()["status"], "FAIL")

    def test_pi5_gen3x1_at_translated_zero(self):
        (self.port / "vendor").write_text("0x14e4")
        (self.port / "device").write_text("0x2712")
        for node in (self.port, self.device):
            (node / "current_link_width").write_text("1")
        cpu = 0x1b00000000
        self.bridge((cpu, 0), None)
        self.image(0xa149, {0: (cpu, 4096, 0x40200)}, cpu)
        report = pcie.check(link="gen3x1")
        self.assertEqual(report["status"], "PASS", report)
        self.assertEqual(report["bars"]["BAR0"]["bus_address"], "0x0")
        self.image(0xe001, {0: (cpu + 32768, 512, 0x14220c), 4: (cpu, 32768, 0x14220c)}, cpu)
        self.assertEqual(pcie.check(link="gen3x1")["status"], "PASS")
        self.bridge((cpu, 0x40000000), None)
        self.assertEqual(pcie.check(link="gen3x1")["status"], "FAIL")

    def test_config_differs_from_kernel(self):
        self.image(0xa148, {2: (0xdf200000, 4096, 0x40200)})
        config = self.device / "config"
        data = bytearray(config.read_bytes())
        data[24:28] = bytes(4)
        config.write_bytes(data)
        stale = pcie.check()
        self.assertEqual(stale["status"], "FAIL")
        self.assertEqual(stale["link"], "PASS")
        self.assertEqual(stale["bars"]["BAR2"]["status"], "FAIL")
        config.write_bytes(b"\xff" * 64)
        report = pcie.check()
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["live_id"], "ffff:ffff")
        config.write_bytes(data[:4])
        self.assertEqual(pcie.check()["status"], "ERROR")

    def test_wrong_allocation(self):
        for size, flags in ((1024, 0x40200), (4096, 0x100), (4096, 0x20000200)):
            self.image(0xa149, {0: (0xdf200000, size, flags)})
            self.assertEqual(pcie.check()["status"], "FAIL")

    def test_wrong_slot_or_link(self):
        self.assertEqual(pcie.check(self.device.name, "0000:00:01.0")["status"], "FAIL")
        self.assertEqual(pcie.check("0000:01:00.0")["status"], "FAIL")
        self.assertEqual(pcie.check("../devices")["status"], "ERROR")
        (self.port / "current_link_speed").write_text("5.0 GT/s PCIe")
        self.assertEqual(pcie.check()["status"], "FAIL")
        (self.port / "current_link_speed").write_text("8.0 GT/s PCIe")
        (self.device / "current_link_width").write_text("4")
        self.assertEqual(pcie.check()["status"], "FAIL")

    def test_ambiguous_and_explicit(self):
        (self.pci / "0000:03:00.0").symlink_to(self.device)
        self.assertEqual(pcie.check()["status"], "FAIL")
        self.assertEqual(pcie.check(self.device.name)["status"], "PASS")

    def test_cli_json(self):
        for profile, code in (("native", 0), ("pio", 1)):
            args = ["pcie.py", "--profile", profile, "--upstream", self.port.name, "--json"]
            with patch("sys.argv", args), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(pcie.main(), code)
                self.assertEqual(json.loads(out.getvalue())["status"], "FAIL" if code else "PASS")


if __name__ == "__main__":
    unittest.main()
