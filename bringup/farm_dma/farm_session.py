"""Farm terminal side of a single attended, checksum-pinned DMA run.

The operator starts this bundle under sudo. It accepts one-use stage
confirmations only. The controller has no general privileged command channel.
"""
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import struct
import subprocess
import sys
import tempfile
import time
import zipfile

import pcie
import pio

BDF, PORT = "0000:02:00.0", "0000:00:01.1"
EP, BRIDGE = pcie.PCI / BDF, pcie.PCI / PORT
BUS = Path("/sys/class/pci_bus/0000:02")
BOOT = Path("/proc/sys/kernel/random/boot_id")
ORDER = ("native.sof", "pcie-dma.sof", "pcie-pio.sof", "pcie-native.sof", "native.svf")
NATIVE = "hawkeye_scatter"
VENDOR = "hawkeye_vendor"
WINDOWS = "hawkeye_windows"


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def topology(present):
    root = BRIDGE.resolve(strict=True)
    require(pcie.cached_id(root) == "8086:1905" and pcie.header(root)[:4] == bytes.fromhex("86800519"),
            "Unexpected Farm root port")
    require(BUS.resolve(strict=True).parent.parent == root, "Unexpected PCI bus path")
    slots = sorted(p.name for p in root.iterdir() if pcie.BDF.fullmatch(p.name))
    require(slots == ([BDF] if present else []), "Unexpected devices on the test port")
    if present:
        require(EP.resolve(strict=True).parent == root and not (EP / "driver").is_symlink()
                and int((EP / "enable").read_text()) == 0, "Device in use")
    require(not list(Path("/sys/module").glob("hawkeye*")), "Other HawkEye driver present")


def inspect(profile):
    topology(True)
    state = pcie.check(BDF, PORT, profile, "gen3x8")
    require(state.pop("boot_id") == BOOT.read_text().strip(), "Boot changed")
    require(state.get("pci_id") == state.get("live_id") == pcie.PROFILES[profile][0]
            and state.get("link") == "PASS" and not int(state["command"], 16) & 5,
            "Unexpected ID, link or PCI command flags")
    return state


def native_bar(state, address):
    """Mirror the assigned 32-bit x86 bus address while idle, then restore."""
    now = inspect("native")
    bar = now["bars"]["BAR0"]
    bus = int(bar["bus_address"], 16)
    require(now["command"] == "0x0" and now["bars"] == state["bars"] and
            bar["bytes"] == 4096 and 0 < bus < 2**32 and bus % 4096 == 0 and
            int(bar["start"], 16) == bus and not (int(bar["flags"], 16) & 15)
            and address in (0, bus) and int(bar["live_address"], 16) in (0, bus),
            "Unexpected native BAR or command")
    with (EP / "config").open("r+b", buffering=0) as cfg:
        require(os.pwrite(cfg.fileno(), struct.pack("<I", address), 16) == 4, "Short BAR0 write")
    require(struct.unpack_from("<I", pcie.header(EP), 16)[0] == address, "BAR0 readback failed")


def driver(module, scatter, directory):
    """Load only this bundle's fixed module. Retain resources on a missing DMA fence."""
    param = Path("/sys/module") / module / "parameters"
    args = ["bdf=" + BDF, "scatter=" + str(int(scatter))] if module == NATIVE else []
    subprocess.run(["/usr/sbin/insmod", directory / (module + ".ko"), *args], check=True)
    if module == NATIVE:
        rc = int((param / "result").read_text())
        hold = (param / "hold").read_text().strip() != "N"
        data = dict(rc=rc, status="HOLD" if hold else "PASS" if rc in (0, -errno.ERANGE) else "FAIL",
                    mps=int((param / "payload").read_text()))
        if data["status"] == "PASS":
            data["smoke_bytes_each"] = 4
            if scatter:
                data.update(elapsed_ns=[int(v) for v in (param / "elapsed_ns").read_text().split(",")],
                            bytes_per_trial=96 * 1024**2, rate_gate="PASS" if rc == 0 else "FAIL")
    else:
        data = json.loads((param / "result").read_text())
    require(data["status"] in ("PASS", "FAIL"), "DMA not retired. Retain module, board and buffers.")
    subprocess.run(["/usr/sbin/rmmod", module], check=True)
    require(not param.exists(), "Module still loaded")
    return data


def assign_class_zero(profile, state, directory):
    """Allocate only the two known class-zero layouts with no prior BAR assignment."""
    if (profile not in ("pio", "dma") or state["command"] != "0x0" or state["status"] != "FAIL"
            or (int((EP / "class").read_text(), 16) >> 8) != 0):
        return None
    expected = pcie.PROFILES[profile][1]
    bars = state.get("bars", {})
    for i, size in expected.items():
        bar = bars.get(f"BAR{i}", {})
        if bar.get("start") != "0x0" or bar.get("live_address") != "0x0" or bar.get("bytes") != size:
            return None
    # No MMIO or DMA here. Reinspect the allocation and live registers before use.
    before = pcie.bridge_windows(BRIDGE)
    attempt = subprocess.run(["/usr/sbin/insmod", directory / (WINDOWS + ".ko")],
                             stderr=subprocess.PIPE, text=True)
    rc = attempt.returncode
    if rc == 0:
        subprocess.run(["/usr/sbin/rmmod", WINDOWS], check=True)
    require(not (Path("/sys/module") / WINDOWS).exists(), "Window helper still loaded")
    require(pcie.bridge_windows(BRIDGE) == before, "Unexpected upstream change")
    error = (attempt.stderr or "").strip().replace(str(directory), "<private>")[-240:]
    return {"before": bars, "method": "pci_assign_resource", "rc": rc, "error": error}


def measure(name, directory):
    profile = {"pcie-dma.sof": "dma", "pcie-pio.sof": "pio"}.get(name, "native")
    state = inspect(profile)
    original = state["bars"].get("BAR0", {}).get("live_address")
    if profile == "native" and original == "0x0":
        native_bar(state, int(state["bars"]["BAR0"]["bus_address"], 16))
    allocation = assign_class_zero(profile, state, directory)
    active = inspect(profile)
    if allocation:
        active["allocation"] = allocation
        require(active["command"] == "0x0", "Command changed during resource assignment")
    if active["status"] != "PASS" or (allocation and allocation["rc"]):
        reason = " ".join(active["problems"])
        if allocation and allocation["rc"]:
            reason = "Linux could not allocate the missing windows. " + allocation["error"] + " " + reason
        data = dict(status="BLOCKED", reason=reason)
    elif profile == "pio":
        data = pio.run(BDF, write_restore=True, upstream=PORT, link="gen3x8")
        data.pop("pcie", None)
        require(data.get("state_restored") or data["status"] == "BLOCKED", "PIO restore failed")
    else:
        data = driver(VENDOR if profile == "dma" else NATIVE, name.startswith("native."), directory)
    after = inspect(profile)
    for key in ("live_id", "bars", "command", "driver", "link_actual"):
        require(after[key] == active[key], "Postflight changed " + key)
    if profile == "native" and original == "0x0":
        native_bar(after, 0)
    return dict(status=data["status"], name=name, start=active["utc"], end=after["utc"],
                pcie=active, aer_after=after["aer"], evidence=data, idle=True)


def rescan():
    topology(False)
    # The secondary bus contains only the released function. No global PCI rescan.
    (BUS / "rescan").write_text("1\n")
    for _ in range(50):
        if EP.exists():
            break
        time.sleep(0.1)
    topology(True)


def receipt(directory, name, row):
    path = directory / (name + ".json")
    temp = path.with_suffix(".part")
    temp.write_text(json.dumps(row, sort_keys=True))
    temp.chmod(0o644)
    temp.replace(path)
    print(name, row.get("status"), row.get("reason", ""), flush=True)
    data = row.get("evidence", {})
    if data.get("rate_gate"):
        print("  Data verified. Scatter 80% speed target", data["rate_gate"], flush=True)
    if data.get("reason"):
        print(" ", data["reason"], flush=True)


def wait_signal(settings, name, seconds=500):
    """Only a matching precommitted token advances the fixed schedule."""
    deadline = time.monotonic() + seconds
    path = Path(settings["stage"]) / name
    while time.monotonic() < deadline:
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            time.sleep(0.5)
            continue
        try:
            token = os.read(fd, 129)
        finally:
            os.close(fd)
        require(hashlib.sha256(token).hexdigest() == settings["tokens"][name], "Unexpected stage")
        return
    raise RuntimeError("Controller timed out at " + name)


def session(settings, directory, out):
    receipt(out, "ready", {"status": "READY"})
    wait_signal(settings, "begin", 500)
    require(BOOT.read_text().strip() == settings["boot"], "Unexpected Farm boot")
    initial = inspect("native")
    require(initial["command"] == "0x0" and initial["bars"]["BAR0"]["live_address"] == "0x0",
            "Unexpected initial state")
    power = BRIDGE / "power/control"
    policy = power.read_text().strip()
    require(policy in ("on", "auto"), "Unknown power policy")
    power.write_text("on\n")
    try:
        for index, name in enumerate(ORDER):
            if index:
                wait_signal(settings, "loaded-" + name)
                rescan()
            record = measure(name, directory)
            if index + 1 < len(ORDER):
                topology(True)
                (EP / "remove").write_text("1\n")
                topology(False)
            else:
                # Recreate the original disabled, raw-zero native handoff.
                final = inspect("native")
                if final["bars"]["BAR0"]["live_address"] != "0x0":
                    native_bar(final, 0)
                final = inspect("native")
                for key in ("bars", "command", "driver", "live_id", "link_actual"):
                    require(initial[key] == final[key], "Initial state differs at " + key)
            receipt(out, name, record)
    finally:
        power.write_text(policy + "\n")
    require(power.read_text().strip() == policy, "Root port power policy did not restore")
    receipt(out, "finished", {"status": "RESTORED"})
    wait_signal(settings, "ack", 60)


def main():
    require(os.geteuid() == 0, "Use the displayed one-shot sudo command in the Farm terminal")
    os.umask(0o077)
    with zipfile.ZipFile(sys.argv[0]) as bundle, tempfile.TemporaryDirectory(dir="/run") as tmp:
        settings = json.loads(bundle.read("session.json"))
        require(time.time() < settings["expires"] and os.uname().release == settings["kernel"],
                "Expired test or wrong kernel")
        out = Path("/run") / Path(settings["stage"]).name
        out.mkdir(mode=0o700)
        out.chmod(0o755)
        try:
            with open("/run/lock/hawkeye-codec-bar0.lock", "a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                for module in (NATIVE, VENDOR, WINDOWS):
                    file = module + ".ko"
                    (Path(tmp) / file).write_bytes(bundle.read(file))
                for sig in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
                    signal.signal(sig, signal.SIG_IGN)
                session(settings, Path(tmp), out)
        except BaseException as exc:
            receipt(out, "failure", dict(status="HOLD", reason=str(exc)))
            raise
        for file in out.glob("*.json"):
            file.unlink()
        out.rmdir()


if __name__ == "__main__":
    main()
