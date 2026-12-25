## How it works

TOCK is a reprogrammable protocol emulator. Two small engines run 16-bit programs, loaded over SPI, that
read and write pins with cycle-exact timing. A pulse classifier (`MEASURE`) decodes pulse widths, a fault
slot runs an unchanged program with one chosen fault, and a capture unit records pin changes with time
stamps. The specification is [`isa.md`](isa.md).

## How to test

Reset, load a program over the host SPI port (`ui_in[0]` SCK, `ui_in[1]` MOSI, `ui_in[2]` CSn,
`uo_out[7]` MISO), then set the run bit. `examples/` holds the programs and `test/` the cocotb tests.
The host port and register map are in `isa.md`.

## External hardware

None for the tests. A protocol target (for example a UART, SPI or I2C device) on the bidirectional pins.
I2C needs pull-up resistors.
