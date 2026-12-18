"""Coordinate the HawkEye notebook. Importing this module never touches hardware."""
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

if __package__:
    from . import hawkeye, ddr_test, interfaces, pcie
else:
    import hawkeye, ddr_test, interfaces, pcie

KIT = Path(__file__).resolve().parent
PCI = ("pcie-pio", "pcie-dma", "pcie-native", "native")
ORDER = ("clock.sof", "clock.svf", "ddr1600.sof", "ddr2400t.sof", "pcie-pio.sof",
         "pcie-dma.sof", "pcie-native.sof", "native.svf", "sfp.sof", "native.sof")
TOOLS = ("openFPGALoader", "jtagconfig", "quartus_pgm", "quartus_stp")


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def inventory():
    """Check even the unselected bitfiles. Hash the bytes again at load time."""
    pinned = {**hawkeye.SOF_SHA256, **ddr_test.SOF_SHA256, **interfaces.SOF_SHA256}
    results = {}
    for name in ORDER:
        profile, fmt = name.split(".")
        sha = (pinned if fmt == "sof" else hawkeye.SHA256)[profile]
        try:
            if profile in hawkeye.SHA256:
                data = hawkeye.image(profile, fmt=fmt)
            elif profile in ddr_test.SOF_SHA256:
                data = ddr_test.image(profile)
            else:
                data = interfaces.image(profile)
            results[name] = {"status": "PASS", "bytes": len(data), "sha256": sha}
            del data
        except OSError:
            results[name] = {"status": "ERROR", "expected_sha256": sha}
    return results


def plan(tools, overclock=False, loopbacks=False):
    """Make optional cases and unavailable backends visible."""
    cases = {}
    for name in ORDER:
        if name == "sfp.sof" and not loopbacks:
            reason = "Optional, requires two electrical loopbacks"
        elif name == "ddr2400t.sof" and not overclock:
            reason = "Experimental overclock not selected"
        else:
            required = TOOLS[:1] if name.endswith(".svf") else (
                TOOLS[:3] if name in ("clock.sof", "native.sof") else TOOLS)
            missing = [tool for tool in required if not tools[tool]]
            reason = "Missing " + ", ".join(missing) if missing else ""
        cases[name] = reason
    return cases


def json_call(command, *, data=None):
    result = subprocess.run(command, input=data, capture_output=True)
    try:
        record = json.loads(result.stdout)
        if not isinstance(record, dict) or "status" not in record or result.returncode not in (0, 1, 2):
            raise ValueError
        if (record["status"] == "PASS") != (result.returncode == 0):
            raise ValueError
    except ValueError:
        raise RuntimeError(f"No valid test receipt (process exit {result.returncode}). Check the station.")
    record.pop("boot_id", None)
    return record


def device(name, link):
    if name == "jtag":
        args = ["hawkeye.py"]
    else:
        profile, fmt = name.split(".")
        if profile in hawkeye.SHA256:
            args = ["hawkeye.py", "--load", profile, "--format", fmt]
        elif profile in ddr_test.SOF_SHA256:
            args = ["ddr_test.py", "--rate", profile[3:], "--overwrite-ddr"]
            if profile == "ddr2400t":
                args.append("--allow-overclock")
        else:
            args = ["interfaces.py", profile]
        if profile in PCI:
            args += ["--link", link]
        args.append("--replace-sram")
    return json_call([sys.executable, "-IB", str(KIT / args[0]), *args[1:], "--json"]
                     if name == "jtag" or args[0] == "hawkeye.py" else
                     [sys.executable, "-B", str(KIT / args[0]), *args[1:], "--json"])


# The SSH path stages only these source files under the login account. It never
# passes an uploaded script to sudo. PIO elevation uses the installed command.
REMOTE = """
import json, sys, tempfile, subprocess
from pathlib import Path
with tempfile.TemporaryDirectory(prefix='hawkeye-') as d:
    for name, text in json.load(sys.stdin).items():
        (Path(d) / name).write_text(text, encoding='utf-8')
    sys.exit(subprocess.call([sys.executable, '-B', *sys.argv[1:]], cwd=d))
"""


def host_check(host, bdf, upstream, link, profile=None, transfer=False):
    if not host or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.@-]*", host):
        raise ValueError("Select local or an SSH destination")
    if link not in pcie.TARGETS or profile not in (*PCI, None):
        raise ValueError("Unknown link or PCIe profile")
    options = ["--json", "--link", link]
    for option, value in (("--bdf", bdf), ("--upstream", upstream)):
        if value:
            if not pcie.BDF.fullmatch(value):
                raise ValueError("Use the full lowercase PCI address")
            options += [option, value]
    if transfer and not (profile and bdf and upstream):
        raise ValueError("Pin both PCI addresses before a transfer")
    script = "host_test.py" if profile else "pcie.py"
    args = ([profile] if profile else []) + options + (["--transfer"] if transfer else [])
    local = host == "local"
    ssh = ["ssh", "-oBatchMode=yes", "-oConnectTimeout=10"]
    if os.environ.get("HAWKEYE_IDENTITY"):
        ssh += ["-oIdentitiesOnly=yes", "-i", os.environ["HAWKEYE_IDENTITY"]]
    ssh += ["--", host]

    def invoke():
        if local:
            return json_call([sys.executable, "-B", str(KIT / script), *args])
        files = {name: (KIT / name).read_text(encoding="utf-8") for name in
                 ("pcie.py", "pio.py", "host_test.py", "scatter_log.py")}
        src = KIT if (KIT / "dma_smoke.c").is_file() else KIT.parent / "pcie_probe"
        for name in ("dma_smoke.c", "vendor_bandwidth.h"):
            files[name] = (src / name).read_text(encoding="utf-8")
        return json_call([*ssh, shlex.join(["python3", "-IB", "-c", REMOTE, script, *args])],
                         data=json.dumps(files).encode())

    with hawkeye.reserve():
        record = invoke()
        if (profile == "pcie-pio" and transfer and record["transfer"] == "BLOCKED"
                and record["reason"].startswith("Access denied")):
            sudo = ["sudo", "-n", "/usr/bin/hawkeye-host-test", *args]
            try:
                record = json_call(sudo if local else [*ssh, shlex.join(sudo)])
            except (RuntimeError, OSError):
                record["reason"] += ". Check sudo -n and the installed hawkeye-host-test command."
        return record


def start(link="gen3", host="local", bdf=None, upstream=None, overclock=False, loopbacks=False,
          offline=False):
    if link not in pcie.TARGETS:
        raise ValueError("Choose gen3, gen3x1/2/4/8 or gen2x1")
    tools = {name: bool(shutil.which(name)) for name in TOOLS}
    record = dict(version=hawkeye.VERSION, started=utc(), link=link, offline=offline,
                  station=platform.system() + " " + platform.machine(), python=platform.python_version(),
                  host="local" if host == "local" else "SSH", tools=tools, overclock=overclock,
                  loopbacks=loopbacks, inventory=inventory(), cases=plan(tools, overclock, loopbacks),
                  images={}, hosts={})
    if offline:
        return record
    if tools["openFPGALoader"]:
        record["jtag"] = device("jtag", link)
    else:
        record["jtag"] = {"status": "BLOCKED", "problem": "Install openFPGALoader"}
    try:
        before = host_check(host, bdf, upstream, link)
    except (OSError, RuntimeError):
        before = {"status": "ERROR", "problems": ["Cannot check the PCIe host or cable lock"]}
    record["before"] = before
    return record


def ready(record):
    if record["offline"]:
        return "Offline"
    if record["jtag"]["status"] != "PASS":
        return "JTAG preflight did not pass"
    if any(row["status"] != "PASS" for row in record["inventory"].values()):
        return "Incomplete or damaged kit"
    before = record["before"]
    # A standalone USB station may have no matching PCI function. Never
    # authorize programming after an ambiguous slot or a failed remote probe.
    local_usb = (record["host"] == "local" and len(before.get("problems", [])) == 1
                 and before["problems"][0].startswith("No matching PCI function"))
    if before["status"] == "ERROR" or (not before.get("bdf") and not local_usb):
        return "Check the host connection and select one slot"
    if before.get("bdf") and (before.get("driver") or before.get("live_id") != before.get("pci_id")
                             or before.get("live_id") not in {item[0] for item in pcie.PROFILES.values()}
                             or int(before.get("command", "5"), 16) & 5
                             or any("Expected upstream" in p for p in before["problems"])):
        return "Stop the driver and DMA, then check PCIe identity and topology"
    return ""


def show(name, row):
    print(f"{row.get('utc', utc())}   {name:<18} {row['status']}", flush=True)
    if row.get("problem"):
        print(row["problem"], flush=True)
    if row.get("measurements"):
        print(" ", json.dumps(row["measurements"]), flush=True)
    if row.get("banks"):
        print(" ", json.dumps(row["banks"]), flush=True)
    if row.get("clock_restored"):
        print("  Si5338 settings restored and read back", flush=True)
    if row.get("transfer"):
        print(" ", row["transfer"], row["reason"], flush=True)


def exercise(record, host="local", confirm=None, checkpoint=None):
    """One attended sequence. Stop changes if clock or DMA recovery is in doubt."""
    if record["images"]:
        raise RuntimeError("Start a new run before programming again")
    block = ready(record)
    if block:
        print(block)
        return
    before = record["before"]
    bdf, upstream = before.get("bdf"), before.get("upstream")
    if confirm is None:
        confirm = input("Idle 5B23 with the reference SO-DIMM only. Replace SRAM, interrupt PCIe, "
                        "overwrite both DDR banks and attempt transfers? Type 5B23 to start. ")
    if confirm != "5B23":
        print("Cancelled before programming.")
        return

    def save():
        if checkpoint:
            checkpoint(record)

    def load(name):
        nonlocal hold
        print(f"\n{utc()}   Loading {name}. Keep power and the cable connected.", flush=True)
        profile, fmt = name.split(".")
        # A lost process may leave a clock profile active.
        clock = profile in ("ddr1600", "ddr2400t", "sfp")
        hold = clock
        row = record["images"][name] = device(name, record["link"])
        hold = row.get("clock_restored") is False or "Clock restoration unconfirmed" in row.get("problem", "")
        if row["status"] == "PASS" and row.get(fmt + "_sha256") != record["inventory"][name]["sha256"]:
            row.update(status="FAIL", problem="Image digest mismatch")
        show(name, row)
        save()
        if row["status"] == "PASS" and profile in PCI:
            if not (bdf and upstream):
                transfer = {"status": "BLOCKED", "transfer": "BLOCKED",
                            "reason": "No PCI function pinned before programming", "utc": utc()}
            else:
                hold = True
                transfer = host_check(host, bdf, upstream, record["link"], profile, True)
                hold = transfer["transfer"] in ("ERROR", "FAIL") and not (
                    transfer.get("evidence", {}).get("trials") or transfer.get("evidence", {}).get("state_restored"))
                slot = transfer.get("pcie", {})
                hold = bool(hold or slot.get("driver") or int(slot.get("command", "0"), 16) & 5)
            record["hosts"][name] = transfer
            show("Host " + name, transfer)
            save()
        return row["status"] == "PASS"

    hold = False
    restore = "native.sof" if not record["cases"]["native.sof"] else "native.svf"
    try:
        for name in ORDER:
            if record["cases"][name] or name == restore:
                continue
            if not load(name) or hold:
                break
    finally:
        try:
            if not hold:
                load(restore)
        finally:
            record["ended"] = utc()
            record["recovery"] = ("HOLD" if hold else record["images"].get(restore, {}).get("status", "ERROR"))
            print("Final native check", record["recovery"], flush=True)
            save()
        if hold:
            raise RuntimeError("Leave the board idle. Verify clock and host cleanup before another load.")
