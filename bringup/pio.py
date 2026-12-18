#!/usr/bin/env python3
"""Verify and restore four scratch words in the HawkEye 1172:a148 PIO image."""

import argparse
import ctypes
from datetime import datetime, timezone
import fcntl
import json
import mmap
import os
import signal
import struct
import sys

if __package__:
    from . import pcie
else:
    import pcie

OFFSETS = (0, 0x40, 0x100, 0x3fc)
PATTERNS = (0x4841574b, 0x89abcdef, 0x01234567, 0xa5a55a5a)
MEM = 2


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def words(window):
    return tuple(ctypes.c_uint32.from_buffer(window, offset).value for offset in OFFSETS)


def write_words(window, values):
    for offset, value in zip(OFFSETS, values):
        ctypes.c_uint32.from_buffer(window, offset).value = value


def formatted(values):
    return {f"0x{key:03x}": f"0x{value:08x}" for key, value in zip(OFFSETS, values)}


def sweep(window, row, patterns):
    original = words(window)
    row.update(utc=datetime.now(timezone.utc).isoformat(), patterns=formatted(patterns),
               readback_and_restore="FAIL", restored=False)
    try:
        write_words(window, patterns)
        observed = words(window)
        row["bar2_readback"] = formatted(observed)
        require(observed == patterns, "BAR2 data mismatch")
    finally:
        write_words(window, original)
        row["restored"] = words(window) == original
        require(row["restored"], "BAR2 original words failed to restore")
    row["readback_and_restore"] = "PASS"


def command(device, config, bar, count):
    data = os.pread(config.fileno(), 64, 0)
    require(len(data) == 64 and data[:4] == bytes.fromhex("72 11 48 a1")
            and data[14] & 127 == 0 and struct.unpack_from("<I", data, 24)[0] == bar,
            "Live PIO identity or BAR2 changed")
    require(not (device / "driver").is_symlink() and int((device / "enable").read_text()) == count,
            "Driver or PCI enable count indicates another user")
    value = struct.unpack_from("<H", data, 4)[0]
    require(not value & 5, "PCI I/O or bus mastering is enabled")
    return value


def exercise(device, config, resource, report):
    bar = int(report["pcie"]["bars"]["BAR2"]["live_address"], 16)
    initial = command(device, config, bar, 0)
    report.update(command_before=hex(initial), state_restored=False)
    enabled = False
    try:
        if not initial & MEM:
            (device / "enable").write_text("1\n")
            enabled = True
        require(command(device, config, bar, int(enabled)) == initial | MEM,
                "Could not enable only PCI memory decoding")
        with mmap.mmap(resource.fileno(), 4096, access=mmap.ACCESS_WRITE) as window:
            # Complement every word on the second sweep to expose stuck bits.
            for index, mask in enumerate((0, 0xffffffff), 1):
                row = {"sweep": index}
                report["sweeps"].append(row)
                sweep(window, row, tuple(p ^ mask for p in PATTERNS))
    finally:
        if enabled:
            command(device, config, bar, 1)
            (device / "enable").write_text("0\n")
            # Linux may leave decode enabled after the final disable.
            current = command(device, config, bar, 0)
            if current == initial | MEM:
                require(os.pwrite(config.fileno(), struct.pack("<H", initial), 4) == 2,
                        "Short PCI command restore")
        final = command(device, config, bar, 0)
        report["command_after"] = hex(final)
        require(final == initial, "PCI command flags changed")
        report["state_restored"] = all(row.get("restored", False) for row in report["sweeps"])


def run(bdf, *, write_restore=False, upstream=None, link="gen3"):
    report = {"profile": "pio", "status": "BLOCKED", "sweeps": []}
    try:
        require(write_restore and bdf and pcie.BDF.fullmatch(bdf),
                "Specify the PIO endpoint and explicitly confirm --write-restore")
        host = report["pcie"] = pcie.check(bdf, upstream, "pio", link)
        require(host["status"] == "PASS", "PIO preflight failed. " + " ".join(host["problems"]))
        require(not host["driver"], "PIO requires an unbound function")
        require(sys.byteorder == "little", "PIO requires a little-endian host")
        require(int(host["bars"]["BAR2"]["start"], 16) % mmap.PAGESIZE == 0,
                "BAR2 must start at a host page boundary")
        device = (pcie.PCI / bdf).resolve(strict=True)
        with (device / "config").open("r+b", buffering=0) as config:
            fcntl.flock(config, fcntl.LOCK_EX | fcntl.LOCK_NB)
            command(device, config, int(host["bars"]["BAR2"]["live_address"], 16), 0)
            with (device / "resource2").open("r+b", buffering=0) as resource:
                require(os.fstat(resource.fileno()).st_size == 4096, "Unexpected resource2 size")
                previous = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM, signal.SIGHUP})
                try:
                    report["status"] = "FAIL"
                    exercise(device, config, resource, report)
                finally:
                    signal.pthread_sigmask(signal.SIG_SETMASK, previous)
        report["status"] = "PASS"
    except PermissionError:
        report["reason"] = "Access denied to the PIO configuration, enable or BAR2 resource"
    except BlockingIOError:
        report["reason"] = "PIO endpoint is locked by another process"
    except (OSError, RuntimeError, ValueError) as exc:
        report["reason"] = exc.strerror if isinstance(exc, OSError) else str(exc)
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--bdf", type=str.lower, required=True)
    cli.add_argument("--upstream", type=str.lower)
    cli.add_argument("--link", choices=pcie.TARGETS, default="gen3")
    cli.add_argument("--write-restore", action="store_true", required=True,
                     help="confirm exclusive use of the PIO scratch image and allow temporary writes")
    cli.add_argument("--json", action="store_true")
    args = cli.parse_args()
    report = run(args.bdf, write_restore=args.write_restore, upstream=args.upstream, link=args.link)
    print(json.dumps(report, indent=2) if args.json else report["status"] + "  " +
          report.get("reason", "BAR2 passed both sweeps and restoration checks"))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
