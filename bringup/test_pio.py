"""PIO fault injection uses a temporary regular file in place of BAR memory."""

from pathlib import Path
import unittest
from unittest.mock import patch

if __package__:
    from . import pio, test_pcie
else:
    import pio, test_pcie


class TestPio(unittest.TestCase):
    def setUp(self):
        bench = test_pcie.TestPcie()
        self.addCleanup(bench.doCleanups)
        bench.setUp()
        bench.image(0xa148, {2: (0xdf200000, 4096, 0x40200)})
        self.device = bench.device
        self.cfg = self.device / "config"
        self.bar = self.device / "resource2"
        self.enable = self.device / "enable"
        self.enable.write_text("0\n")
        self.original = bytes(range(256)) * 16
        self.bar.write_bytes(self.original)
        self.set_command(2)

    def set_command(self, value):
        data = bytearray(self.cfg.read_bytes())
        data[4] = value
        self.cfg.write_bytes(data)

    def exercise(self):
        return pio.run(self.device.name, write_restore=True)

    def test_restore(self):
        self.assertEqual(pio.run(self.device.name)["status"], "BLOCKED")
        result = self.exercise()
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["sweeps"][0]["bar2_readback"]["0x040"], "0x89abcdef")
        self.assertEqual(result["sweeps"][1]["bar2_readback"]["0x040"], "0x76543210")
        self.assertTrue(result["state_restored"])
        self.assertEqual(self.bar.read_bytes(), self.original)

    def test_decode_restored_when_linux_leaves_it_set(self):
        self.set_command(0)
        write = Path.write_text

        def emulate_enable(path, text):
            if path == self.enable and text == "1\n":
                self.set_command(2)
            return write(path, text)

        with patch.object(Path, "write_text", emulate_enable):
            result = self.exercise()
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(self.cfg.read_bytes()[4], 0)
        self.assertEqual(self.enable.read_text(), "0\n")

    def test_fault_restores_scratch(self):
        read = pio.words
        with patch.object(pio, "words", side_effect=[read(bytearray(self.original)), (0,)*4,
                                                   read(bytearray(self.original))]):
            result = self.exercise()
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(result["sweeps"][0]["restored"])
        self.assertEqual(self.bar.read_bytes(), self.original)

    def test_no_false_pass_on_failed_restore(self):
        with patch.object(pio, "words", side_effect=[(1,)*4, pio.PATTERNS, (2,)*4]):
            result = self.exercise()
        self.assertEqual(result["status"], "FAIL")
        self.assertFalse(result["sweeps"][0]["restored"])
        self.assertFalse(result["state_restored"])

    def test_no_access_if_busy_stale_or_wrong_image(self):
        with patch.object(pio.mmap, "mmap") as mm:
            self.enable.write_text("1")
            self.assertEqual(self.exercise()["status"], "BLOCKED")
            self.enable.write_text("0")
            self.set_command(6)
            self.assertEqual(self.exercise()["status"], "BLOCKED")
            self.set_command(2)
            (self.device / "driver").symlink_to("driver-name")
            self.assertEqual(self.exercise()["status"], "BLOCKED")
            (self.device / "driver").unlink()
            data = bytearray(self.cfg.read_bytes())
            data[24:28] = bytes(4)
            self.cfg.write_bytes(data)
            self.assertEqual(self.exercise()["status"], "BLOCKED")
            (self.device / "device").write_text("0xa149")
            self.assertEqual(self.exercise()["status"], "BLOCKED")
            mm.assert_not_called()
