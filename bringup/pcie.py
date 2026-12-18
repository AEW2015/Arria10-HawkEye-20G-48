#!/usr/bin/env python3
"""Read-only HawkEye PCIe check on the Linux host containing the card."""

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
LINKS = {"gen3x8": (8, 8), "gen2x1": (5, 1), "gen3x1": (8, 1)}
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


def header(device):
    with (device / "config").open("rb", buffering=0) as stream:
        config = stream.read(64)
    if len(config) != 64:
        raise OSError(f"{device.name} returned only {len(config)} of 64 PCI configuration bytes")
    return config


def memory_resource(flags):
    # IORESOURCE_MEM, without IORESOURCE_UNSET or IORESOURCE_DISABLED.
    return (flags & 0x1f00) == 0x200 and not flags & 0x30000000


def bridge_windows(port):
    """Pair CPU-side bridge windows with their PCI bus addresses."""
    config = header(port)
    rows = (port / "resource").read_text().splitlines()
    # The final four Linux bridge resources are I/O, memory, prefetchable
    # memory and a CardBus slot (include/linux/pci.h, PCI_BRIDGE_RESOURCES).
    if (config[0x0e] & 0x7f) != 1 or len(rows) < 11:
        raise ValueError(f"Missing Type 1 bridge data for {port.name}")
    windows = []
    for row, offset in ((rows[-3], 0x20), (rows[-2], 0x24)):
        start, end, flags = (int(field, 16) for field in row.split())
        if not memory_resource(flags):
            continue
        # Type 1 memory base and inclusive limit have 1 MiB granularity.
        low, high = struct.unpack_from("<HH", config, offset)
        base = (low & 0xfff0) << 16
        limit = ((high & 0xfff0) << 16) | 0xfffff
        if offset == 0x24 and (low & 15) == (high & 15) == 1:
            upper_base, upper_limit = struct.unpack_from("<II", config, 0x28)
            base |= upper_base << 32
            limit |= upper_limit << 32
        elif (low | high) & 15:
            raise ValueError(f"Invalid bridge memory window type at {port.name}")
        if end < start or limit - base != end - start:
            raise ValueError(f"Bridge window size disagrees with Linux at {port.name}")
        windows.append((start, end, base))
    return windows


def inspect_bar(index, expected, rows, config, windows, problems):
    before = len(problems)
    start, end, flags = (int(field, 16) for field in rows[index].split())
    size = end - start + 1 if start or end else 0
    low, high = struct.unpack_from("<II", config, 0x10 + 4 * index)
    kind = low & 7  # Exclude prefetch bit. Type 0 is 32-bit memory, 4 is 64-bit memory.
    address = low & ~15
    if kind == 4:
        address |= high << 32
    if not start or start % expected or size != expected or not memory_resource(flags):
        problems.append(f"BAR{index} needs an assigned, aligned {expected}-byte memory resource")
    # The BAR register holds a bus address, while Linux reports a CPU address.
    # Require one covering window and the same offset on both sides.
    matches = [base + start - first for first, last, base in windows if first <= start <= end <= last]
    bus = matches[0] if len(matches) == 1 else None
    if bus is None or sum(base <= bus <= base + last - first for first, last, base in windows) != 1:
        problems.append(f"BAR{index} needs exactly one covering upstream memory window")
    elif (kind not in (0, 4) or (low & 15) != (flags & 15)
          or not address or address != bus or address % expected):
        problems.append(f"BAR{index} live register disagrees with the expected memory allocation. "
                        "Check enumeration after SRAM configuration.")
    return {"status": "PASS" if len(problems) == before else "FAIL",
            "start": hex(start), "bytes": size, "flags": hex(flags),
            "bus_address": hex(bus) if bus is not None else None, "live_address": hex(address)}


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
    config = header(device)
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
    target_speed, target_width = LINKS[report["link_target"]]
    for path, prefix in ((device, ""), (port, "upstream_")):
        speed = (path / "current_link_speed").read_text().strip()
        width = int((path / "current_link_width").read_text())
        report[prefix + "speed"] = speed
        report[prefix + "width"] = width
        if not re.fullmatch(rf"{target_speed}(?:\.0+)? GT/s(?: PCIe)?", speed) or width != target_width:
            problems.append(f"{path.name} reports {speed} x{width}. Expected {target_speed} GT/s x{target_width}.")
    report["link"] = "PASS" if len(problems) == before_link else "FAIL"
    rows = (device / "resource").read_text().splitlines()
    windows = bridge_windows(port)
    report["bars"] = {f"BAR{i}": inspect_bar(i, size, rows, config, windows, problems)
                      for i, size in PROFILES[actual][1].items()}


def check(bdf=None, upstream=None, profile=None, link="gen3x8"):
    problems = []
    report = {"utc": datetime.now(timezone.utc).isoformat(), "scope": SCOPE,
              "kernel": os.uname().release, "link_target": link, "problems": problems}
    try:
        report["boot_id"] = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        if link not in LINKS:
            raise ValueError(f"Unsupported link target {link}")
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
    cli.add_argument("--link", choices=LINKS, default="gen3x8",
                     help="require this exact speed and width on both ends (gen3x8 by default)")
    cli.add_argument("--json", action="store_true", help="print a JSON report")
    args = cli.parse_args()
    report = check(args.bdf, args.upstream, args.profile, args.link)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"{report['status']}  {SCOPE}")
        for key, value in report.items():
            if key in ("scope", "status", "problems"):
                continue
            if key == "bars":
                for name, bar in value.items():
                    print(f"  {name:16} {bar['status']}  {bar['bytes']} bytes, CPU {bar['start']}, "
                          f"PCI {bar['bus_address'] or 'unknown'}, live {bar['live_address']}")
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
