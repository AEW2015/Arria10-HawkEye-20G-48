"""Pi DMA workflow simulation. No real compiler, sudo, PCI devices or modules."""

from contextlib import ExitStack, nullcontext, redirect_stdout
import errno
import hashlib
import io
import json
from pathlib import Path
import shutil
from types import SimpleNamespace
import unittest
from unittest.mock import patch

if __package__:
    from . import pi_benchmark as api, test_pcie
else:
    import pi_benchmark as api
    import test_pcie


class Terminal(io.StringIO):
    def isatty(self):
        return True


class TestPiBenchmark(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.bench = test_pcie.TestPcie()
        self.addCleanup(self.bench.doCleanups)
        self.bench.setUp()
        endpoint, port = self.bench.device, self.bench.port
        self.bdf, self.upstream = endpoint.name, port.name
        self.root = self.bench.pci.parent
        for key, path in (("KIT", "kit"), ("HEADERS", "headers"), ("MODULES", "modules"),
                          ("COMPATIBLE", "compatible"), ("WORK", "work")):
            dest = self.root / path
            if key != "COMPATIBLE":
                dest.mkdir()
            stack.enter_context(patch.object(api, key, dest))
        api.COMPATIBLE.write_bytes(b"raspberrypi,5-model-b\0brcm,bcm2712\0")
        (endpoint / "enable").write_text("0")
        (port / "vendor").write_text("0x14e4")
        (port / "device").write_text("0x2712")
        config = port / "config"
        config.write_bytes(bytes.fromhex("e4141227") + config.read_bytes()[4:])
        for device in (endpoint, port):
            (device / "current_link_width").write_text("1")
        stack.enter_context(patch.object(api.os, "uname", return_value=SimpleNamespace(machine="aarch64")))
        self.uid = stack.enter_context(patch.object(api.os, "geteuid", return_value=1000))
        stack.enter_context(patch.object(api.hawkeye, "reserve", return_value=nullcontext()))
        stack.enter_context(patch.object(api.sys, "stdin", Terminal()))
        stack.enter_context(patch.object(api.sys, "stderr", Terminal()))
        self.prompt = stack.enter_context(patch("builtins.input"))
        self.commands = stack.enter_context(patch.object(api.subprocess, "run", side_effect=self.command))
        stack.enter_context(patch.object(api.pcie, "check", side_effect=self.check))
        stack.enter_context(patch.dict(api.IMAGES))
        (api.KIT / "images").mkdir()
        self.change = {}
        self.result = dict(status="PASS", rc=0, bytes_per_direction=16777216,
                           H2C=[[30_000_000, 80_000_000]] * 3, C2H=[[35_000_000, 80_000_000]] * 3,
                           DUPLEX=[[40_000_000, 115_000_000]] * 3)
        self.gen = 3
        self.lanes = 1
        self.fault = None
        self.image("native.sof")

    def image(self, name):
        self.name = name
        self.module = api.VENDOR if name == "pcie-dma.sof" else api.NATIVE
        if self.module == api.VENDOR:
            self.bench.image(0xe001, {0: (0x1d0008000, 512, 0x14220c), 4: (0x1d0000000, 32768, 0x14220c)})
        self.prompt.return_value = f"TRUST {name} {self.bdf}"
        api.IMAGES[name] = hashlib.sha256(b"image").hexdigest()
        (api.KIT / "images" / name).write_bytes(b"image")
        branch = "vendor" if self.module == api.VENDOR else "native"
        farm = "hawkeye_vendor.c" if branch == "vendor" else "hawkeye_scatter.c"
        for path in ("pi_dma/pi_host.h", f"pi_dma/{branch}/{self.module}.c", f"pi_dma/{branch}/Makefile",
                     f"farm_dma/{branch}/{farm}", "vendor_bandwidth.h"):
            source = api.KIT / path
            source.parent.mkdir(exist_ok=True, parents=True)
            source.write_text("mock")

    def check(self, bdf, upstream, profile, link):
        state = dict(problems=[], link_target=link, kernel="test", boot_id="private")
        api.pcie.inspect_endpoint(api.pcie.PCI / bdf, upstream, profile, state)
        state["status"] = "FAIL" if state["problems"] else "PASS"
        return state

    def command(self, args, **options):
        ok = SimpleNamespace(returncode=0)
        if args[0] == "/usr/bin/make":
            src = Path(args[3])
            self.assertIn(api.WORK, src.parents)
            self.assertTrue((src.parent / "pi_host.h").is_file())
            if self.module == api.VENDOR:
                self.assertTrue((src.parent.parent / "vendor_bandwidth.h").is_file())
            (src / (self.module + ".ko")).write_bytes(b"\x7fELFmock")
            if self.fault == "busy":
                (self.bench.device / "enable").write_text("1")
            return ok
        self.assertEqual(args[:2], ["/usr/bin/sudo", "--"])
        module = api.MODULES / self.module
        if args[2] == "/usr/sbin/rmmod":
            self.assertEqual(args[3:], [self.module])
            if self.fault == "rmmod":
                return SimpleNamespace(returncode=1)
            shutil.rmtree(module)
            (self.bench.device / "driver").unlink()
            if self.fault == "restore":
                (self.bench.device / "enable").write_text("1")
            return ok
        self.assertEqual(args[2], "/usr/sbin/insmod")
        self.assertEqual(Path(args[3]).name, self.module + ".ko")
        self.assertEqual(args[4:6], ["bdf=" + self.bdf, "upstream=" + self.upstream])
        if self.fault == "sudo":
            return SimpleNamespace(returncode=1)
        params = module / "parameters"
        params.mkdir(parents=True)
        (self.bench.device / "driver").symlink_to(module)
        if self.fault == "active":
            (self.bench.device / "enable").write_text("1")
        row = dict(bdf=self.bdf, upstream=self.upstream, gen=self.gen, lanes=self.lanes)
        if self.module == api.VENDOR:
            self.assertEqual(args[6:], [])
            row.update(result=json.dumps(self.result))
        else:
            scatter = self.name.startswith("native.")
            self.assertEqual(args[6:], [f"scatter={int(scatter)}"])
            row.update(result=0, scatter="Y" if scatter else "N", hold="N", smoke_pass="Y", payload=256,
                       target_Bps=787692308, elapsed_ns="120000000,121000000,122000000")
        row.update(self.change)
        for key, value in row.items():
            if value is not None:
                (params / key).write_text(str(value))
        return ok

    def exercise(self, transfer=True):
        return api.run(self.name, self.bdf, self.upstream, f"gen{self.gen}x{self.lanes}", transfer)

    def test_preflight_and_terminal(self):
        self.assertEqual(self.exercise(False)["status"], "NOT_RUN")
        with patch.object(api.sys, "stdin", io.StringIO()):
            self.assertEqual(self.exercise()["status"], "BLOCKED")
        self.uid.return_value = 0
        self.assertEqual(self.exercise()["status"], "BLOCKED")
        self.commands.assert_not_called()
        self.uid.return_value = 1000
        self.prompt.return_value = "no"
        self.assertEqual(self.exercise()["status"], "CANCELLED")
        self.assertEqual(self.commands.call_count, 1)
        self.assertFalse(list(api.WORK.iterdir()))

    def test_host_and_image_checks(self):
        original = api.COMPATIBLE.read_bytes()
        for bad in (b"other,pi\0brcm,bcm2712\0", b"raspberrypi,mock\0brcm,bcm2711\0"):
            api.COMPATIBLE.write_bytes(bad)
            self.assertEqual(self.exercise()["status"], "BLOCKED")
        api.COMPATIBLE.write_bytes(original)
        (self.bench.port / "device").write_text("0x2711")
        self.assertEqual(self.exercise()["status"], "BLOCKED")
        (self.bench.port / "device").write_text("0x2712")
        (self.bench.device / "device").write_text("0xe001")
        self.assertEqual(self.exercise()["status"], "BLOCKED")
        (self.bench.device / "device").write_text("0xa149")
        (api.KIT / "images" / self.name).write_bytes(b"wrong")
        self.assertEqual(self.exercise()["status"], "BLOCKED")
        self.commands.assert_not_called()

    def test_second_preflight(self):
        self.fault = "busy"
        self.assertEqual(self.exercise()["status"], "BLOCKED")
        self.assertEqual(self.commands.call_count, 1)

    def test_scatter_and_gate_miss(self):
        report = self.exercise()
        self.assertEqual(report["status"], "PASS", report)
        self.assertTrue(report["idle"])
        self.assertNotIn("boot_id", report["pcie"])
        self.assertEqual(len(report["evidence"]["trials"]), 3)
        self.change.update(result=-errno.ERANGE, elapsed_ns="150000000,120000000,122000000")
        report = self.exercise()
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["evidence"]["rate_gate"], "FAIL")
        self.assertTrue(report["idle"])

    def test_stock_gen2(self):
        self.image("native.svf")
        self.gen = 2
        for path in (self.bench.port, self.bench.device):
            (path / "current_link_speed").write_text("5 GT/s PCIe")
        self.change.update(target_Bps=400000000, elapsed_ns="240000000,241000000,242000000")
        self.assertEqual(self.exercise()["status"], "PASS")

    def test_exact_rate_gate(self):
        for gen, lanes, limit, bps in ((2, 1, 251658240, 400000000), (3, 1, 127795200, 787692308),
                                       (3, 2, 63897600, 1575384616), (3, 4, 31948800, 3150769231),
                                       (3, 8, 15974400, 6301538462)):
            self.gen, self.lanes = gen, lanes
            for path in (self.bench.port, self.bench.device):
                (path / "current_link_speed").write_text("5 GT/s" if gen == 2 else "8 GT/s")
                (path / "current_link_width").write_text(str(lanes))
            for offset, status in ((0, "PASS"), (1, "FAIL")):
                with self.subTest(gen=gen, lanes=lanes, offset=offset):
                    self.change.update(target_Bps=bps, result=-errno.ERANGE if offset else 0,
                                       elapsed_ns=f"{limit},{limit + offset},{limit}")
                    report = self.exercise()
                    self.assertEqual(report["status"], status, report)
                    self.assertEqual(report["evidence"]["max_ns"], limit)

    def test_smoke_and_vendor(self):
        self.image("pcie-native.sof")
        self.assertEqual(self.exercise()["evidence"]["smoke_bytes_each"], 4)
        self.image("pcie-dma.sof")
        report = self.exercise()
        self.assertEqual(report["status"], "PASS", report)
        rows = report["evidence"]["phases"]
        self.assertEqual(len(rows), 9)
        self.assertAlmostEqual(rows[-1]["gb_s"], 2 * rows[-1]["direction_gb_s"])
        self.result = dict(status="FAIL", stage="reset", rc=-errno.EBUSY)
        report = self.exercise()
        self.assertEqual(report["status"], "FAIL")
        self.assertTrue(report["idle"])

    def test_no_unload_on_missing_or_uncertain_retirement(self):
        for change in (dict(result=None), dict(hold="Y", result=-errno.ETIMEDOUT),
                       dict(bdf="0000:03:00.0"), dict(elapsed_ns="123,0,0")):
            with self.subTest(change=change):
                self.change = change
                self.commands.reset_mock()
                report = self.exercise()
                self.assertEqual(report["status"], "HOLD")
                self.assertEqual(self.commands.call_count, 2)
                self.assertFalse(report["idle"])
                shutil.rmtree(api.MODULES / self.module)
                (self.bench.device / "driver").unlink()
        self.image("pcie-dma.sof")
        self.change = {}
        self.result = dict(status="HOLD", stage="retire", rc=-errno.EIO)
        self.assertEqual(self.exercise()["status"], "HOLD")
        self.assertTrue((api.MODULES / self.module).exists())

    def test_no_unload_on_active_endpoint(self):
        self.fault = "active"
        self.assertEqual(self.exercise()["status"], "HOLD")
        self.assertEqual(self.commands.call_count, 2)
        self.assertTrue((api.MODULES / self.module).exists())

    def test_denied_insert_and_failed_cleanup(self):
        self.fault = "sudo"
        self.assertEqual(self.exercise()["status"], "BLOCKED")
        self.fault = "restore"
        self.assertEqual(self.exercise()["status"], "HOLD")
        (self.bench.device / "enable").write_text("0")
        self.fault = "rmmod"
        self.assertEqual(self.exercise()["status"], "HOLD")

    def test_cli_json(self):
        path = self.root / "result.json"
        args = ["pi_benchmark.py", self.name, "--bdf", self.bdf, "--upstream", self.upstream,
                "--transfer", "--output", str(path), "--json"]
        with patch("sys.argv", args), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(api.main(), 0)
            self.assertEqual(json.loads(out.getvalue()), json.loads(path.read_text()))
            with self.assertRaises(SystemExit):
                api.main()
            self.assertEqual(self.commands.call_count, 3)
