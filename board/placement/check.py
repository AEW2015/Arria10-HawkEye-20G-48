"""Run with Python 3 and tclsh to compare the examples with the reference maps."""

import csv
from pathlib import Path
import re
import subprocess
import sys

here = Path(__file__).resolve().parent
root = here.parents[1]
sys.path.insert(0, str(root / "pcie_probe"))
from board_assignments import pcie_locations

# Evaluate the actual Tcl so accidental substitutions in bus names fail.
script = """
proc set_location_assignment {pin option net} {puts "pin $pin $option $net"}
proc set_instance_assignment {option name value target net} {
    puts "io $option $name $value $target $net"
}
foreach file {common ddr_a ddr_b pcie_x8} {
    if {[catch {source $file.tcl} message]} {
        puts stderr "$file.tcl: $message"
        exit 1
    }
}
"""
result = subprocess.run(["tclsh"], cwd=here, input=script, text=True,
                        capture_output=True, check=True)
if result.stderr:
    sys.exit(result.stderr)
rows = result.stdout.splitlines()
pins = [line.split() for line in rows if line.startswith("pin ")]
with (root / "ddr4_probe/2400t-reference-pins.csv").open() as stream:
    expected = {r["hdl_net"]: r["package_pin"] for r in csv.DictReader(stream)}
board = (here.parent / "hawkeye_5b23_locations.qsf").read_text()
locations = {net: pin for pin, net in re.findall(
    r"set_location_assignment\s+PIN_(\w+)\s+-to\s+(\S+)", board)}
for line in pcie_locations(locations):
    if line.startswith("set_location_assignment"):
        _, pin, _, net = line.split()
        expected[net] = pin[4:]
    elif line.replace("set_instance_assignment", "io").replace('"', '') not in rows:
        sys.exit(f"Missing electrical assignment: {line}")
actual = {net: pin[4:] for _, pin, option, net in pins if option == "-to" and pin.startswith("PIN_")}
if len(pins) != len(actual) or len(set(actual.values())) != len(actual):
    sys.exit("Duplicate pin or target")
if actual != expected:
    sys.exit(f"Pin differences: {actual.items() ^ expected.items()}")
print(f"Verified {len(actual)} distinct package pins and PCIe electrical assignments")
