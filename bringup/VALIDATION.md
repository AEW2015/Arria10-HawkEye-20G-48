# HawkEye bring-up kit v1.0.0

## Hardware coverage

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
generation instructions are in the repository. Generated images are
distributed only in the release kit. The original Quartus notices remain
in each SVF.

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

```sh
mkdir -p build
quartus_cpf -c -q 24.0MHz -g 1.8 -n p clock.sof build/clock.svf
quartus_cpf -c -q 24.0MHz -g 1.8 -n p native.sof build/native.svf
python3 -B bringup/prepare_images.py build/clock.svf build/native.svf build/images
python3 -B -m unittest discover -s bringup
python3 -B bringup/package.py build/images build/dist
(cd build/dist && sha256sum -c SHA256SUMS)
```

`prepare_images.py` verifies the data vector digests, instruction sequence
and configuration status mask, joins wrapped vectors, strips the build
path and adds an IDCODE check and final TAP reset. The runner verifies the
whole SVF before passing a private copy to the loader. The archive includes
checksums for the extracted files.

A fresh compile can produce different bytes. Review the fitted design,
timing, configuration vectors and identifiers and revalidate both hardware
profiles before updating any pinned values for another release.
