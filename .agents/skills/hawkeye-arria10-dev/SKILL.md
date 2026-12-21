---
name: hawkeye-arria10-dev
description: Build or modify Quartus Prime Pro projects for the Gidel HawkEye-20G-480 PCB 5B23 and Arria 10 GX 10AX048E4F29E3SG. Use for HawkEye board definitions, pin constraints, Si5338, 10GBASE-R, DDR4 EMIF or PCIe endpoint changes.
---

# HawkEye Arria 10 development

- Start with the repository README and `board/hawkeye_5b23_board.xml`. Use the 5B23 location map and the fitted electrical assignments for the interface in question. The board XML provides discovery in Platform Designer. The QSF and checked-in build inputs define the examples.
- Use QuartusIQ MCP to verify the installed Quartus version, Arria 10 part and IP parameters. Use the Altera `quartus-mcp`, `altera-ip-cli`, `quartus-sdc` and `altera-git` skills where available. Open the project printed by `scripts/prepare.sh` for GUI work.
- SFP+ uses Si5338 CLK1 at 156.25 MHz on Gck0/W24. Establish that clock before configuration of the link test. CLK0 feeds the alternate Gck1 pair U24/U23. Bank B uses single-ended CLK3B at L3. Bank A uses AA16 → FPGA PLL → E15 → D15. PCIe uses the host reference at R24. Preserve each reference, reset and transceiver termination setting when changing RTL.
- Verify generated controller naming, source assignments and bound SDC clocks. Capture setup, hold and any ignored constraints. For DDR4, also read Report DDR by DQS group. The 2400T image is a functional bench profile with open external margin measurements. Use DDR4-1600 as the conservative starting point.
- Keep hand-authored RTL, location constraints and deterministic generator inputs in Git. Regenerate licensed Altera IP locally. Keep bitstreams, generated files, reports containing local paths, bench credentials and license files outside commits.
