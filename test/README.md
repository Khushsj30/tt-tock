# TOCK tests

cocotb tests that drive the chip through its pins. The same files run on the RTL and on the gate-level netlist.

| File | What it checks |
|---|---|
| `test_lockstep.py` | Random programs: the RTL against the Python simulator (`tools/tock_iss.py`) |
| `test_chip_protocols.py` | The UART, SPI, I2C and WS2812 example programs, loaded over the host SPI port |
| `test_directed.py` | Fault slot corners and same-clock cases |
| `test_host_port.py` | Host SPI port: unrelated clock, cut frames |
| `test_long_counters.py` | Counter limits |
| `test_same_clock.py` | Two events in one clock |
| `test_instructions.py` | Every instruction encoding, with every side-set mode, delay and stall |
| `test_targets.py` | TOCK as the SPI or I2C device, both ends on one chip, and a device with faults |
| `test_usb.py` | Low-speed USB packets, sent and received, and one with a missing stuffed bit |
| `test_usb_device.py` | TOCK as a USB mouse: descriptors, configuration, movements, a lost ACK, a new request, a processor that pauses |
| `test_board.py` | The demo board's loader (`board/tock_board.py`), unchanged, loading and running programs |
| `test_restart.py` | What an engine restart, a start and a STOP fault leave behind |
| `test_dirty_state.py` | Reset and restart of a chip that has been used; every address read back |
| `test_at_the_pins.py` | What a user must know at the pins: STOP keeps them, input skew, reset in every clock of a frame, capture times |
| `test_measure.py` | MEASURE at each threshold, one tick either side |
| `test_registers.py` | Every configuration bit, all 16 capture records, long pulses |
| `test_stop_meets_halt.py` | Host stop in the clock of a HALT |
| `test_sigrok_rtl.py` | sigrok decodes the UART, SPI, I2C and USB pins (skips without `sigrok-cli`) |
| `coverage/` | Line coverage, and a replay of every pin in Verilator |
| `test_dht22.py` | Skipped until the program is written, after the RTL freeze |

## Run

Needs Icarus Verilog and `pip install -r requirements.txt`.

```sh
make -B                 # RTL
make -B GATES=yes       # gate level: put the netlist from the gds run here as gate_level_netlist.v
./run_lockstep.sh 1000 4   # 1,000 random programs on 4 jobs
python3 run_mutations.py /tmp/bugs 4    # 10 bugs planted by hand: which test catches each
python3 run_mutants.py /tmp/mutants      # small changes all over the RTL, chosen by a script
make PLUSARGS=+record=pins.txt && bash coverage/run_coverage.sh out pins.txt   # coverage
```
