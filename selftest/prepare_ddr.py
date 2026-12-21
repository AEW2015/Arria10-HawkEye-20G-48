#!/usr/bin/env python3
"""Stage a prepared dual-bank DDR4-1600 ed_synth project for the integrated self-test.

The integrating top must drive clock_ready and the two clock chip pins, and
synchronize the bank results before use. No generated IP is regenerated here.
"""
import argparse
import os
from pathlib import Path
import re
import shutil


ROOT = Path(__file__).resolve().parents[1]
RESULTS = (("status", 8), ("rate", 17), ("progress", 17), ("address", 32), ("words", 32))


def replace_once(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"Expected one occurrence of {old!r} in the prepared design")
    return source.replace(old, new)


def top_level(text):
    modules = text.split("endmodule")
    if len(modules) != 4 or modules[-1].strip() or not text.startswith("module hawkeye_dual_memory ("):
        raise ValueError("Expected the dual-bank hawkeye_dual_memory wrapper")
    top = modules[0]
    wires = ["    wire clock_ready;"]
    banks = []
    for index, bank in enumerate("ab", start=1):
        module = f"hawkeye_bank_{bank}_test"
        anchor = f"    {module} bank_{bank} (\n"
        wires.extend(f"    wire [{width-1}:0] {bank}_{name};" for name, width in RESULTS)
        connections = "".join(f"        .{name}({bank}_{name}),\n" for name, _ in RESULTS)
        top = replace_once(top, anchor, anchor + connections)

        body, marker, monitor = modules[index].partition("    wire tck, tdi, capture_dr, shift_dr;")
        if (not marker or "sld_virtual_jtag" not in monitor
                or "measured_edges >= 17'd77343 && measured_edges <= 17'd78906" not in body):
            raise ValueError(f"Expected the DDR4-1600 monitor for bank {bank}")
        ports = "".join(f"    output wire [{width-1}:0] {name},\n" for name, width in RESULTS)
        header = f"module {module} (\n"
        body = replace_once(body, header, header + ports)
        if bank == "b":
            top = replace_once(top, "        .clock_scl(b_clock_scl),\n        .clock_sda(b_clock_sda),",
                               "        .clock_ready(clock_ready),")
            body = replace_once(body, "    inout wire clock_scl,\n    inout wire clock_sda,",
                                "    input wire clock_ready,")
            # Reuse the original two-stage ready synchronizer. Release reset
            # only after a full in-range reference window following clock setup.
            body = replace_once(body, "wire reference_pll_locked = 1'b1;",
                                "wire reference_pll_locked = clock_ready;")
            body, count = re.subn(r"(?ms)^    clockchip_probe #\(.*?^    \);\n\n", "", body)
            if count != 1:
                raise ValueError("Missing bank B clock probe")
        banks.append(body + """    // Raw bank signals. The top synchronizes these before sampling.
    assign status = {ready_sync[1], ref_rate_ok, memory_reset_n, test_timeout,
                     test_fail, test_pass, cal_fail, cal_success};
    assign rate = measured_edges;
    assign progress = verified_regions_gray;
    assign address = failure_address;
    assign words = failure_words;
""")

    top = replace_once(top, "\n);\n", "\n);\n" + "\n".join(wires) + "\n\n")
    return "endmodule".join([top, *banks, "\n"])


def prepare(project, output):
    project = project.resolve(strict=True)
    output = output.resolve()
    rtl = ROOT / "ddr4_probe" / "native_memory_test.sv"
    relative = Path(os.path.relpath(rtl.resolve(strict=True), output)).as_posix()
    top = top_level((project / "hawkeye_dual_memory.sv").read_text())
    qsf = (project / "ed_synth.qsf").read_text()
    if "TOP_LEVEL_ENTITY hawkeye_dual_memory" not in qsf or "DEVICE 10AX048E4F29E3SG" not in qsf:
        raise ValueError("Expected the HawkEye dual-memory 5B23 project")
    qsf = re.sub(r"(?m)^set_global_assignment -name EDA_EXDES_CUSTOM_SIM_SCRIPT_.*\n", "", qsf)
    qsf = re.sub(r'(?m)^set_global_assignment -name SYSTEMVERILOG_FILE [^\n]*clockchip_probe/.*\n', "", qsf)
    qsf, count = re.subn(r"(?m)^set_global_assignment -name SYSTEMVERILOG_FILE .*native_memory_test\.sv\"?$",
                         lambda _: f'set_global_assignment -name SYSTEMVERILOG_FILE "{relative}"', qsf)
    if count != 1:
        raise ValueError("Missing native_memory_test RTL assignment")

    # Copy the QIP manifests and the files they actually reference, including
    # EMIF timing Tcl, reset constraints, .ip and .qsys sources. Leave build
    # databases, simulation templates and compilation products in the source.
    files = {project / name for name in ("ed_synth.qpf", "hawkeye_assignments.tcl",
                                         "hawkeye_clocks.sdc", "jtag_example.sdc")}
    qips = re.findall(r'(?m)^set_global_assignment -name QIP_FILE "?([^"\s]+)"?$', qsf)
    if len(set(qips)) != 9:
        raise ValueError("Expected both generated EMIF systems and the reference IOPLL")
    for name in qips:
        qip = (project / name).resolve(strict=True)
        qip.relative_to(project)
        files.add(qip)
        for item in re.findall(r'\[file join \$::quartus\(qip_path\) "([^"]+)"\]', qip.read_text()):
            path = (qip.parent / item).resolve(strict=True)
            path.relative_to(project)
            files.add(path)
    for system in ("ed_synth", "ed_bank_a"):
        wrapper = project / system / "synth" / f"{system}.v"
        if wrapper not in files or ".FULL_SPAN(1'b1)" not in wrapper.read_text():
            raise ValueError(f"{system} must contain the full-span memory test")
    output.mkdir(parents=True, exist_ok=False)
    for src in sorted(files):
        dest = output / src.relative_to(project)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
    (output / "hawkeye_dual_memory.sv").write_text(top)
    (output / "ed_synth.qsf").write_text(qsf)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="Prepared dual DDR4-1600 ed_synth project")
    parser.add_argument("output", type=Path, help="New destination directory")
    args = parser.parse_args()
    prepare(args.project, args.output)
