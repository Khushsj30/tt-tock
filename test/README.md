# TOCK tests

cocotb tests that drive the chip through its pins. The same files run on the RTL and on the gate-level netlist.

| File | What it checks |
|---|---|
| `test_lockstep.py` | Random programs: the RTL against the Python simulator (`tools/tock_iss.py`) |
| `test_chip_protocols.py` | The UART, SPI and I2C example programs, loaded over the host SPI port |
| `test_directed.py` | Fault slot corners and same-clock cases |
| `test_host_port.py` | Host SPI port: unrelated clock, cut frames |
| `test_long_counters.py` | Counter limits |
| `test_same_clock.py` | Two events in one clock |
| `test_dht22.py` | Skipped until the program is written, after the RTL freeze |

## Run

Needs Icarus Verilog and `pip install -r requirements.txt`.

```sh
make -B                 # RTL
make -B GATES=yes       # gate level: put the netlist from the gds run here as gate_level_netlist.v
./run_lockstep.sh 1000 4   # 1,000 random programs on 4 jobs
```
