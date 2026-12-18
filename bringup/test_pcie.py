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
        self.image(0xa149, {0: (0xdf200000, 4096, 0x40200)})

    def image(self, device_id, bars):
        (self.device / "device").write_text(hex(device_id))
        data = bytearray(64)
        struct.pack_into("<HH", data, 0, 0x1172, device_id)
        rows = ["0 0 0"] * 6
        for i, (start, size, flags) in bars.items():
            rows[i] = f"{start:#x} {start + size - 1:#x} {flags:#x}"
            struct.pack_into("<Q", data, 16 + 4 * i, start | (flags & 15))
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
        self.image(0xe001, {0: (0xd0008000, 512, 0x14220c)})
        self.assertEqual(pcie.check()["status"], "FAIL")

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
