// SPDX-License-Identifier: GPL-2.0-only
/* One-shot integrated DMA on the attached Pi, using the same test as the Farm. */
#define PI_DEVICE 0xe001U
#define DRIVER "hawkeye_pi_vendor"
#define ENDPOINT bdf
/* The release TXS path is 32 bits. Refuse a high DMA mapping. */
#define VENDOR_DMA_MASK DMA_BIT_MASK(32)
#include "../pi_host.h"
#include "../../farm_dma/vendor/hawkeye_vendor.c"
