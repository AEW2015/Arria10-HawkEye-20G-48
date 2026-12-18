# SPDX-License-Identifier: GPL-2.0-only
ifneq ($(KERNELRELEASE),)
obj-m += hawkeye_vendor.o
# A standalone source bundle places vendor_bandwidth.h beside the module.
ifeq ($(wildcard $(src)/vendor_bandwidth.h),)
ccflags-y += -I$(src)/../../../pcie_probe
endif
else
KDIR ?= /lib/modules/$(shell uname -r)/build
.PHONY: all clean
all:
	$(MAKE) -C "$(KDIR)" M="$(CURDIR)" modules
clean:
	$(MAKE) -C "$(KDIR)" M="$(CURDIR)" clean
endif
