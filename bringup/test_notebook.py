"""Check the shipped notebook without Jupyter, a cable, or PCIe."""

import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import test_ddr_log, test_scatter_log, test_sfp_log
else:
    import test_ddr_log, test_scatter_log, test_sfp_log


ROOT = Path(__file__).resolve().parent
BOOK = json.loads((ROOT / "HawkEye.ipynb").read_text(encoding="utf-8"))
CELLS = {c["id"]: c for c in BOOK["cells"] if c["cell_type"] == "code"}


class Notebook(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.env = {}
        for guard in (patch.dict("sys.modules", {"matplotlib": None}),
                      patch("builtins.input", side_effect=AssertionError("unexpected prompt")),
                      patch.object(subprocess, "run", side_effect=AssertionError("unexpected device call"))):
            guard.start()
            self.addCleanup(guard.stop)

    def cell(self, key, **edits):
        text = "".join(CELLS[key]["source"])
        for name, value in edits.items():
            line, = [s for s in text.splitlines() if s.startswith(name + " = ")]
            text = text.replace(line, f"{name} = {value!r}")
        with contextlib.redirect_stdout(io.StringIO()):
            exec(compile(text, key, "exec"), self.env)

    def settings(self, mode="reference"):
        self.cell("settings", mode=mode, kit_override=str(ROOT))
        self.env["work"] = self.work

    def test_default_offline_with_saved_results(self):
        charts = []
        for index, (key, cell) in enumerate(CELLS.items(), 1):
            self.assertEqual(index, cell["execution_count"])
            self.assertTrue(cell["outputs"])
            for out in cell["outputs"]:
                self.assertNotEqual(out["output_type"], "error")
                if "image/png" in out.get("data", {}):
                    charts.append(key)
            self.cell(key)
        self.assertEqual(charts, ["timing-plot", "sim-plot"])
        self.assertEqual(self.env["mine"], {})
        self.assertEqual(self.env["mode"], "reference")
        self.assertAlmostEqual(self.env["ceiling"], 7.876923, places=6)
        self.assertEqual(self.env["payload"], 96 * 1024**2)
        self.assertEqual(self.env["failed_offsets"]("B", 17, 2), [1092])

    def test_load_cancelled(self):
        for mode in ("clock", "native"):
            self.settings(mode)
            with patch("builtins.input", return_value="cancel"), self.assertRaises(RuntimeError):
                self.cell("run-jtag")
            self.assertFalse(self.env["mine"])

    def test_host_only(self):
        self.settings("pcie")
        self.cell("run-jtag")
        response = subprocess.CompletedProcess([], 1, json.dumps({"status": "FAIL", "problems": ["BAR0"]}))
        with patch.object(subprocess, "run", return_value=response) as call:
            self.cell("run-host")
        self.assertEqual(call.call_args.args[0][2:], [str(ROOT / "pcie.py"), "--profile", "native",
                                                     "--link", "gen3", "--json"])
        self.assertEqual(self.env["mine"]["pcie"]["status"], "FAIL")
        self.assertNotIn("jtag", self.env["mine"])

    def test_import_and_save(self):
        self.settings()
        fixtures = {"scatter": test_scatter_log.LOG, "ddr": test_ddr_log.RUN, "sfp": test_sfp_log.RUN}
        for name, text in fixtures.items():
            (self.work / name).write_text(text)
        self.cell("import-results", files={"ddr": "ddr", "scatter": "scatter"})
        self.assertNotIn("sfp", self.env["mine"])
        self.cell("sfp-import", sfp_log="sfp")
        self.assertEqual(self.env["mine"]["sfp"]["good"], 50)
        self.cell("save-results", save_as="card.json")
        saved = json.loads((self.work / "card.json").read_text())
        self.assertEqual({k: v["status"] for k, v in saved.items()}, dict.fromkeys(fixtures, "PASS"))
        with self.assertRaises(FileExistsError):
            self.cell("save-results", save_as="card.json")
        self.cell("import-results", files={"scatter": "ddr", "ddr": None})
        self.assertEqual(self.env["mine"]["scatter"]["status"], "REJECTED")
        self.assertNotIn("ddr", self.env["mine"])

    def test_optional_sfp_at_end(self):
        self.assertEqual([c["id"] for c in BOOK["cells"][-4:]],
                         ["sfp", "sfp-results", "sfp-guide", "sfp-import"])
        self.settings()
        self.cell("sfp-import")
        self.assertNotIn("sfp", self.env["mine"])

    def test_auto_width_reports(self):
        for lanes, log in ((1, test_scatter_log.LOG_X1), (2, test_scatter_log.LOG_X2),
                           (4, test_scatter_log.LOG_X4), (8, test_scatter_log.LOG)):
            self.settings()
            host = {"link_target": "gen3", "link_actual": f"gen3x{lanes}", "profile": "native",
                    "width": lanes, "upstream_width": lanes, "speed": "8.0 GT/s PCIe",
                    "upstream_speed": "8 GT/s", "link": "PASS", "status": "PASS", "problems": [],
                    "live_id": "1172:a149", "pci_id": "1172:a149", "bars": {"BAR0": {
                        "status": "PASS", "start": "0x1000", "live_address": "0x1000"}}}
            (self.work / "host.json").write_text(json.dumps(host))
            self.cell("run-host", host_report="host.json")
            self.assertEqual(self.env["mine"]["pcie"]["status"], "PASS")
            (self.work / "scatter").write_text(log)
            self.cell("import-results", files={"scatter": "scatter"})
            self.assertEqual(self.env["mine"]["scatter"]["status"], "PASS")
            host["upstream_width"] = 3
            (self.work / "host.json").write_text(json.dumps(host))
            with self.assertRaises(ValueError):
                self.cell("run-host", host_report="host.json")

    def test_reject_different_link(self):
        self.settings()
        (self.work / "host.json").write_text('{"link_target":"gen2x1","profile":"native"}')
        with self.assertRaises(ValueError):
            self.cell("run-host", host_report="host.json")
