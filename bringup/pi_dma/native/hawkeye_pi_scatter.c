// SPDX-License-Identifier: GPL-2.0-only
/* One-shot native smoke and optional scatter on a directly attached Pi. */
#define PI_DEVICE 0xa149U
#define DRIVER "hawkeye_pi_scatter"
#include "../pi_host.h"

static const struct kernel_param_ops pi_bool = { .get = param_get_bool };
static const struct kernel_param_ops pi_int = { .get = param_get_int };
static const struct kernel_param_ops pi_ull = { .get = param_get_ullong };
static bool smoke_pass;
static unsigned long long target_Bps;
module_param_cb(smoke_pass, &pi_bool, &smoke_pass, 0444);
module_param_cb(target_Bps, &pi_ull, &target_Bps, 0444);
MODULE_PARM_DESC(target_Bps, "Minimum bytes/s per trial, 80 percent of negotiated link capacity");

static u64 target_rate(void)
{
	/* 5 GT/s with 8b/10b, or 8 GT/s per lane with 128b/130b. Round up
	 * once across all lanes since measured whole bytes per second round down.
	 */
	return gen == 2 ? 400000000ULL : div_u64(800000000ULL * 128 * lanes + 129, 130);
}

#define SG_TARGET_BPS target_Bps
#include "../../farm_dma/native/hawkeye_scatter.c"
