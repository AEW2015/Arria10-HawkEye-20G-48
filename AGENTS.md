# HawkEye reference projects

Use Quartus Prime Pro with Arria 10 device support. The target is the Gidel
HawkEye-20G-480 PCB 5B23 with FPGA `10AX048E4F29E3SG`. See the README for
the generated projects, hardware prerequisites and capture procedures.

Board development and bench validation instructions live in
[hawkeye-arria10-dev](.agents/skills/hawkeye-arria10-dev/SKILL.md) and
[hawkeye-arria10-test](.agents/skills/hawkeye-arria10-test/SKILL.md).
Use QuartusIQ MCP for official references, project inspection and compilation
reports. Use Quartus Programmer MCP or the installed programmer for JTAG
discovery and SRAM configuration.

Keep vendor-generated IP, license files, and build outputs out of commits.
