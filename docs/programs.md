# Example programs: what was measured

The numbers below were measured on the Python simulator at 60 MHz, against the device models in `test/protocol_models.py`. The same programs also pass on the RTL and on the gate-level netlist (`test/test_chip_protocols.py`, `test_targets.py`, `test_usb.py`, `test_usb_device.py`). sigrok-cli 0.7.2 decodes UART TX, SPI (all modes) and I2C to the same bytes.

| Program | Words | Pins | Result |
|---|---|---|---|
| `uart_tx` | 7 | O12 | 115200 and 9600 |
| `uart_rx` | 10 | I8 | 9600, 115200, 1 MBd; framing error, glitch, overflow |
| `spi_cpha0` / `spi_cpha1` | 9 / 9 | O0-O1, I2, O3 | modes 0-3 |
| `eth10_tx` | 24 | O0 TX+, O1 TX- | 10BASE-T transmit, RTL only: frames of 60 to 1,514 bytes with correct FCS, link pulses, host clock up to about 1,600 ppm off |
| `i2c_controller` | 23 | O2 SCL, O3 SDA | 100/400 kHz, ACK/NACK, repeated START, clock stretching |
| `spi_target` | 15 | I4 MOSI, O5 MISO, I6 SCK, I7 CS | mode 0, any frame length, frames cut in mid-byte |
| `i2c_target` | 64 | O4 SDA, O5 SCL | own 7-bit address, 100/400 kHz, read, write, repeated START, stretches the clock while the host is busy |
| `usb_ls_tx` | 21 | O4 D+, O5 D- | low-speed USB packets, 1.5 Mbit/s: SYNC, NRZI, bit stuffing, end of packet |
| `ws2812` | 4 | O12 | WS2812 LEDs, 1.25 us per bit; the worked example of [`your-own-program.md`](your-own-program.md) |
| `usb_ls_rx` | 31 | I4 D+, I5 D- | low-speed USB packets: bit clock recovery, NRZI, stuffed bits removed, end of packet, missing stuffed bit reported |
| `usb_dev_tx` + `usb_dev_rx` | 51 + 30 | IO4 D+, IO5 D- | a low-speed USB device that answers by itself: data, ACK, NAK |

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

## TOCK as the device

`test/test_targets.py` runs the two target programs on the RTL, in lockstep with the simulator, against controller models that see only the pins. The wires are also joined to TOCK's own controller programs, so one chip plays both ends at once. With the fault slot the device can misbehave on purpose: it refuses a byte (NACK), or answers with one wrong bit.

| Limit | Value |
|---|---|
| SPI target, answering | SCK up to 3.75 MHz (16 clks per bit), simulated, no pad delay |
| SPI target, receiving only | SCK up to 7.5 MHz, the fastest tried |
| SPI target, chip select | CS must be low at least 8 clks (133 ns) before the first SCK edge, 9 if the controller runs on another clock. Later than that and the first answer bit is wrong |
| SPI target, back-to-back answers | 4 words are queued; beyond that the host must refill in time |
| I2C target | fills all 64 words. No general call, no 10-bit address |
| A controller that goes silent in mid-byte | the engine waits until the host restarts it, because WAIT has no timeout. The SPI target recovers when CS rises |

## Low-speed USB, one packet at a time

Low-speed USB is 1.5 Mbit/s on two wires. `usb_ls_tx` and `usb_ls_rx` do the line coding on the chip, one engine each. The host computes and checks the CRC (`usb_token`, `usb_data` in `examples/protocols.py`), because the engines have no XOR.

| Job | Done by |
|---|---|
| SYNC, NRZI, bit stuffing and unstuffing, end of packet, bit clock recovery | the programs |
| CRC5, CRC16, deciding what to answer | the host |

How the receiver finds the bit clock: after each edge it waits 25 clks, then runs `MEASURE` for at most 31. If the line changes in that time the bit was a 0, and timing starts again from that edge. If `MEASURE` times out, a whole bit passed without a change, so it was a 1.

| Receiver limit (simulator, 36 packets, many with stuffed bits) | Value |
|---|---|
| Sender clock error | -4 % to +5 % accepted, -5 % and +6 % not (1 % steps, 3 edge phases). USB allows ±1.5 % |
| Edge jitter, with ±1.5 % clock error | every edge moved by up to ±5 clks (83 ns) at random |
| Host | a byte arrives every 5.3 us and only 4 words are queued, so SPI speed is the limit. At 7.5 MHz SCK (simulation only) every packet size works. At 5 MHz, the most `isa.md` advises on a board, packets of up to 7 bytes work (4 data bytes, such as a mouse report), with 40 idle bits after each; 11-byte packets can lose data |

The mark at the end of a packet only says that the bit stuffing was right. The host must check PID and CRC (`usb_valid`); they also catch bytes lost to a full FIFO. Bus resets and keep-alives are not reported. The transmitter needs a new word every 10.7 us; if one comes late the line holds its level and the packet is broken.

`test/test_usb.py` runs both programs on the RTL, in lockstep with the simulator. sigrok's USB decoder reads the transmitted packets and accepts both CRCs. With the fault slot, the transmitter leaves out one stuffed bit; the receiver reports it, and the next packet arrives intact.

What this pair is not: a USB device or host by itself. An answer must start within a few bit times, and reading one word over SPI already takes 4.3 us, about 6 bit times. The next section moves that decision onto the chip.

## A low-speed USB device that answers by itself

`usb_dev_rx` (engine 1) reports every packet to the host processor. `usb_dev_tx` (engine 0) looks at two bits of the packet's type while it arrives and answers without the host:

| Packet from the USB host | Answer |
|---|---|
| IN | the packet waiting in the TX FIFO, or NAK if there is none |
| DATA0, DATA1 | ACK, and the TX FIFO is emptied, because what waits there answers an older request |
| OUT, SETUP, ACK | none |

The two engines share two flags: the receiver says "end of packet", the sender says "this one is mine, don't listen". Answers start 4.85 bit times after the end of the packet, counted from the end of SE0 (`test/test_usb_device.py`, RTL).

`examples/usb_mouse.py` is the software for the processor behind the chip: descriptors, configuration, DATA0/DATA1, repeats. With it TOCK acts as a USB mouse, in simulation: in `test/test_usb_device.py` a model of a USB host reads the descriptors, configures the mouse and reads three movements. All register accesses go through the SPI port, at SCK = clk/12 for reads and clk/4 for writes.

| Limit | Value |
|---|---|
| USB host clock error | -2 % to +2 % tested on the simulator; USB allows ±1.5 % |
| Processor behind TOCK | a packet of more than 4 words (more than 4 data bytes) needs its next words while it is being sent, one per 10.7 us. In simulation the margin is about 1 us of extra time per register access, and with writes at clk/12 as well the mouse does not start. So this needs compiled code without long interrupts; the MicroPython loader in `board/` is too slow |
| A late processor | the packet stops in the middle and the wires stay driven until the missing words arrive, or until the software restarts the engine. The USB host then has to repeat the request (`test_usb_mouse_late_processor`). The RX FIFO holds two tokens; if it is not read before the third, that one gets no answer, and a late one may go out when the FIFO is read |
| A new request while an answer is being written | the words written after the FIFO was emptied are left over. The software clears them; if the next IN comes sooner, the USB host sees one damaged packet and repeats |
| Address and endpoint | not checked. It must be the only low-speed device on the wires, not behind a hub with others. An IN for endpoint 1 during a control read gets the control data |
| CRC | not checked on the chip: a damaged data packet gets an ACK too |
| Bus reset | not reported. The mouse software starts from the beginning at SET_ADDRESS |

Nothing was tested with a real USB port, and the pins are plain 3.3 V logic, not USB transceivers.

## 10BASE-T transmit

The chip does the Manchester coding, the end-of-frame pulse and the link pulses (`test/test_eth10.py`). The host computes the FCS and sends the frame as one SPI burst at 10 MHz, the same rate as the wire. Not covered: receiving, collisions, the transformer and the line levels, and clock accuracy (the demo board's clock is not guaranteed within the 100 ppm of 10BASE-T, rules p.9).
