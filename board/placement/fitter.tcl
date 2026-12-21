# Optional Quartus Pro 26.3 settings from HawkEye GX480 trials 24 and 35.
# Source once from the QSF in place of overlapping assignments.
# For a seed sweep change only SEED in each independent project copy.
set_global_assignment -name SEED 3
set_global_assignment -name OPTIMIZE_HOLD_TIMING "ALL PATHS"
set_global_assignment -name PLACEMENT_EFFORT_MULTIPLIER 1.5
set_global_assignment -name ROUTER_TIMING_OPTIMIZATION_LEVEL MAXIMUM
