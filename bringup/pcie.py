#!/usr/bin/env python3
"""Read-only HawkEye PCIe check on a Linux host with direct PCI addressing (e.g. x86)."""

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import re
import struct
import sys

PCI = Path("/sys/bus/pci/devices")
BDF = re.compile(r"[0-9a-f]{4}:[0-9a-f]{2}:[01][0-9a-f]\.[0-7]")
# PCI ID and required memory BAR sizes from evidence/VALIDATION.md.
PROFILES = {
    "native": ("1172:a149", {0: 4096}),
    "pio": ("1172:a148", {2: 4096}),
    "dma": ("1172:e001", {0: 512, 4: 32768}),
}
SCOPE = ("PCIe enumeration, link and BAR assignment only. PCI IDs can be shared "
         "by different images. No BAR access, DMA or image authentication.")


def cached_id(device):
    return ":".join(f"{int((device / key).read_text(), 16):04x}" for key in ("vendor", "device"))


def aer_totals(device):
    """AER counters are cumulative and may be absent or unreadable."""
    result = {}
    for path in device.glob("aer_*"):
        if not path.name.startswith(("aer_dev_", "aer_rootport_total_")):
            continue
        try:
            for line in path.read_text().splitlines():
                if line.isdecimal() or line.startswith("TOTAL_"):
                    result[path.name] = int(line.split()[-1])
        except (OSError, ValueError):
            continue
    return result or None


def inspect_bar(index, expected, rows, config, problems):
    before = len(problems)
    start, end, flags = (int(field, 16) for field in rows[index].split())
    size = end - start + 1 if start or end else 0
    low, high = struct.unpack_from("<II", config, 0x10 + 4 * index)
    kind = low & 7  # Exclude prefetch bit. Type 0 is 32-bit memory, 4 is 64-bit memory.
    address = low & ~15
    if kind == 4:
        address |= high << 32
    if (not start or start % expected or size != expected or
            (flags & 0x1f00) != 0x200 or flags & 0x30000000):
        problems.append(f"BAR{index} needs an assigned, aligned {expected}-byte memory resource")
    if kind not in (0, 4) or not address or address != start:
        problems.append(f"BAR{index} live register disagrees with the expected memory allocation. "
                        "Check enumeration after SRAM configuration and host address translation.")
    return {"status": "PASS" if len(problems) == before else "FAIL",
            "start": hex(start), "bytes": size, "flags": hex(flags), "live_address": hex(address)}


def inspect_endpoint(device, upstream, profile, report):
    problems = report["problems"]
    pci_id = cached_id(device)
    port = device.resolve(strict=True).parent
    report.update(bdf=device.name, pci_id=pci_id, upstream=port.name)
    if not BDF.fullmatch(port.name):
        problems.append(f"No upstream PCIe bridge found for {device.name}")
        return
    if upstream and port.name != upstream:
        problems.append(f"Expected upstream port {upstream}, found {port.name}")

    # After reconfiguration, Linux can retain the old device ID and resources.
    with (device / "config").open("rb", buffering=0) as stream:
        config = stream.read(64)
    if len(config) != 64:
        raise OSError(f"Only {len(config)} of 64 PCI configuration bytes available")
    vendor, product, command = struct.unpack_from("<HHH", config)
    live_id = f"{vendor:04x}:{product:04x}"
    driver = device / "driver"
    report.update(live_id=live_id, command=hex(command),
                  driver=driver.readlink().name if driver.is_symlink() else None,
                  aer={"endpoint": aer_totals(device), "upstream": aer_totals(port)})
    if live_id != pci_id:
        problems.append(f"Live PCI ID {live_id} differs from Linux {pci_id}. Check for stale enumeration.")
        return
    actual = next((name for name, (identity, _) in PROFILES.items() if pci_id == identity), None)
    if not actual or (profile and profile != actual):
        expected = PROFILES[profile][0] if profile in PROFILES else "a known HawkEye PCI ID"
        problems.append(f"Expected {expected}, found {pci_id}")
        return
    report["profile"] = actual
    before_link = len(problems)
    for path, prefix in ((device, ""), (port, "upstream_")):
        speed = (path / "current_link_speed").read_text().strip()
        width = int((path / "current_link_width").read_text())
        report[prefix + "speed"] = speed
        report[prefix + "width"] = width
        if not re.fullmatch(r"8(?:\.0+)? GT/s(?: PCIe)?", speed) or width != 8:
            problems.append(f"{path.name} reports {speed} x{width}. Check for a Gen3 x8 slot and full lane wiring.")
    report["link"] = "PASS" if len(problems) == before_link else "FAIL"
    rows = (device / "resource").read_text().splitlines()
    report["bars"] = {f"BAR{i}": inspect_bar(i, size, rows, config, problems)
                      for i, size in PROFILES[actual][1].items()}


def check(bdf=None, upstream=None, profile=None):
    problems = []
    report = {"utc": datetime.now(timezone.utc).isoformat(), "scope": SCOPE,
              "kernel": os.uname().release, "problems": problems}
    try:
        report["boot_id"] = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        if any(name is not None and not BDF.fullmatch(name) for name in (bdf, upstream)):
            raise ValueError("Use full PCI addresses such as 0000:02:00.0")
        if bdf:
            devices = [PCI / bdf] if (PCI / bdf).exists() else []
        else:
            ids = {ident for key, (ident, _) in PROFILES.items() if not profile or profile == key}
            devices = [d for d in PCI.iterdir() if BDF.fullmatch(d.name) and cached_id(d) in ids
                       and (not upstream or d.resolve(strict=True).parent.name == upstream)]
        if not devices:
            problems.append("No matching PCI function. Check the selected slot, configured PCIe image and enumeration.")
        elif len(devices) > 1:
            problems.append("Multiple matches. Select --bdf from " + ", ".join(sorted(d.name for d in devices)))
        else:
            inspect_endpoint(devices[0], upstream, profile, report)
        report["status"] = "FAIL" if problems else "PASS"
    except (OSError, ValueError, IndexError) as error:
        problems.append(f"Cannot inspect Linux PCI data. {error}")
        report["status"] = "ERROR"
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--bdf", type=str.lower, help="endpoint address, e.g. 0000:02:00.0 (auto-detect by default)")
    cli.add_argument("--upstream", type=str.lower, help="require this immediate upstream bridge address")
    cli.add_argument("--profile", choices=PROFILES, help="require a specific PCIe profile")
    cli.add_argument("--json", action="store_true", help="print a JSON report")
    args = cli.parse_args()
    report = check(args.bdf, args.upstream, args.profile)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"{report['status']}  {SCOPE}")
        for key, value in report.items():
            if key in ("scope", "status", "problems"):
                continue
            if key == "bars":
                for name, bar in value.items():
                    print(f"  {name:16} {bar['status']}  {bar['bytes']} bytes at {bar['start']}, live {bar['live_address']}")
            elif key == "aer":
                for end, counts in value.items():
                    print(f"  AER {end:12} {counts or 'unavailable'}")
            else:
                print(f"  {key:16} {value if value is not None else 'unbound'}")
        for problem in report["problems"]:
            print(f"  - {problem}")
    return {"PASS": 0, "FAIL": 1, "ERROR": 2}[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
