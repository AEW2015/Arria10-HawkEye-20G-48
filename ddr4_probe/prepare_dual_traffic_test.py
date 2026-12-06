"""Prepare a Quartus project with both HawkEye DDR4 traffic generators."""

import argparse
import os
from pathlib import Path
import re
import shutil

parser = argparse.ArgumentParser(description="Combine the prepared Bank A and B traffic-test projects.")
parser.add_argument("bank_a", type=Path, help="Prepared Bank A qii directory")
parser.add_argument("bank_b", type=Path, help="Prepared Bank B qii directory")
parser.add_argument("output", type=Path, help="New project directory")
args = parser.parse_args()
a, b, out = args.bank_a, args.bank_b, args.output
out.mkdir(parents=True, exist_ok=False)
for path in (
    'ed_synth', 'ip', 'ed_synth.qsys', 'ed_synth.qpf', 'jtag_example.sdc',
):
    source = b / path
    if source.is_dir():
        shutil.copytree(source, out / path)
    else:
        shutil.copy2(source, out / path)
shutil.copytree(a / 'memory_ref_iopll', out / 'memory_ref_iopll')
shutil.copy2(a / 'memory_ref_iopll.ip', out / 'memory_ref_iopll.ip')

for path in sorted(
    [a / 'ed_synth.qsys', *(a / 'ed_synth').rglob('*'), *(a / 'ip').rglob('*')],
    key=lambda path: len(path.parts),
):
    target = out / str(path.relative_to(a)).replace('ed_synth', 'ed_bank_a')
    if path.is_dir():
        target.mkdir(parents=True, exist_ok=True)
    elif path.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        data = path.read_bytes()
        if b'\0' not in data:
            data = data.replace(b'ed_synth', b'ed_bank_a')
        target.write_bytes(data)

qsf = (b / 'ed_synth.qsf').read_text()
# Keep the generated project usable from both a container and the host GUI.
shared_root = Path(__file__).resolve().parent.parent
relative_root = Path(os.path.relpath(shared_root, out)).as_posix()
qsf = re.sub(
    r'(?m)^(set_global_assignment -name SYSTEMVERILOG_FILE )"[^"\n]*/'
    r'(clockchip_probe/(?:clockchip_probe|i2c_read_byte)\.sv|ddr4_probe/native_memory_test\.sv)"$',
    lambda match: f'{match[1]}"{relative_root}/{match[2]}"',
    qsf,
)
qsf = qsf.replace('TOP_LEVEL_ENTITY hawkeye_memory_test', 'TOP_LEVEL_ENTITY hawkeye_dual_memory')
qsf = qsf.replace('SYSTEMVERILOG_FILE hawkeye_memory_test.sv', 'SYSTEMVERILOG_FILE hawkeye_dual_memory.sv')
board_sdc = 'set_global_assignment -name SDC_FILE hawkeye_clocks.sdc\n'
qsf = qsf.replace(board_sdc, '')
for line in (a / 'ed_synth.qsf').read_text().splitlines():
    if '-name QIP_FILE' in line:
        qsf += line.replace('ed_synth', 'ed_bank_a') + '\n'
qsf += board_sdc

top_ports = ['input wire clk_125m']
instances = []
submodules = []
pin_lines = []
for bank, src in [('a', a), ('b', b)]:
    text = (src / 'hawkeye_memory_test.sv').read_text()
    header = text.split(');', 1)[0]
    bindings = []
    nets = {}
    for mode, width, port in re.findall(r'\b(input|inout|output)\s+wire\s*(\[\d+:0\])?\s+(\w+)', header):
        if port == 'clk_125m':
            nets[port] = port
        else:
            nets[port] = f'{bank}_{port}'
            top_ports.append(f'{mode} wire {width + " " if width else ""}{nets[port]}')
        bindings.append(f'        .{port}({nets[port]})')
    module = f'hawkeye_bank_{bank}_test'
    text = text.replace('module hawkeye_memory_test', f'module {module}')
    if bank == 'a':
        text = text.replace('    ed_synth test (', '    ed_bank_a test (')
    else:
        text = text.replace('.sld_instance_index(7)', '.sld_instance_index(8)')
    submodules.append(text)
    instances.append(f'    {module} bank_{bank} (\n' + ',\n'.join(bindings) + '\n    );')
    for line in (src / 'hawkeye_assignments.tcl').read_text().splitlines():
        assignment, target = line.rsplit(' -to ', 1)
        net, _, suffix = target.partition('[')
        if bank == 'b' and net == 'clk_125m':
            continue
        pin_lines.append(f'{assignment} -to {nets[net]}{("[" + suffix) if suffix else ""}')

top = 'module hawkeye_dual_memory (\n    ' + ',\n    '.join(top_ports) + '\n);\n'
(out / 'hawkeye_dual_memory.sv').write_text(top + '\n'.join(instances) + '\nendmodule\n\n' + '\n'.join(submodules))
(out / 'ed_synth.qsf').write_text(qsf)
(out / 'hawkeye_assignments.tcl').write_text('\n'.join(pin_lines) + '\n')
(out / 'hawkeye_clocks.sdc').write_text('''create_clock -name hawkeye_board_125m -period 8.000 [get_ports clk_125m]
derive_pll_clocks
set_clock_groups -asynchronous \\
    -group [get_clocks -include_generated_clocks hawkeye_board_125m] \\
    -group [get_clocks -include_generated_clocks {bank_a|*|bank_b_emif_ref_clock}] \\
    -group [get_clocks -include_generated_clocks {bank_b|*|bank_b_emif_ref_clock}] \\
    -group [get_clocks -include_generated_clocks altera_reserved_tck]
set_false_path -to [get_ports a_clock_feedback]
set_false_path -from [get_ports {b_clock_scl b_clock_sda}]
set_false_path -to [get_ports {b_clock_scl b_clock_sda}]
''')
