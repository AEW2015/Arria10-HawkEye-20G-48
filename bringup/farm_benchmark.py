"""Attended Farm-only extension for HawkEye.ipynb. Never run on an unknown board."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import sys
import time
import zipfile

if __package__:
    from . import hawkeye, ddr_test, interfaces, run_all
else:
    import hawkeye
    import ddr_test
    import interfaces
    import run_all

KIT = Path(__file__).resolve().parent
FARM = KIT / "farm_dma"
BDF, PORT = "0000:02:00.0", "0000:00:01.1"
ORDER = ("native.sof", "pcie-dma.sof", "pcie-pio.sof", "pcie-native.sof", "native.svf")
DRIVERS = {"native": "hawkeye_scatter", "vendor": "hawkeye_vendor", "windows": "hawkeye_windows"}

# Compile as the login user. Nothing is loaded here.
BUILD = r"""
from pathlib import Path
import io, json, os, subprocess, sys, tempfile, zipfile
with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
    base = Path(tmp)
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, sources in json.load(sys.stdin).items():
            src = base / name
            src.mkdir()
            for path, contents in sources.items():
                (src / path).write_text(contents)
            subprocess.run(["make", "-s", "-C", "/lib/modules/" + os.uname().release + "/build",
                            "M=" + str(src), "W=1", "modules"], stdout=sys.stderr, check=True)
            archive.write(src / (name + ".ko"), name + ".ko")
        archive.writestr("platform.json", json.dumps(dict(kernel=os.uname().release,
                          boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip())))
    sys.stdout.buffer.write(z.getvalue())
"""

# Verify exactly the bytes approved by the operator before running any of the
# bundle's code under sudo. The only privileged copy lives in a private tmpdir.
BOOTSTRAP = (
    'from pathlib import Path;import hashlib,sys,tempfile,subprocess;'
    'data=Path(sys.argv[1]).read_bytes();'
    'hashlib.sha256(data).hexdigest()==sys.argv[2] or sys.exit("Wrong SHA-256");'
    'd=tempfile.TemporaryDirectory(dir="/run");p=Path(d.name)/"session.pyz";'
    'p.write_bytes(data);sys.exit(subprocess.call(["/usr/bin/python3","-IB",str(p)]))'
)


# This helper runs as the ordinary terminal user. The privileged interpreter
# copies only the SHA-256 pinned bytes into a private directory before use.
LAUNCH = """from pathlib import Path
import hashlib, os, subprocess, sys
p = Path(__file__).with_name("session.pyz")
if os.geteuid() == 0 or not sys.stdin.isatty() or len(sys.argv) != 2:
    raise SystemExit("Use the displayed command as your normal Farm account in a terminal")
if p.parent.stat().st_uid != os.getuid() or p.parent.stat().st_mode & 0o077:
    raise SystemExit("Check the private session directory")
if p.is_symlink() or hashlib.sha256(p.read_bytes()).hexdigest() != sys.argv[1]:
    raise SystemExit("The session changed. Stop and check the notebook.")
print("Verified HawkEye Farm session. Keep this terminal open through finished RESTORED.", flush=True)
sys.exit(subprocess.call(["/usr/bin/sudo", "--", "/usr/bin/python3", "-IB", "-c",
                          %r, str(p), sys.argv[1]]))
""" % BOOTSTRAP


def progress(name, row):
    data = row["evidence"]
    state = row["status"]
    if state == "BLOCKED":
        return f"{name}  BLOCKED before transfer  •  {data.get('reason', 'check PCIe setup')}"
    if state != "PASS":
        return f"{name}  {state}  •  {data.get('stage', 'transfer')}  •  {data.get('rc', '')}"
    prefix = f"{name}  {row['pcie']['link_actual']}  •  data PASS"
    if "elapsed_ns" in data:
        speeds = ", ".join(f"{data['bytes_per_trial'] / ns:.3f}" for ns in data["elapsed_ns"])
        return f"{prefix}  •  {speeds} GB/s C2H  •  80% speed target {data['rate_gate']}"
    if "H2C" in data:
        return prefix + "  •  H2C, C2H and duplex each passed three trials"
    return prefix + ("  •  two BAR2 sweeps restored" if "sweeps" in data else "  •  4 bytes each way")



def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def build_inputs():
    result = {}
    for profile, module in DRIVERS.items():
        result[module] = {path: (FARM / profile / path).read_text()
                          for path in ("Makefile", module + ".c")}
    header = KIT / "vendor_bandwidth.h"
    if not header.exists():
        header = KIT.parent / "pcie_probe/vendor_bandwidth.h"
    result[DRIVERS["vendor"]]["vendor_bandwidth.h"] = header.read_text()
    return result


class Farm:
    def __init__(self, host):
        require(host != "local" and re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.@-]*", host),
                "Select the Farm SSH destination")
        self.ssh = ["ssh", "-oBatchMode=yes", "-oConnectTimeout=10"]
        if os.getenv("HAWKEYE_IDENTITY"):
            self.ssh += ["-oIdentitiesOnly=yes", "-i", os.environ["HAWKEYE_IDENTITY"]]
        self.ssh += ["--", host]
        self.tokens = {name: secrets.token_hex(32).encode() for name in
                       ["begin", "ack", *("loaded-" + n for n in ORDER[1:])]}

    def call(self, script, *args, data=None, timeout=60):
        command = shlex.join(["python3", "-IB", "-c", script, *args])
        response = subprocess.run([*self.ssh, command], capture_output=True, input=data, timeout=timeout)
        if response.returncode:
            raise RuntimeError("Farm action failed. " + response.stderr.decode(errors="replace")[-500:])
        return response.stdout

    def stage(self):
        inputs = build_inputs()
        modules = self.call(BUILD, data=json.dumps(inputs).encode(), timeout=180)
        self.path = self.call('import tempfile; print(tempfile.mkdtemp(prefix="hawkeye-", dir="/var/tmp"))'
                              ).decode().strip()
        require(re.fullmatch(r"/var/tmp/hawkeye-[a-z0-9_]{8}", self.path), "Unexpected staging path")
        self.run_path = "/run/" + Path(self.path).name
        bundle = io.BytesIO()
        hashes = {}
        with zipfile.ZipFile(io.BytesIO(modules)) as built, zipfile.ZipFile(
                bundle, "w", zipfile.ZIP_DEFLATED) as z:
            settings = json.loads(built.read("platform.json"))
            settings.update(stage=self.path, expires=int(time.time()) + 900,
                            tokens={k: digest(v) for k, v in self.tokens.items()})
            z.writestr("session.json", json.dumps(settings))
            for module in DRIVERS.values():
                name = module + ".ko"
                data = built.read(name)
                require(data.startswith(b"\x7fELF"), "Expected a kernel module")
                hashes[name] = digest(data)
                z.writestr(name, data)
            for path, name in ((FARM / "farm_session.py", "__main__.py"),
                               (KIT / "pcie.py", "pcie.py"), (KIT / "pio.py", "pio.py")):
                z.write(path, name)
        data = bundle.getvalue()
        self.sha = digest(data)
        self.call("""from pathlib import Path
import sys
stage = Path(sys.argv[1])
(stage / "session.pyz").write_bytes(sys.stdin.buffer.read())
(stage / "start.py").write_text(sys.argv[2])
""", self.path, LAUNCH, data=data)
        # The operator checks the SHA on this independent station and runs
        # the single command in the Farm's trusted terminal, never in Jupyter.
        self.command = shlex.join(["/usr/bin/python3", "-IB", self.path + "/start.py", self.sha])
        return dict(kernel=settings["kernel"], modules=hashes,
                    source_sha256=digest(json.dumps(inputs, sort_keys=True).encode()))

    def send(self, name):
        self.call("""import sys
from pathlib import Path
p=Path(sys.argv[1])
t=p.with_suffix(".part")
t.write_bytes(sys.stdin.buffer.read())
t.replace(p)
""", self.path + "/" + name, data=self.tokens[name])

    def wait(self, name, timeout=90):
        value = self.call("""import sys,time
from pathlib import Path
directory=Path(sys.argv[1])
deadline=time.monotonic()+int(sys.argv[3])
while time.monotonic() < deadline:
    for key in ("failure",sys.argv[2]):
        p=directory/(key+".json")
        if p.is_file() and p.stat().st_uid==0 and directory.stat().st_uid==0:
            print(p.read_text())
            sys.exit(0)
    time.sleep(.5)
raise SystemExit("Timed out waiting for "+sys.argv[2])
""", self.run_path, name, str(timeout), timeout=timeout + 15)
        row = json.loads(value)
        require(row["status"] != "HOLD", "Leave the board reserved. " + row.get("reason", "DMA hold"))
        return row

    def clean(self):
        self.call("""import sys
from pathlib import Path
d=Path(sys.argv[1])
for item in sys.argv[2:]:
    (d/item).unlink(missing_ok=True)
d.rmdir()
""", self.path, "session.pyz", "start.py", *self.tokens)


def program(name, fd):
    profile, fmt = name.split(".")
    row = {"utc": run_all.utc(), "passed": [], "link_target": "gen3x8"}
    if profile == "native":
        data = hawkeye.image(profile, fmt=fmt)
        hawkeye.check_locked(profile, data, row, fd, fmt)
    else:
        data = interfaces.image(profile)
        selected = ddr_test.program_locked(profile, data, fd, row)
        script = ddr_test.PROJECTS / "pcie_probe/read_link.tcl"
        native = profile == "pcie-native"
        output = ddr_test.quartus_stp(script, ["native"] if native else [], selected, fd)
        row["measurements"].update(interfaces.parse_link(output, native, "gen3x8"))
    return dict(start=row["utc"], sha256=digest(data), measurements=row["measurements"])


def benchmark(host, confirm=None, checkpoint=None, prompt=print):
    """Call only after reserving the workstation, card and isolated PCI bus."""
    f = Farm(host)
    if confirm is None:
        confirm = input("Dedicated trusted 5B23 Farm slot. Load five images and run kernel DMA? Type FARM 5B23. ")
    if confirm != "FARM 5B23":
        return {"status": "CANCELLED"}
    before = run_all.host_check(host, BDF, PORT, "gen3x8")
    require(before.get("live_id") == before.get("pci_id") == "1172:a149"
            and before.get("link_actual") == "gen3x8" and before.get("command") == "0x0"
            and not before.get("driver") and before["bars"]["BAR0"]["live_address"] == "0x0",
            "This extension requires the exact Farm idle baseline")
    manifest = run_all.inventory()
    require(all(v["status"] == "PASS" for v in manifest.values()), "Verify all release files")
    print("Building temporary Farm modules for the running kernel. No sudo needed for the build.", flush=True)
    report = dict(started=run_all.utc(), status="PENDING", images={}, build=f.stage())
    with hawkeye.reserve() as fd:
        hawkeye.check_locked("native", None, {"passed": [], "link_target": "gen3x8"}, fd)
        prompt("Copy this one line to your Farm terminal within 10 minutes. Keep the terminal open.\n" + f.command)
        require(f.wait("ready", 600)["status"] == "READY", "Missing Farm operator")
        # A successful first scan proves the monitor, not the SRAM contents.
        # Program the checked release bytes before permitting bus mastering.
        for index, name in enumerate(ORDER):
            print(run_all.utc(), "Programming", name, flush=True)
            evidence = program(name, fd)
            require(evidence["sha256"] == manifest[name]["sha256"], "Image mismatch")
            f.send("loaded-" + name if index else "begin")
            row = f.wait(name)
            require(row["name"] == name, "Wrong hardware result")
            row["device"] = evidence
            report["images"][name] = row
            print(progress(name, row), flush=True)
            if checkpoint:
                checkpoint(report)
        require(f.wait("finished")["status"] == "RESTORED", "Missing Farm restore")
        f.send("ack")
        hawkeye.check_locked("native", None, {"passed": [], "link_target": "gen3x8"}, fd)
    f.clean()
    report["ended"] = run_all.utc()
    rows = report["images"].values()
    if any(row["status"] != "PASS" for row in rows):
        report["status"] = "INCOMPLETE"
    elif any(row["evidence"].get("rate_gate") == "FAIL" for row in rows):
        report["status"] = "BELOW_TARGET"
    else:
        report["status"] = "PASS"
    report["restored"] = True
    if checkpoint:
        checkpoint(report)
    return report
