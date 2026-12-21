# Gen3 ×8 Native Avalon-ST DMA smoke test

This example uses the Arria 10 hardened PCIe controller and transceivers
for Gen3 ×8 link training, configuration space, transaction and data
link protocols. The custom [DMA application](native_dma.sv) connects
directly to the single-packet 256-bit Avalon-ST interface. The design
uses a small BAR0 register block, issues one posted write and follows it
with one ordered read to the same IOMMU-mapped host address. A passing
completion and matching data prove both directions. See the
[Arria 10 hard-IP interface](https://docs.altera.com/r/docs/683647/current).

## Open in Quartus

Run `./scripts/prepare.sh pcie-native` from the repository root in the
licensed Quartus Prime Pro 26.3 environment. Open the printed
**hawkeye_pcie_native.qpf** and compile the project. The generated
**native_hip.ip** is available in the project for inspection. The
[wrapper template](hawkeye_pcie_native.sv.in) and
[project generator](prepare_project.py) bind the hard endpoint and DMA
application to the 5B23 pinout and the 100 MHz slot reference at R24.

## Run the Linux smoke test

Load the SOF over JTAG and enumerate the endpoint. Confirm ID `1172:a149`
and a 4 KiB BAR0. From the repository root, use the native JTAG decoder
with either native SOF to check LTSSM, link-up, active lanes and application
reset. The reader defaults to the vendor PIO and integrated DMA status
format when invoked without an argument.

```sh
quartus_stp -t pcie_probe/read_link.tcl native
```

Confirm 8 GT/s at ×1, ×2, ×4 or ×8 on the Linux root complex with `lspci -vv -s BDF`.
Bind the endpoint's IOMMU group to `vfio-pci` before running the host
tester. [PCIe host setup](../pcie_probe/README.md#dma-smoke-test)

```sh
mkdir -p build
cc -std=c11 -O2 -Wall -Wextra -Werror pcie_probe/dma_smoke.c -o build/dma_smoke
./build/dma_smoke --native 0000:02:00.0
```

Use the actual BDF on your host. The test maps a host buffer at IOVA
`0x100000000`, uses aligned 32-bit BAR accesses, and allows one outstanding BAR
read at a time. The expected result is `HAWKEYE_NATIVE_DMA_PASS`. After
an error or timeout, reload the SOF to reset the tag and status.

## Scatter DMA benchmark

Run `./scripts/prepare.sh pcie-native-sg` to generate the separate Gen3 ×8
Quartus project with the [scatter writer](native_sg_writer.sv). Program the
resulting SOF and check that `1172:a149` enumerates at 8 GT/s ×1, ×2, ×4 or ×8
with a 4 KiB BAR0 assigned. Bind the HawkEye function to `vfio-pci` with
the IOMMU enabled. The host must support the VFIO Type 1 IOMMU and a DMA
mapping at IOVA `0x100000000`.
The process needs access to that VFIO group and a memory-lock limit of
at least 5 MiB for its DMA and guard pages.

```sh
mkdir -p build
cc -std=c11 -O2 -Wall -Wextra -Werror pcie_probe/dma_smoke.c -o build/dma_smoke
./build/dma_smoke --sg-write 0000:02:00.0
```

The host enqueues 64 descriptors with different IOVAs and alternating
64 KiB and 32 KiB lengths. The endpoint automatically advances between
descriptors and sweeps the list 32 times with a different pattern per sweep.
Each TLP is
128 or 256 bytes according to the configured PCIe Max Payload Size.
The engine splits at each 4 KiB boundary and finishes with a posted
marker in the same ordering domain. The host measures the time from
doorbell to marker, checks the completed descriptor count and verifies
every final-sweep DWORD plus the guard regions.

Each of the three card-to-host trials transfers 96 MiB of payload. The
tester reports the negotiated width in `HAWKEYE_SG_LINK` and checks speed
and width before and after every trial. All three trials must pass the
integrity checks and reach 80% of the negotiated Gen3 post-encoding ceiling.

| Negotiated link | Ceiling (GB/s) | 80% target (GB/s) | Maximum elapsed time per trial |
| --- | ---: | ---: | ---: |
| Gen3 ×1 | 0.984615 | 0.787692 | 127,795,200 ns |
| Gen3 ×2 | 1.969231 | 1.575385 | 63,897,600 ns |
| Gen3 ×4 | 3.938462 | 3.150769 | 31,948,800 ns |
| Gen3 ×8 | 7.876923 | 6.301538 | 15,974,400 ns |

The rates shown are rounded. The benchmark and [offline log reader](../bringup/scatter_log.py)
use the unrounded rates. A pass covers only the negotiated lanes. For a
full-width check, confirm `lanes=8` in the header as well as the final
`HAWKEYE_SG_C2H_80_PERCENT_PASS` marker. Gen2 links and other widths are
outside this benchmark. The `--native` one-word smoke test remains available.

## Simulation

```sh
mkdir -p build
iverilog -g2012 -s native_dma_tb -o build/native_dma.vvp \
  pcie_native/native_dma.sv pcie_native/native_dma_tb.sv
vvp build/native_dma.vvp
```

The testbench checks BAR readback, backpressure, DMA packet formatting,
ordered readback and fault handling against its Avalon-ST model.

```sh
iverilog -g2012 -DHAWKEYE_DMA_SG=1 -s native_sg_tb -o build/native_sg.vvp \
  pcie_native/native_sg_writer.sv pcie_native/native_dma.sv pcie_native/native_sg_tb.sv
vvp build/native_sg.vvp
```

The scatter testbench checks both payload sizes, backpressure, 64-bit
address rollover, multiple descriptors, payload contents and the marker.
Its 256-byte test with an always-ready Avalon-ST model delivered 7.022 GB/s
at 250 MHz, including short-list and marker overhead. This rate measures
the application schedule at the hard IP interface. Board link efficiency
is measured separately by `--sg-write`.

To exercise the host benchmark's full descriptor ring in simulation, run
the same testbench with Verilator. Each trial checks 2,048 descriptor
completions, every emitted TLP address and payload word, and the final
marker. Three seeds exercise each of the three payload and readiness
configurations. [Measured simulation rates](../evidence/VALIDATION.md#native-pcie-build-and-simulation)

```sh
mkdir -p build
verilator --binary --timing --timescale 1ns/1ps -j 4 -DHAWKEYE_DMA_SG=1 \
  --top-module native_sg_tb --Mdir build/sg-workload \
  pcie_native/native_sg_writer.sv pcie_native/native_dma.sv pcie_native/native_sg_tb.sv
build/sg-workload/Vnative_sg_tb +full_workload
```

## Build results

The December 6, 2026 rebuild used separate clean checkouts of `2de69ca`
with Quartus Prime Pro 26.3 build 114. Both RTL testbenches passed and
both projects produced SOFs. The smoke image used 325 ALMs, 740 registers
and zero M20Ks, with +0.202 ns setup and +0.021 ns hold slack. The scatter
image used 727 ALMs, 1,278 registers and two M20Ks, with +0.166 ns setup
and +0.015 ns hold slack. Each build had an unmatched generated reset-path
exception and a partially constrained `pcie_perst` input. The initial smoke
fit used 324 ALMs and 730 registers, with +0.226 ns setup slack. Its
placement report attributed about 201 ALMs to the custom application.
The scatter host tester also passed its VFIO mock.

## Board results

### December 18, 2026 · Kernel DMA

The [validation report](../bringup/VALIDATION.md) includes live host
measurements from the trusted Farm card at 8 GT/s ×8. The native smoke
image passed its four-byte round trip. Native scatter passed completion,
payload and guard checks but missed the 6.301538 GB/s target. The test
used the [Farm driver](../bringup/farm_dma/native/) and an MPS of 128 B.
See [per-file measurements](../bringup/VALIDATION.md) and the
[Pi 5 driver](../bringup/pi_dma/native/) for direct Gen3 ×1 testing.

### December 6, 2026 · VFIO preflight

Linux enumerated each image as `1172:a149` at 8 GT/s ×8 and assigned its
4 KiB BAR0 after a warm reboot. Each image recorded 30/30 JTAG samples
in L0 with eight active lanes and the application out of reset.

The host exposed zero IOMMU groups. Both the `--native` and `--sg-write`
testers exited at the IOMMU-group lookup before accessing BAR0 or issuing
DMA. That run supplied no hardware throughput data. The
[earlier validation record](../evidence/VALIDATION.md) includes the
full-workload RTL simulation rates.
