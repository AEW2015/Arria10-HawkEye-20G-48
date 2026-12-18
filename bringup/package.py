#!/usr/bin/env python3
"""Package the scripts, verified SRAM images and bench captures as a ZIP, DEB or RPM."""

import argparse
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

if __package__:
    from . import ddr_test, hawkeye, interfaces, paired
else:
    import ddr_test
    import hawkeye
    import interfaces
    import paired

NAME = "hawkeye-bringup"
VERSION = hawkeye.VERSION
URL = "https://github.com/AEW2015/Arria10-HawkEye-20G-48"
SHARE = f"usr/share/{NAME}"
COMMANDS = {"hawkeye-check": "hawkeye.py", "hawkeye-pcie": "pcie.py",
            "hawkeye-host-test": "host_test.py"}
KIT = (
    "README.md", "VALIDATION.md",
    "clock_profile.tcl", "quartus_probe.py", "probe_native.tcl", "test_quartus_probe.py",
    "programmers.py", "test_programmers.py", "prepare_images.py", "test_prepare_images.py",
    "paired.py", "test_paired.py",
    "pi_benchmark.py", "test_pi_benchmark.py",
    "pi_dma/pi_host.h", "pi_dma/native/hawkeye_pi_scatter.c", "pi_dma/native/Makefile",
    "pi_dma/vendor/hawkeye_pi_vendor.c", "pi_dma/vendor/Makefile",
    "farm_dma/COPYING",
    "farm_dma/windows/hawkeye_windows.c", "farm_dma/windows/Makefile",
    "farm_dma/native/hawkeye_scatter.c", "farm_dma/native/Makefile",
    "farm_dma/vendor/hawkeye_vendor.c", "farm_dma/vendor/Makefile",
    "hawkeye.py", "ddr_test.py", "interfaces.py",
    "pcie.py", "pio.py", "host_test.py", "ddr_log.py", "scatter_log.py", "sfp_log.py",
    "test_hawkeye.py", "test_ddr_test.py", "test_interfaces.py",
    "test_pcie.py", "test_pio.py", "test_host_test.py", "test_ddr_log.py",
    "test_scatter_log.py", "test_sfp_log.py", "test_vendor_bandwidth.py",
    "captures/measurements.json",
    "captures/clock-ddr1600.json",
    "captures/ddr1600.txt", "captures/ddr2400t.txt", "captures/sfp.txt", "captures/pio.json",
)
# Retain the sibling directories used by Tcl's relative source commands.
PROJECTS = (
    "scripts/jtag_cable.tcl", "clockchip_probe/read_probe.tcl", "clockchip_probe/si5338_io.tcl",
    "clockchip_probe/read_clockchip.tcl", "clockchip_probe/program_profile.tcl",
    "ddr4_probe/read_memory_stress.tcl", "ddr4_probe/read_traffic_test.tcl",
    "ddr4_probe/setup_bank_b_clock.tcl", "sfp_fabric_probe/read_status.tcl",
    "sfp_fabric_probe/setup_gck0_clock.tcl", "pcie_probe/read_link.tcl",
)


def payload(images):
    root = Path(__file__).resolve().parent
    files = {path: (root / path).read_bytes() for path in KIT}
    for name in ("dma_smoke.c", "vendor_bandwidth.h"):
        files[name] = (root.parent / "pcie_probe" / name).read_bytes()
    for path in PROJECTS:
        files[f"projects/{path}"] = (root.parent / path).read_bytes()
    for profile in hawkeye.SOF_SHA256:
        for fmt in ("svf", "sof"):
            files[f"images/{profile}.{fmt}"] = hawkeye.image(profile, images, fmt)
    for module in (ddr_test, interfaces):
        for profile in module.SOF_SHA256:
            files[f"images/{profile}.sof"] = module.image(profile, images)
            files[f"images/{profile}.svf"] = paired.image(f"{profile}.svf", images)
    files["SHA256SUMS"] = "".join(f"{sha256(data).hexdigest()}  {path}\n"
                                    for path, data in files.items()).encode()
    return files


def portable(files, output):
    name = f"{NAME}-v{VERSION}"
    archive = output / (name + "-cli.zip")
    with ZipFile(archive, "w") as kit:
        for path, data in files.items():
            info = ZipInfo(f"{name}/{path}")
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            kit.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    return archive


def stage(files, tree):
    for name, data in files.items():
        dest = tree / SHARE / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        dest.chmod(0o644)
    (tree / "usr/bin").mkdir()
    for command, script in COMMANDS.items():
        dest = tree / "usr/bin" / command
        dest.write_text(f'#!/bin/sh\nexec /usr/bin/python3 -EsB /{SHARE}/{script} "$@"\n')
        dest.chmod(0o755)
    for directory in tree.rglob("*"):
        if directory.is_dir():
            directory.chmod(0o755)


def deb(tree, output):
    (tree / "DEBIAN").mkdir(mode=0o755)
    size = sum((f.stat().st_size + 1023) // 1024 for f in tree.rglob("*") if f.is_file())
    (tree / "DEBIAN/control").write_text(f"""Package: {NAME}
Version: {VERSION}-2
Architecture: all
Section: electronics
Priority: optional
Maintainer: AEW2015 <AEW2015@users.noreply.github.com>
Homepage: {URL}
Installed-Size: {size}
Depends: python3 (>= 3.9)
Recommends: openfpgaloader (>= 0.13.1)
Description: Gidel HawkEye-20G-480 5B23 board diagnostics
 Use hawkeye-check for JTAG and hawkeye-pcie for PCIe enumeration.
 hawkeye-host-test PROFILE --transfer runs the selected PIO or DMA test.
 Includes archived results, eight paired SOF and
 SVF designs and optional DMA driver sources. Full coverage requires
 Quartus and a configured PCIe host.
""")
    package = output / f"{NAME}_{VERSION}-2_all.deb"
    subprocess.run(["dpkg-deb", "--root-owner-group", "-Zxz", "-z4", "--build", tree, package], check=True)
    return package


def rpm(tree, output):
    # Build inside the target distribution. Leave the checked payload as-is.
    spec = tree.parent / f"{NAME}.spec"
    commands = "\n".join("/usr/bin/" + name for name in COMMANDS)
    spec.write_text(f"""Name: {NAME}
Version: {VERSION}
Release: 2%{{?dist}}
Summary: Gidel HawkEye-20G-480 5B23 board diagnostics
License: NOASSERTION
URL: {URL}
BuildArch: noarch
Requires: python3 >= 3.9
%global __brp_python_bytecompile %{{nil}}

%description
Use hawkeye-check for JTAG and hawkeye-pcie for PCIe enumeration.
hawkeye-host-test PROFILE --transfer runs the selected PIO or DMA test.
Includes archived results, eight paired SOF and
SVF designs and optional DMA driver sources. Full coverage requires
Quartus and a configured PCIe host.

%install
mkdir -p "%{{buildroot}}"
cp -a "%{{_topdir}}/tree/usr" "%{{buildroot}}/"

%files
{commands}
/{SHARE}
""")
    subprocess.run(["rpmbuild", "--define", f"_topdir {tree.parent}", "-bb", spec], check=True)
    [built] = (tree.parent / "RPMS/noarch").glob("*.rpm")
    return Path(shutil.copyfile(built, output / built.name))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("images", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--format", choices=("zip", "rpm", "deb"), default="zip")
    args = cli.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    files = payload(args.images)
    if args.format == "zip":
        package = portable(files, args.output)
    else:
        with TemporaryDirectory() as tmp:
            tree = Path(tmp) / "tree"
            stage(files, tree)
            package = (deb if args.format == "deb" else rpm)(tree, args.output)
    checksum = f"{sha256(package.read_bytes()).hexdigest()}  {package.name}\n"
    (args.output / "SHA256SUMS").write_text(checksum, encoding="ascii")
    print(checksum, end="")


if __name__ == "__main__":
    main()
