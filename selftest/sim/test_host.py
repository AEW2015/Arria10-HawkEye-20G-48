"""Test host checks against temporary sysfs trees without a physical card."""

from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import host


class TestHost(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.pci = root / "devices"
        self.pci.mkdir()
        self.boot = root / "boot_id"
        self.boot.write_text("boot-a")
        for override in (patch.object(host, "BOOT", self.boot), patch.object(host.pcie, "PCI", self.pci),
                         patch.object(host.pcie, "Path", return_value=self.boot)):
            override.start()
            self.addCleanup(override.stop)
        self.port = root / "0001:00:00.0"
        self.card = self.port / "0001:01:00.0"
        self.card.mkdir(parents=True)
        for path in (self.port, self.card):
            (self.pci / path.name).symlink_to(path)
            (path / "current_link_width").write_text("1")
            (path / "current_link_speed").write_text("8.0 GT/s PCIe")
        (self.port / "vendor").write_text("0x14e4")
        (self.port / "device").write_text("0x2712")
        bridge = bytearray(64)
        struct.pack_into("<HH", bridge, 0, 0x14e4, 0x2712)
        bridge[14] = bridge[25] = bridge[26] = 1
        struct.pack_into("<HH", bridge, 32, 0x4000, 0x4000)
        (self.port / "config").write_bytes(bridge)
        (self.port / "resource").write_text("\n".join(["0 0 0"] * 14 + [
            "1b00000000 1b000fffff 200", "0 0 0", "0 0 0"]))
        (self.card / "vendor").write_text("0x1172")
        (self.card / "enable").write_text("0")
        (self.card / "resource").write_text("1b00001000 1b00001fff 40200")
        self.image()

    def image(self, live=0xa149, cached=0xa149, command=0, address=0x40001000):
        data = bytearray(64)
        struct.pack_into("<HHH", data, 0, 0x1172, live, command)
        struct.pack_into("<I", data, 16, address)
        (self.card / "device").write_text(hex(cached))
        (self.card / "config").write_bytes(data)

    def test_idle_pio_to_native_and_translated_bar(self):
        for identity in (0xa148, 0xe001, 0xa149):
            self.image(live=identity, cached=identity, address=0)
            before = host.preflight()
            self.assertEqual(before["status"], "IDLE")
            self.assertEqual((before["bdf"], before["upstream"]), (self.card.name, self.port.name))
            self.image()
            result = host.postflight(before, "gen3x1")
            self.assertEqual(result["status"], "PASS", result)
            self.assertEqual(result["state"]["bars"]["BAR0"]["live_address"], "0x40001000")
        for width in (2, 4, 8):
            for path in (self.port, self.card):
                (path / "current_link_width").write_text(str(width))
            self.assertEqual(host.postflight(before, f"gen3x{width}")["status"], "PASS")

    def test_stale_or_wrong_link(self):
        self.image(cached=0xa148)
        before = host.preflight()
        self.assertNotEqual(before["pci_id"], before["live_id"])
        for options in (dict(cached=0xa148), dict(address=0), dict(live=0xe001, cached=0xe001)):
            self.image(**options)
            self.assertEqual(host.postflight(before, "gen3x1")["status"], "WARNING")
        self.image()
        for link in ("gen3", "gen2x1", "gen3x8", None):
            self.assertEqual(host.postflight(before, link)["status"], "WARNING")
        (self.port / "current_link_width").write_text("8")
        self.assertEqual(host.postflight(before, "gen3x1")["status"], "WARNING")

    def test_refuse_active_unknown_or_ambiguous(self):
        before = host.preflight()

        def rejected():
            with self.assertRaises(RuntimeError):
                host.preflight()
            self.assertEqual(host.postflight(before, "gen3x1")["status"], "WARNING")

        self.image(command=4)
        rejected()
        self.image(live=0x1234)
        rejected()
        (self.card / "config").write_bytes(b"\xff" * 64)
        rejected()
        self.image()
        driver = self.card / "driver"
        driver.symlink_to("drivers/vfio-pci")
        rejected()
        driver.unlink()
        (self.card / "enable").write_text("1")
        rejected()
        (self.card / "enable").write_text("0")
        (self.pci / "0001:01:00.1").symlink_to(self.card)
        with self.assertRaises(RuntimeError):
            host.preflight()

    def test_no_endpoint_boot_change_or_new_slot(self):
        before = host.preflight()
        self.boot.write_text("boot-b")
        self.assertEqual(host.postflight(before, "gen3x1")["status"], "WARNING")
        self.boot.write_text("boot-a")
        entry = self.pci / self.card.name
        entry.unlink()
        self.assertIn("rescan", host.postflight(before, "gen3x1")["message"])
        usb = host.preflight()
        self.assertEqual(usb["status"], "USB_ONLY")
        self.assertEqual(host.postflight(usb, "gen3x1")["status"], "WARNING")
        entry.symlink_to(self.card)
        self.assertEqual(host.postflight(usb, "gen3x1")["status"], "WARNING")
        with patch.object(host.pcie, "PCI", self.pci / "absent"):
            self.assertEqual(host.preflight()["status"], "USB_ONLY")
        (self.card / "vendor").unlink()
        with self.assertRaises(RuntimeError):
            host.preflight()


if __name__ == "__main__":
    unittest.main()
