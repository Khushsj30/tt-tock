## How it works

TOCK is a reprogrammable protocol emulator. Two small engines run 16-bit programs that read and write pins with
cycle-exact timing, so one chip can speak UART, SPI, I2C and other protocols. The programs live in flip-flops and are
loaded over SPI, 64 words per engine.

- `MEASURE` times a pulse and sorts it into one of four classes, in one instruction.
- The **fault slot** runs an unchanged program with one chosen fault at one chosen moment: hold an instruction, invert
  its pin write, drop it, or stop the engine.
- The capture unit records changes on the input pins with time stamps, and marks when the fault fired.

The full specification is [`isa.md`](https://github.com/Khushsj30/tt-tock/blob/main/docs/isa.md) in the repository.

## How to test

**Clock:** 60 MHz. **Host port:** SPI mode 0, MSB first, CSn low for the whole frame. A frame is 16 header bits (bit 15 =
write, bits 7 to 0 = address) and then 16-bit data words; the address goes up by one after each word. Use SCK up to
15 MHz for writes. For reads use 5 MHz or less on a board (an estimate, not measured).

1. Pulse reset. Read address `0x04`: the answer is `0x70C0`.
2. Assemble a program: `python3 tools/tock_asm.py examples/uart_tx.tasm`.
3. Write its words to `0x80` onwards, and fill the unused words up to `0xBF` with `0xE0C0` (HALT). Program memory is
   random after power-up and is lost when the design is deselected.
4. Write the engine registers from `0x20` onwards. `examples/protocols.py` lists them for each example program.
5. Write `0x0005` to address `0x00` to restart and run engine 0, then write a byte to its FIFO at `0x20`.
6. To break one instruction, arm the fault slot now, after the restart (a restart clears it): `0x36` = `0x0004`
   (instruction 4, the data `out` of `uart_tx`), then `0x37` = `0x0081` (invert its pin write once). The first data bit of
   the next byte is wrong. The high byte of `0x36` is the number of runs to let through first.

With `uart_tx` at 115200 baud, each byte comes out on `uo[4]`, the pin of the demo board's USB serial bridge.

| Example | Pins |
|---|---|
| UART | RX `ui[3]`, TX `uo[4]` |
| SPI controller | CS `uio[0]`, MOSI `uio[1]`, MISO `uio[2]`, SCK `uio[3]` |
| I2C controller | SCL `uio[2]`, SDA `uio[3]` |
| SPI device | MOSI `uio[4]`, MISO `uio[5]`, SCK `uio[6]`, CS `uio[7]` |
| I2C device | SDA `uio[4]`, SCL `uio[5]` |
| Low-speed USB packets, USB mouse | D+ `uio[4]`, D- `uio[5]` |
| WS2812 LEDs | data `uo[4]` |

After reset `uio` pins are inputs, and `uo[6:0]` are low until a program drives them. A UART line is therefore low until
the program starts, which a receiver may report as a break.

## External hardware

None for a first test: the demo board's microcontroller is the host, and UART uses its USB bridge. For SPI and I2C,
connect a target to the `uio` pins. I2C needs pull-up resistors.
