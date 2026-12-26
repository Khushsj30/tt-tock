# Example programs: what was measured

The numbers below were measured on the Python simulator at 60 MHz, against the device models in `test/protocol_models.py`. The same programs also pass on the RTL and on the gate-level netlist (`test/test_chip_protocols.py`). sigrok-cli 0.7.2 decodes UART TX, SPI (all modes) and I2C to the same bytes.

| Program | Words | Pins | Result |
|---|---|---|---|
| `uart_tx` | 7 | O12 | 115200 and 9600 |
| `uart_rx` | 10 | I8 | 9600, 115200, 1 MBd; framing error, glitch, overflow |
| `spi_cpha0` / `spi_cpha1` | 9 / 9 | O0-O1, I2, O3 | modes 0-3 |
| `eth10_tx` | 24 | O0 TX+, O1 TX- | 10BASE-T transmit, RTL only: frames of 60 to 1,514 bytes with correct FCS, link pulses, host clock up to about 1,600 ppm off |
| `i2c_controller` | 23 | O2 SCL, O3 SDA | 100/400 kHz, ACK/NACK, repeated START, clock stretching |

**UART RX baud tolerance:** a sender off by -4.0 % to +3.5 % is received correctly at 115200 baud (swept in 0.5 % steps, back-to-back bytes, 8 edge phases).

**SPI limits:** SCK = 60 MHz / (4 × DIV).

| DIV | SCK | MISO delay allowed after the shifting edge |
|---|---|---|
| 1 | 15 MHz | none: does not work (input synchronizer) |
| 2 | 7.5 MHz | 0 clks |
| 3 | 5 MHz | 2 clks (33 ns) |
| 4 | 3.75 MHz | 4 clks (67 ns) |
| 5 | 3 MHz | 6 clks (100 ns) |

Real boards add pad and mux delay (about 10 ns round trip, rules p.8), so use DIV ≥ 3 on silicon.

**I2C** (shortest times seen, ns; limits from NXP UM10204 rev 7.0 table 11; line rise modelled as 3 clks, so a real slow pull-up is not covered):

| | 100 kHz seen / min | 400 kHz seen / min |
|---|---|---|
| SCL period | 10150 / 10000 | 2617 / 2500 |
| tLOW | 5550 / 4700 | 1417 / 1300 |
| tHIGH | 4600 / 4000 | 1200 / 600 |
| tSU;STA | 5100 / 4700 | 1317 / 600 |
| tHD;STA | 4500 / 4000 | 1117 / 600 |
| tSU;STO | 5150 / 4000 | 1367 / 600 |
| tBUF | 18450 / 4700 | 4567 / 1300 |

Not covered: multi-controller arbitration. The hardware does not stop on a NACK; the host checks each result word before sending the next.

**10BASE-T transmit** (`test/test_eth10.py`): the chip does the Manchester coding, the end-of-frame pulse and the link pulses. The host computes the FCS and sends the frame as one SPI burst at 10 MHz, the same rate as the wire. Not covered: receiving, collisions, the transformer and the line levels, and clock accuracy (the demo board's clock is not guaranteed within the 100 ppm of 10BASE-T, rules p.9).
