---
name: hawkeye-arria10-test
description: Validate a Gidel HawkEye-20G-480 5B23 on hardware with Quartus Programmer, Virtual JTAG and a Linux PCIe root complex. Use for Si5338 profiles, SFP+ electrical loopback, DDR4 full-span stress, Gen3 x8 link and DMA verification.
---

# HawkEye Arria 10 testing

- Read the repository README for the exact project, clocks and commands. Discover the JTAG chain before loading a volatile SOF. The known device is Arria 10 GX 480, IDCODE `0x02E240DD`. Set `HAWKEYE_JTAG_CABLE` when multiple cables are visible.
- For Si5338, confirm address `0x71`, the device identity and lock. Use the 5B23 profiles in `clockchip_probe/program_profile.tcl`. Check the destination for the selected profile at W24 (Gck0) or L3 (Bank B). The routing sweep also observed CLK0 at U24 (Gck1). CLK2 is reserved and its destination is unknown.
- Insert electrical loopbacks in J17 and J18. Set the Gck0 profile, load the SFP+ revision and require 50 out of 50 good joint samples with checked frames on both cages. A green LED alone does not verify data.
- For DDR4 stress, verify the expected fitted module geometry, clocks, training and a full-span pass. Tests overwrite both banks. The 2400T run covers four full-span patterns and refresh-enabled holds. Retain per-bank errors and reference frequency. External electrical margin remains a separate measurement.
- For PCIe, correlate the host BDF and ID with the loaded image and check 8 GT/s ×8 plus assigned BARs before installing a test driver. Test H2C, C2H and concurrent traffic with data comparison. Record the negotiated settings and endpoint/root-port AER counters when exposed. The PIO and DMA image use distinct IDs and host software.
