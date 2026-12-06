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
and allocated BAR0. The [PCIe guide](../pcie_probe/README.md) covers host
enumeration and binding the selected IOMMU group to `vfio-pci`.

```sh
mkdir -p build
cc -std=c11 -O2 -Wall -Wextra -Werror pcie_probe/dma_smoke.c -o build/dma_smoke
./build/dma_smoke --native 0000:02:00.0
```

Use the actual BDF on your host. The test maps a host buffer at an IOVA
above 4 GiB, uses aligned 32-bit BAR accesses, and allows one outstanding BAR
read at a time. The expected result is `HAWKEYE_NATIVE_DMA_PASS`. After
an error or timeout, reload the SOF to reset the tag and status.

## Scatter DMA benchmark

Run `./scripts/prepare.sh pcie-native-sg` to generate the separate Gen3 ×8
Quartus project with the [scatter writer](native_sg_writer.sv). Program the
resulting SOF and check that `1172:a149` enumerates at 8 GT/s ×8 with BAR0
assigned. Bind the HawkEye function to `vfio-pci` with the IOMMU enabled.
The process needs access to that VFIO group and a memory-lock limit of
at least 5 MiB for its DMA and guard pages.

```sh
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
benchmark requires all data checks to pass and each trial to reach 80%
of the Gen3 ×8 post-encoding ceiling of 7.876923 GB/s. The corresponding
target is 6.301538 GB/s. The `--native` one-word smoke test remains
available. The scatter benchmark measures card-to-host writes.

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

## Build results

Quartus Prime Pro 26.3 fitted the Gen3 ×8 smoke test on the 10AX048E4F29E3SG
using 324 ALMs, 730 registers, and zero M20K or DSP blocks. The Fitter's
placement report attributes about 201 ALMs to the custom application.
TimeQuest reported worst-case setup slack of +0.226 ns and hold slack
of +0.021 ns. The generated IP SDC emitted an unmatched reset-path
exception warning for `reset_status_1sync`.

The application testbench passed. Physical link enumeration and DMA
readback on the HawkEye are pending.

The scatter build compiled with 727 ALMs, 1,278 registers, two M20Ks for
descriptors, and zero DSP blocks. Worst setup slack was +0.166 ns and
worst hold slack was +0.015 ns. The generated SDC reported the same
reset-path warning. The scatter RTL test and host VFIO mock passed.
Physical throughput measurements require the HawkEye IOMMU group on
Farm Host.
