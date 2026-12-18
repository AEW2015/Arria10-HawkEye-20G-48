# HawkEye bring-up kit v1.3.0

The [published notebook](HawkEye.ipynb) opens with the reference outputs
saved in Part A. Its 17 sections include two plots, a memory address decoder
and a calculator for physical sweep data. Part B keeps personal results
separate. Part C contains the optional SFP+ loopback results and log reader.
The December 18 notebook run used archived measurements and
simulator counts, with no new programming or hardware tests.

## Memory and PCIe reference data

The December 6, 2026 DDR4 runs used the board and memory geometry in the
[reference record](../evidence/VALIDATION.md). These are the final A and B
samples from the stress logs and the minimum **modeled** margins from the
corresponding Quartus Report DDR summary files. Each final status was
`0xE5`. The 1600 and 2400T runs each ended with `HAWKEYE_FULL_SPAN_PASS`.

| Rate and bank | Reference (Hz) | Verified (MiB) | Read / write (ps per edge) | Command / DQS gating / write leveling (ps) |
| --- | ---: | ---: | ---: | ---: |
| 1600 A | 200,000,000 | 4,096 | +76 / +94 | +339 / +910 / +222 |
| 1600 B | 200,002,560 | 16,384 | +54 / +74 | +329 / +900 / +211 |
| 2400T A | 299,998,720 | 4,096 | −23 / +11 | +131 / +493 / +72 |
| 2400T B | 300,003,840 | 16,384 | −46 / −9 | +121 / +483 / +61 |

The counter totals cover four passes per bank. Polling began partway
through stress. The logs cannot establish a memory transfer rate. The
EMIF Toolkit did not return physical read or write eye widths.

The PIO test used a separate BAR2 scratch design. Both host sweeps read
back the expected words at offsets `0x000`, `0x040`, `0x100` and `0x3FC`
and restored the original contents. This test had no transfer timer.

The PCIe plot uses the following 250 MHz [RTL testbench](../pcie_native/native_sg_tb.sv)
cycle counts from `FULL_SCATTER_WORKLOAD_PASS`. Each seed transferred a
simulated 100,663,296 bytes. Divide by four nanoseconds per clock and by
the cycle count for decimal GB/s.

| Payload and receiver | Trial 1 | Trial 2 | Trial 3 |
| --- | ---: | ---: | ---: |
| 128 B, ready | 3,936,259 | 3,936,259 | 3,936,259 |
| 256 B, ready | 3,543,043 | 3,543,043 | 3,543,043 |
| 256 B, periodic backpressure | 4,221,067 | 4,221,066 | 4,221,066 |

The hardware scatter tester stopped at IOMMU group lookup on December 6.
There is no board DMA bandwidth figure. The notebook accepts the output
of a separately run [scatter benchmark](../pcie_native/README.md#scatter-dma-benchmark).
Its reader checks all three trials and the integrity and completion markers
before reporting a pass. The DDR4 and SFP+ readers also check the original
per-sample evidence. Log validation alone cannot verify a file's origin.

## OS and package verification

The [v1.3.0 release](https://github.com/AEW2015/Arria10-HawkEye-20G-48/releases/tag/bringup-v1.3.0)
uses the same two FPGA images as v1.0.0. These software checks ran on
December 18, 2026 without interrupting another user's hardware session.

| Target | Test and result |
| --- | --- |
| Farm, AlmaLinux 9.8 x86-64 | Verified the ZIP and its contents and ran all 50 tests with the host's Python 3.9.25. No installation or hardware access. |
| Clean AlmaLinux 9.8 container | Built and installed the RPM with DNF. Both command wrappers, RPM verification, internal checksums and all 50 tests passed. Also built openFPGALoader v0.13.1 for optional USB use. |
| Raspberry Pi OS Lite 13 Trixie, arm64 | Ran all 50 tests from the extracted DEB with the image's Python 3.13.5 under QEMU user emulation. Tested Debian openFPGALoader 0.13.1-1 against a simulated TAP. |
| Raspberry Pi OS Lite 13 Trixie, armhf | Repeated the same tests with the 32-bit Python 3.13.5 runtime and Raspbian openFPGALoader 0.13.1-1. All passed. |

Both [Pi OS](https://www.raspberrypi.com/software/operating-systems/) runtimes
came from the December 18, 2026 Lite images. The ARM loaders used a local
XVC server to detect the expected TAP, accept all three BYPASS patterns
and reject a one-bit comparison error. The tests did not boot a Pi, install
with APT on a Pi, or exercise physical Pi USB, JTAG or PCIe. A local
Jupyter kernel executed all 21 code cells offline. The test suite checks
saved results, load cancellation, the host-only path with a simulated
tool response, log imports and JSON export.

### Gen3 width checks in v1.3.0

The default accepts **Gen3 ×1, ×2, ×4 or ×8**. The [native wrapper](../pcie_native/hawkeye_pcie_native.sv.in)
passes through the [hard IP status fields](https://www.intel.com/programmable/technical-pdfs/683647.pdf#page=71).
The [link table](README.md#link-width-and-bandwidth) lists every accepted
Gen3 status word and the corresponding 80% benchmark target. The separate
Gen2 ×1 link check remains available with `--link gen2x1`.

The JTAG station checks the width once before testing stability. For a
narrow link it recognizes the exact x1, x2 or x4 response to an x8 SVF
comparison in openFPGALoader 0.13.1. A recognized response selects the
width for 30 new full-word comparisons. A failure in those samples ends
the check. Explicit widths skip the discovery probe.

A simulated JTAG device exercised the real openFPGALoader binaries on
the workstation and under both Pi OS runtimes. All four Gen3 widths
passed. Unsupported widths and changes during sampling were rejected.
Synthetic Linux host data also verified that mismatched link ends and
invalid BAR assignments still fail. The C scatter tester built with
warnings as errors. Simulated registers, timing and completion data
verified the 80% cutoff at each width and rejection one nanosecond later.

Only Gen3 ×8 has a physical reference measurement. Narrower links,
translated PCI bridge windows and the new bandwidth thresholds were
tested in software. A pass covers the active lanes only.

## Physical results with the v1.0.0 kit

On December 18, 2026 the test station used a HawkEye-20G-480 PCB 5B23,
a USB-Blaster I, openFPGALoader v0.13.1 and a separate Linux x86 PCIe host.
The JTAG station and host test the card independently.

| Measurement | Result |
| --- | --- |
| Device and transport | One `0x02E240DD` TAP. Capture-IR and both 32-bit patterns plus the 1024-bit pattern passed. |
| Clock SRAM profile | Configuration status and USERCODE `153B8566` passed. Probe `48454350` returned two successful Si5338 ID reads at `0x71`. |
| Native scatter profile | USERCODE `15407939`, monitor `48455043`, status `00007F0F` for 30/30 samples. |
| Host link | The endpoint and its upstream port both reported 8 GT/s ×8. The live and cached PCI IDs matched `1172:a149`. |
| Host resource check | **FAIL**. Linux showed an assigned 4 KiB BAR0 while the live configuration register read zero. This condition was present before and after testing. |

The host checker treats that BAR mismatch as a failure even when the
link passes. It performs no BAR transactions. In the earlier
[reference validation](../evidence/VALIDATION.md) the Linux host assigned
BAR0 on warm reboot. The kit run did not reboot the host,
write PCI settings or change drivers. The test station started with the
native scatter image, programmed the clock probe and then restored the
same native scatter image using openFPGALoader. The monitor passed 30/30
before and after the change. Both full loads and checks took about
3 minutes 15 seconds each. The host snapshots matched, including the
boot ID, PCI command register, BAR0, driver state and both link ends.
DMA transfers, DDR4 and SFP+ remain outside the scope of these tests.

## Image sources

The release uses the two hardware-tested Quartus Prime Pro 26.3 SOFs
listed below. Both target `10AX048E4F29E3SG`. The source projects and
generation instructions are in the repository. Each package includes both
SVFs with the original Quartus notices. The same SVFs and original SOFs
are also standalone assets in the release. Use `clock.svf` or `native.svf`
with openFPGALoader and `clock.sof` or `native.sof` with Quartus Programmer.
Direct programming bypasses the kit's board checks and software lock.
Each image replaces the running SRAM design and interrupts PCIe.

| Profile | Project | Source SOF SHA-256 |
| --- | --- | --- |
| clock | [clockchip_probe at b65774d](https://github.com/AEW2015/Arria10-HawkEye-20G-48/tree/b65774daa86ff0a4a6b852b07e37d49e6d2fd6ff/clockchip_probe) | `5bcee8b239f30b8d31e400e685d33c209ef39a00d6c973b455dcee1b15dc06ce` |
| native | [pcie-native-sg at 2de69ca](https://github.com/AEW2015/Arria10-HawkEye-20G-48/tree/2de69ca9f22be86976c615cc93cd0df1eecbdeca/pcie_native) | `09e36359a15b78931f86d10afa7df67ea8441f85c68e274f9e423f3d15454c67` |

The JTAG sequence uses the fitted single-node SLD hub with one select
bit above four instruction bits. The clock read command and response
mask follow [the clock probe](../clockchip_probe/read_probe.tcl).
The native status layout follows [the native wrapper](../pcie_native/hawkeye_pcie_native.sv.in)
and [the monitor reader](../pcie_probe/read_link.tcl).
The native design can perform DMA when driven by host software. The kit
uses only its monitor and PCI configuration space.

## Maintainer packaging

From the repository root, generate programming-only vectors from the two
original SOFs, with the clock frequency reported by the USB-Blaster I backend.
Use `clock.sof` and `native.sof` below as local names for those inputs.
Verify their digests against the table above. Build the DEB with
`dpkg-deb` and the RPM on AlmaLinux 9 with `rpm-build` installed.
Use a separate output directory per format and then collect all eight
artifacts and their checksums.

```sh
mkdir -p build
quartus_cpf -c -q 24.0MHz -g 1.8 -n p clock.sof build/clock.svf
quartus_cpf -c -q 24.0MHz -g 1.8 -n p native.sof build/native.svf
python3 -B bringup/prepare_images.py build/clock.svf build/native.svf build/images
python3 -B -m unittest discover -s bringup
python3 -B bringup/package.py build/images build/zip
python3 -B bringup/package.py build/images build/deb --format deb
python3 -B bringup/package.py build/images build/rpm --format rpm
mkdir -p build/dist
cp build/zip/*.zip build/deb/*.deb build/rpm/*.rpm build/dist/
cp build/images/clock.svf build/images/native.svf clock.sof native.sof build/dist/
cp bringup/HawkEye.ipynb build/dist/
cat build/zip/SHA256SUMS build/deb/SHA256SUMS build/rpm/SHA256SUMS > build/dist/SHA256SUMS
(cd build/dist && sha256sum clock.svf native.svf clock.sof native.sof HawkEye.ipynb >> SHA256SUMS)
(cd build/dist && sha256sum -c SHA256SUMS)
```

`prepare_images.py` verifies the data vector digests, instruction sequence
and configuration status mask, joins wrapped vectors, strips the build
path and adds an IDCODE check and final TAP reset. The runner verifies the
whole SVF before passing a private copy to the loader. The packages are
unsigned and include checksums for the extracted files.

A fresh compile can produce different bytes. Review the fitted design,
timing, configuration vectors and identifiers and revalidate both hardware
profiles before updating any pinned values for another release.
