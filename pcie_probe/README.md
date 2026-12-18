# HawkEye Gen3 ×8 PCIe tests

See the [native DMA project](../pcie_native/README.md) for a custom Avalon-ST
application on the same hardened protocol controller.

Run `./scripts/prepare.sh pcie-dma` from the repository root and open its
`hawkeye_pcie.qpf` in Quartus. `hawkeye_dma.qsys` is the associated Platform
Designer system. The generator migrates the installed Arria 10
`ep_g3x8_avmm256_integrated.qsys` example and wraps it in the 5B23 pin
assignments and JTAG link monitor. BAR0 controls the DMA descriptor engine.
BAR4 accesses 32 KiB of dual-port on-chip RAM. The device ID is `1172:e001`.

The reference fit produced a SOF with 12,940 ALMs and 51 M20Ks. The
configured Gen3 ×8 DMA example is a bring-up baseline with a −63 ps setup
violation and warnings in the generated PCIe clock constraints. See the
[validation record](../evidence/VALIDATION.md).

## DMA smoke test

1. Compile the project and program the SOF into SRAM. Then enumerate or
   reboot the Linux root complex as required by the slot. Check the selected
   function with `lspci -Dnn` and `lspci -vv -s BDF`. Verify `1172:e001`,
   8 GT/s ×8 and assigned memory regions 0 and 4. A warm reboot allocated
   BARs in earlier HawkEye bring-up on the bench.
2. Enable the host IOMMU and bind that specific test function to `vfio-pci`
   using the host's normal driver binding method. Ensure its IOMMU group is
   viable. Use a host account with access to the group's VFIO device.
3. Build and run the tester from the repository root. Supply the actual
   address found on your host.

   ```sh
   mkdir -p build
   cc -std=c11 -O2 -Wall -Wextra -Werror pcie_probe/dma_smoke.c -o build/dma_smoke
   ./build/dma_smoke 0000:02:00.0
   ```

The test verifies the PCI ID, maps IOMMU-scoped host buffers, prepares eight
2 KiB descriptors per phase, and checks all returned data. It starts H2C
and C2H together in the duplex phase and uses disjoint on-chip ranges. Expect
`H2C PASS`, `C2H PASS`, `DUPLEX PASS` and `HAWKEYE_DMA_SMOKE_PASS`.
Reload the SOF before another run to reset the descriptor queues. On timeout,
the program clears PCI bus mastering before releasing the VFIO file
descriptors. The elapsed times are smoke-test diagnostics.
The software uses the [Arria 10 descriptor controller registers](https://docs.altera.com/r/docs/683425/18.0/arria-10-or-cyclone-10-gx-avalon-memory-mapped-avalon-mm-dma-interface-for-pci-express-solutions-user-guide/read-dma-descriptor-controller-registers)
with the BAR and address map of the installed integrated example.

## Measure DMA bandwidth

Follow the VFIO setup above and start with a fresh `pcie-dma.sof` load.
Use the same host executable and the correct PCI address.

```sh
./build/dma_smoke --vendor-bandwidth 0000:02:00.0
```

The benchmark submits 1,024 batches of eight 2 KiB descriptors per
trial. It compares the entire payload for three 16 MiB trials in each
mode. Duplex transfers 16 MiB each way at once. Divide payload bytes
by elapsed nanoseconds for decimal GB/s. The timed intervals cover
submission through completion. Wall time includes setup and checking.

On the Gen3 ×8 Farm, the attended kernel test verified every payload
word in all nine trials. Medians were 3.141 GB/s H2C, 3.546 GB/s C2H
and 6.184 GB/s summed across both directions in duplex. Including
preparation, reverse transfers and checks, the corresponding medians
were 0.859, 0.919 and 1.038 GB/s. These are measurements of the
integrated controller and on-chip RAM under this workload.

For a trusted board the kit also includes [Farm](../bringup/farm_dma/)
and [Pi 5](../bringup/pi_dma/) drivers. See the
[driver prerequisites](../bringup/README.md#attended-farm-benchmark)
and the [saved hardware results](../bringup/VALIDATION.md).

## PIO diagnostic

Run `./scripts/prepare.sh pcie-pio` to generate the separate BAR2 example.
This image identifies as `1172:a148` with a 4 KiB scratch RAM in BAR2.
On the reference bench it negotiated Gen3 ×8 and passed host word
write/read/restore checks. For the vendor BAR2 PIO and Avalon-MM DMA images,
run `quartus_stp -t pcie_probe/read_link.tcl` to observe LTSSM and negotiated
width over JTAG. For the custom Avalon-ST smoke and scatter images, run
`quartus_stp -t pcie_probe/read_link.tcl native`. Both wrapper types return
the same JTAG monitor ID. Confirm link speed and BAR allocation from Linux.
