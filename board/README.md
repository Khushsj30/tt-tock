# TOCK on the Tiny Tapeout demo board

Load any example program from the demo board's RP2350 and use the fault slot, from a Python prompt over USB.

**Not run on a real board yet: the chip does not exist.** The loader is tested unchanged against the chip's RTL
(`test/test_board.py`) and runs in MicroPython for Linux (`tools/tests/test_board.py`). `select_tock()` is the exception:
it only calls Tiny Tapeout's SDK, and is tested against a stand-in for it. Pin numbers and SDK calls come
from Tiny Tapeout's [MicroPython SDK](https://github.com/TinyTapeout/tt-micropython-firmware), board v3.

| File | Runs on | What it does |
|---|---|---|
| `make_image.py` | PC | assembles an example program and packs it with its settings into one `.json` image |
| `tock_board.py` | demo board | selects TOCK, loads an image, reads it back, starts it, moves data, arms a fault |

## First test: a UART with one wrong stop bit

1. On the PC: `python3 board/make_image.py uart_tx`
2. Copy both files to the board: `mpremote cp board/tock_board.py uart_tx.json :`
3. `mpremote repl`, then:

```python
import time
from machine import UART, Pin
from tock_board import Tock, select_tock, FLIP
select_tock()
uart = UART(1, 115200, tx=Pin(20), rx=Pin(37))   # ui[3] and uo[4]: the RP2350 listens to TOCK
t = Tock()
t.load("uart_tx.json")
t.start(0)
t.put(0, 0x55)
uart.read()                     # ends in b'U'. A 0x00 before it is normal: the line is low until the program runs

t.load("uart_tx.json")          # loading again clears the engine
t.fault(0, pc=6, skip=1, kind=FLIP)   # address 6 is the stop bit; break it on its second run
t.start(0)
for v in (0xA5, 0x3C, 0x7E, 0x55):
    t.put(0, v)
    time.sleep_ms(2)
uart.read()
```

In simulation a receiver gets `A5`, then `3C` with a framing error, then `FF` instead of `7E`, then `55`: the line stays low
after the broken stop bit, so the third byte is lost too. What the RP2350's own UART reports may differ.


- `stop(0)` and a `STOP` fault freeze an engine: a line that it holds low stays low, which can block an I2C bus.
  `release(0)` restarts the stopped engine, which lets go of its `uio` pins.
- `read()` refuses reads that would silently remove a word from a FIFO. For the capture unit use `record()`.
- The host port runs at 1 MHz here, well below the 5 MHz limit for reads.
- `spi`, `i2c`, the device programs and USB work the same way; pins are in `docs/programs.md`. The RP2350 is on the same
  pins, so leave its pins as inputs there. FIFO word formats: the helpers in `examples/protocols.py`.
- Python is slow: about one register access every 0.1 ms or worse. Fast streams and USB packets need C or the RP2350's PIO.
