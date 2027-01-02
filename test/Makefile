# Makefile (from ttihp-verilog-template; see docs.cocotb.org/en/stable/quickstart.html)

# defaults
SIM ?= icarus
FST ?= -fst # Use more efficient FST format
TOPLEVEL_LANG ?= verilog
SRC_DIR = $(PWD)/../src
PROJECT_SOURCES = $(notdir $(wildcard $(SRC_DIR)/*.v))

# WAVES=no: skip the FST dump (faster random runs)
ifeq ($(WAVES),no)
COMPILE_ARGS    += -DNO_WAVES
FST =
endif

ifeq ($(MOCK),yes)

# Bench self-test: a mock chip driven by a second ISS. Contains no design logic.
SIM_BUILD				= sim_build/mock$(SHARD)
VERILOG_SOURCES += $(PWD)/mock/mock_chip.v
COMPILE_ARGS    += -DMOCK
COCOTB_TEST_MODULES = mock.test_bench_selftest

else ifneq ($(GATES),yes)

# RTL simulation:
SIM_BUILD				= sim_build/rtl$(SHARD)
VERILOG_SOURCES += $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES))

else

# Gate level simulation:
SIM_BUILD				= sim_build/gl$(SHARD)
COMPILE_ARGS    += -DGL_TEST
COMPILE_ARGS    += -DFUNCTIONAL
COMPILE_ARGS    += -DSIM
# Cell models for the PDK in $(PDK) (ihp-sg13cmos5l or ihp-sg13g2), e.g. sg13cmos5l_stdcell.v
PDK ?= ihp-sg13cmos5l
PDK_CELL_PREFIX = $(patsubst ihp-%,%,$(PDK))
PDK_LIBS_REF = $(PDK_ROOT)/$(PDK)/libs.ref
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_io/verilog/$(PDK_CELL_PREFIX)_io.v
# Newer PDK versions ship the UDP (user-defined primitive) models in a separate file
VERILOG_SOURCES += $(wildcard $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_udp.v)
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_stdcell.v

# this gets copied in by the GDS action workflow
VERILOG_SOURCES += $(PWD)/gate_level_netlist.v

endif

# Allow sharing configuration between design and testbench via `include`:
COMPILE_ARGS 		+= -I$(SRC_DIR) -I$(PWD)

# Include the testbench sources:
VERILOG_SOURCES += $(PWD)/tb.v
TOPLEVEL = tb

# List test modules to run, separated by commas and without the .py suffix:
COCOTB_TEST_MODULES ?= test_lockstep,test_chip_protocols,test_directed,test_host_port,test_long_counters,test_same_clock,test_restart,test_dirty_state,test_at_the_pins,test_measure,test_targets,test_usb,test_usb_device,test_instructions$(RTL_ONLY)
# Left out at gate level, where they only repeat what the RTL run shows and cost much time
ifneq ($(GATES),yes)
RTL_ONLY = ,test_board,test_registers,test_stop_meets_halt,test_sigrok_rtl
endif
export GATES

# SHARD=n gives a parallel run its own build folder and results file (run_lockstep.sh)
ifneq ($(SHARD),)
export COCOTB_RESULTS_FILE = results$(SHARD).xml
endif
export PYTHONPATH := $(PWD):$(PYTHONPATH)

# include cocotb's make rules to take care of the simulator setup
include $(shell cocotb-config --makefiles)/Makefile.sim
