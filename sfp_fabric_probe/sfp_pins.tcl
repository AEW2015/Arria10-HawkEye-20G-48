set_location_assignment  PIN_AA16                  -to clk_125m
set_location_assignment  PIN_AC13                  -to sfp_mod_abs_b
set_location_assignment  PIN_AB13                  -to sfp_tx_fault_b
set_location_assignment  PIN_AD13                  -to sfp_tx_disable_b
set_location_assignment  PIN_AF13                  -to sfp_rx_los_b
set_location_assignment  PIN_AD26                  -to sfp_rd_b
set_location_assignment  PIN_AE28                  -to sfp_td_b
set_location_assignment  PIN_AD15                  -to sfp_mod_abs_c
set_location_assignment  PIN_AE16                  -to sfp_tx_fault_c
set_location_assignment  PIN_AE15                  -to sfp_tx_disable_c
set_location_assignment  PIN_AG15                  -to sfp_rx_los_c
set_location_assignment  PIN_AB26                  -to sfp_rd_c
set_location_assignment  PIN_AC28                  -to sfp_td_c
set_instance_assignment -name   IO_STANDARD "HSSI DIFFERENTIAL I/O"    -to sfp_td_b
set_instance_assignment -name   IO_STANDARD "CURRENT MODE LOGIC (CML)"    -to sfp_rd_b
set_instance_assignment -name   IO_STANDARD "HSSI DIFFERENTIAL I/O"    -to sfp_td_c
set_instance_assignment -name   IO_STANDARD "CURRENT MODE LOGIC (CML)"    -to sfp_rd_c
set_instance_assignment -name GLOBAL_SIGNAL  GLOBAL_CLOCK -to clk_125m
set_instance_assignment -name XCVR_VCCR_VCCT_VOLTAGE 0_9V -to sfp_rd_b
set_instance_assignment -name XCVR_VCCR_VCCT_VOLTAGE 0_9V -to sfp_td_b
set_instance_assignment -name XCVR_VCCR_VCCT_VOLTAGE 0_9V -to sfp_rd_c
set_instance_assignment -name XCVR_VCCR_VCCT_VOLTAGE 0_9V -to sfp_td_c
set_instance_assignment -name XCVR_A10_RX_TERM_SEL R_R1   -to sfp_rd_b
set_instance_assignment -name XCVR_A10_RX_ONE_STAGE_ENABLE NON_S1_MODE -to sfp_rd_b
set_instance_assignment -name XCVR_A10_RX_ADP_CTLE_ACGAIN_4S RADP_CTLE_ACGAIN_4S_8 -to sfp_rd_b
set_instance_assignment -name XCVR_A10_RX_EQ_DC_GAIN_TRIM STG2_GAIN7 -to sfp_rd_b
set_instance_assignment -name XCVR_A10_RX_ADP_VGA_SEL RADP_VGA_SEL_4 -to sfp_rd_b
set_instance_assignment -name XCVR_A10_TX_VOD_OUTPUT_SWING_CTRL 23 -to sfp_td_b
set_instance_assignment -name XCVR_A10_TX_PRE_EMP_SIGN_PRE_TAP_1T FIR_PRE_1T_NEG -to sfp_td_b
set_instance_assignment -name XCVR_A10_TX_PRE_EMP_SWITCHING_CTRL_PRE_TAP_1T 1 -to sfp_td_b
set_instance_assignment -name XCVR_A10_TX_PRE_EMP_SIGN_1ST_POST_TAP FIR_POST_1T_NEG -to sfp_td_b
set_instance_assignment -name XCVR_A10_TX_PRE_EMP_SWITCHING_CTRL_1ST_POST_TAP 5 -to sfp_td_b
set_instance_assignment -name XCVR_A10_TX_PRE_EMP_SIGN_2ND_POST_TAP FIR_POST_2T_NEG -to sfp_td_b
set_instance_assignment -name XCVR_A10_TX_PRE_EMP_SWITCHING_CTRL_2ND_POST_TAP 2 -to sfp_td_b
set_instance_assignment -name XCVR_A10_RX_TERM_SEL R_R1   -to sfp_rd_c
set_instance_assignment -name XCVR_A10_RX_ONE_STAGE_ENABLE NON_S1_MODE -to sfp_rd_c
set_instance_assignment -name XCVR_A10_RX_ADP_CTLE_ACGAIN_4S RADP_CTLE_ACGAIN_4S_8 -to sfp_rd_c
set_instance_assignment -name XCVR_A10_RX_EQ_DC_GAIN_TRIM STG2_GAIN7 -to sfp_rd_c
set_instance_assignment -name XCVR_A10_RX_ADP_VGA_SEL RADP_VGA_SEL_4 -to sfp_rd_c
set_instance_assignment -name XCVR_A10_TX_VOD_OUTPUT_SWING_CTRL 23 -to sfp_td_c
set_instance_assignment -name XCVR_A10_TX_PRE_EMP_SIGN_PRE_TAP_1T FIR_PRE_1T_NEG -to sfp_td_c
set_instance_assignment -name XCVR_A10_TX_PRE_EMP_SWITCHING_CTRL_PRE_TAP_1T 1 -to sfp_td_c
set_instance_assignment -name XCVR_A10_TX_PRE_EMP_SIGN_1ST_POST_TAP FIR_POST_1T_NEG -to sfp_td_c
set_instance_assignment -name XCVR_A10_TX_PRE_EMP_SWITCHING_CTRL_1ST_POST_TAP 5 -to sfp_td_c
set_instance_assignment -name XCVR_A10_TX_PRE_EMP_SIGN_2ND_POST_TAP FIR_POST_2T_NEG -to sfp_td_c
set_instance_assignment -name XCVR_A10_TX_PRE_EMP_SWITCHING_CTRL_2ND_POST_TAP 2 -to sfp_td_c
set_instance_assignment -name IO_STANDARD "1.8 V" -to clk_125m
set_instance_assignment -name IO_STANDARD "1.8 V" -to sfp_mod_abs_b
set_instance_assignment -name IO_STANDARD "1.8 V" -to sfp_mod_abs_c
set_instance_assignment -name IO_STANDARD "1.8 V" -to sfp_rx_los_b
set_instance_assignment -name IO_STANDARD "1.8 V" -to sfp_rx_los_c
set_instance_assignment -name IO_STANDARD "1.8 V" -to sfp_tx_disable_b
set_instance_assignment -name IO_STANDARD "1.8 V" -to sfp_tx_disable_c
set_instance_assignment -name IO_STANDARD "1.8 V" -to sfp_tx_fault_b
set_instance_assignment -name IO_STANDARD "1.8 V" -to sfp_tx_fault_c
