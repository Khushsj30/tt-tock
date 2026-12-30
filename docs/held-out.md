# Test on protocols chosen after the freeze

**Status: rules published before the draw. Nothing below has been drawn, written or run yet.**

The question: can the finished chip run protocols that were not in mind when it was designed? To make the answer worth
something, the protocols are drawn by a public random number that does not exist yet, and every result is published,
failures included.

## Rules

1. **The chip is fixed first.** Every program runs on the RTL of the `rtl-freeze` tag (planned 6 Jan 2027). No change
   to the RTL, the instruction set or the assembler's language for this test. The commit of the tag is written here before
   the draw. If a bug fix changes the RTL later, all programs run again on the final RTL, and both results are shown.
2. **The draw.** Input: the first [drand](https://drand.love) `quicknet` round at or after **7 Jan 2027, 06:00 UTC**.
   `tools/draw_protocols.py` sorts the list below by SHA-256 of that random number and the name, and takes the first 8.
   Anyone can repeat it. This round counts whatever happens: if the tag is late, the draw stays and this file says that
   the tag came after it.
3. **All 8 are attempted, in the drawn order.** None is swapped. The test ends on
   12 Jan 2027. What is not done by then counts as not passed, and the result is always given out of 8.
4. **Pass** means: TOCK sends at least two different valid frames, at a speed inside the protocol's own limits, from the
   RTL simulation's pins, and sigrok's decoder reads back exactly the data that was sent. If sigrok cannot
   confirm a frame, the result is "not confirmed by sigrok" and does not count as a pass, whatever we think of it.
5. **Receiving** is a second column: the same kind of frame, made by a model written from the document, read by TOCK.
6. **Reported for each:** pass or fail, why, words used of 64, engines used, what the host has to do, number of attempts,
   and the time spent. The AI that writes the programs also knows this design; that is part of the result.

The DHT22 program, planned since 7 Dec 2026, is reported apart from this: it was chosen by hand.

## The list

Source: the decoders of sigrok (libsigrokdecode 0.5.3) that read pins directly, 60 in total. Left out, before the draw:

| Reason | Left out |
|---|---|
| Already built, or already announced | `uart` `spi` `i2c` `usb_signalling` `rgb_led_ws281x` · `am230x` `jtag` `swd` |
| Not a link between two chips: a measuring tool, an encoding, a display or motor | `counter` `graycode` `guess_bitrate` `jitter` `timing` `signature` `parallel` `pwm` `ook` `miller` `morse` `seven_segment` `stepper_motor` |
| A parallel bus of a processor or an instrument, with 8 data lines | `gpib` `ieee488` `mcs48` `z80` |
| Bit clock above 5 MHz in normal use | `ac97` `flexray` `lpc` `sdcard_sd` `aud` |

The other 30 are in the draw. Some will probably not fit in 64 words, and that would be a result too:

`avr_pdi` `can` `cec` `dali` `dcf77` `dmx512` `dsi` `em4100` `em4305` `i2s` `iec` `ir_nec` `ir_rc5` `ir_rc6` `maple_bus`
`mdio` `microwire` `onewire_link` `ps2` `qi` `rc_encode` `sda2506` `spdif` `st7735` `swim` `t55xx` `tdm_audio`
`tlc5620` `usb_power_delivery` `wiegand`
