"""Prepare a native scatter PCIe block to merge into the dual DDR4 project."""

import argparse
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
HIP = Path("native_hip/synth/native_hip.v")
QIP = Path("native_hip/native_hip.qip")
TOP = "hawkeye_pcie_native"
RTL = (TOP + ".sv", "native_dma.sv", "native_sg_writer.sv")


def validate_hip(project):
    ip = ElementTree.parse(project / "native_hip.ip")
    parameters = {p.get("parameterId"): p.findtext("{*}value")
                  for p in ip.findall(".//{*}parameter")}
    for name, value in {
        "interface_type": "Avalon-ST", "port_type": "Native endpoint",
        "vendor_id": "4466", "device_id": "41289", "maximum_payload_size": "256",
        "bar0_type": "32-bit non-prefetchable memory", "bar0_address_width": "12",
        "bar2_type": "Disabled", "pll_refclk_freq": "100 MHz",
    }.items():
        if parameters.get(name + "_hwtcl") != value:
            raise ValueError(f"Expected scatter HIP {name} = {value}")

    # Quartus scopes the timing file to the generated HIP entity. Preserve
    # that binding so get_current_instance follows the nested instance.
    qip = (project / QIP).read_text()
    match = re.search(r'-entity "([^"]+)".*SDC_ENTITY_FILE .*"([^"]+/altera_pci_express\.sdc)"\] -no_sdc_promotion', qip)
    if not match or match[1] not in (project / HIP).read_text():
        raise ValueError("Missing the native HIP entity timing assignment")
    if "[get_current_instance]" not in (project / QIP.parent / match[2]).read_text():
        raise ValueError("Expected instance-relative HIP timing constraints")


def prepare(project, out):
    validate_hip(project)
    # Recreate only the hand-written portion with the current port binding,
    # board pins and SG settings. Do not import unrelated project assignments.
    with TemporaryDirectory() as tmp:
        check = Path(tmp)
        (check / HIP.parent).mkdir(parents=True)
        shutil.copyfile(project / HIP, check / HIP)
        subprocess.run([sys.executable, "-B", ROOT / "pcie_native/prepare_project.py", check,
                        ROOT / "board/hawkeye_5b23_locations.qsf", "--sg"], check=True)
        for name in RTL:
            if (check / name).read_bytes() != (project / name).read_bytes():
                raise ValueError(f"Stale {name}. Prepare pcie-native-sg again.")
        lines = (check / (TOP + ".qsf")).read_text().splitlines()
        if not set(lines).issubset((project / (TOP + ".qsf")).read_text().splitlines()):
            raise ValueError("Expected the current pcie-native-sg project and pin assignments")

    body, marker, monitor = (project / RTL[0]).read_text().partition("    wire tck, tdi,")
    port = "    output wire [7:0] pcie_tx"
    status = re.search(r"status_meta <= (\{[^\n]+\});", monitor)
    if not marker or not status or body.count(port) != 1 or "sld_virtual_jtag" not in monitor:
        raise ValueError("Unexpected standalone PCIe monitor")
    body = body.replace(port, port + ",\n    output wire [14:0] link_status")
    body += f"    assign link_status = {status[1]};\nendmodule\n"

    assignments = ['set_global_assignment -name VERILOG_MACRO "HAWKEYE_DMA_SG=1"']
    assignments.extend(f"set_global_assignment -name SYSTEMVERILOG_FILE pcie/{name}" for name in RTL)
    assignments.append(f"set_global_assignment -name QIP_FILE pcie/{QIP}")
    assignments.extend(line for line in lines if " -to pcie_" in line)
    assignments.append("set_global_assignment -name SDC_FILE pcie.sdc")

    dest = out / "pcie"
    dest.mkdir(parents=True, exist_ok=False)
    shutil.copytree(project / "native_hip", dest / "native_hip")
    for name in ("native_hip.ip", *RTL[1:]):
        shutil.copyfile(project / name, dest / name)
    (dest / RTL[0]).write_text(body)
    (out / "pcie.qsf").write_text("\n".join(assignments) + "\n")
    (out / "pcie.sdc").write_text(
        "# The HIP QIP derives PCIe clocks. The DDR project supplies JTAG timing.\n"
        "# Only the first TCK stage samples asynchronous HIP status and PERST.\n"
        "set_false_path -to [get_registers {*|pcie_meta*}]\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prepared_native_sg_project", type=Path)
    parser.add_argument("out_directory", type=Path)
    args = parser.parse_args()
    prepare(args.prepared_native_sg_project, args.out_directory)
