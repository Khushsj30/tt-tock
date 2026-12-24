"""DHT22 / AM2302 sensor model, written from the Aosong AM2302 product manual (single-bus section, timing
table 6): https://www.mouser.com/datasheet/2/830/AM2302_manual-2487540.pdf
Written before any TOCK DHT22 program exists (decisions D6), so the program cannot shape the model.

One open-drain line with a pull-up. Call step(host_low) once per clk; it returns the line level.
"""

# microseconds: (min, typ, max), table 6
T_BE = (800, 1000, 20000)    # host holds the line low (start signal)
T_GO = (20, 30, 200)         # released line, until the sensor answers
T_REL = (75, 80, 85)         # sensor response, low
T_REH = (75, 80, 85)         # sensor response, high
T_LOW = (48, 50, 55)         # low part of every bit
T_H0 = (22, 26, 30)          # high part of a 0
T_H1 = (68, 70, 75)          # high part of a 1
T_EN = (45, 50, 55)          # final low, then the sensor releases the line


def frame(humidity, temperature):
    """The five bytes for a reading: values times 10, sign-magnitude temperature, byte sum."""
    h = round(humidity * 10)
    t = round(abs(temperature) * 10) | (0x8000 if temperature < 0 else 0)
    b = [h >> 8, h & 0xFF, t >> 8, t & 0xFF]
    return b + [sum(b) & 0xFF]


class Dht22:
    """corner: 0 = every sensor time at its minimum, 1 = typical, 2 = maximum.
    fault: None, "silent" (never answers), "checksum" (parity byte off by one), or ("dies", n): releases the
    line for good after n data bits. Host-side rule breaks are collected in .errors."""

    def __init__(self, clk_hz, humidity=65.2, temperature=-10.1, corner=1, fault=None):
        self.per_us = clk_hz / 1e6
        self.corner, self.fault = corner, fault
        self.data = frame(humidity, temperature)
        if fault == "checksum":
            self.data[4] ^= 1
        self.errors, self.frames = [], 0
        self.low_for = self.high_for = 0
        self.wave = []               # [[clks, sensor_pulls_low], ...] still to play
        self.waiting = False         # a good start signal was seen; answer once the line is released

    def _clks(self, t):
        return round(t[self.corner] * self.per_us)

    def _answer(self):
        bits = [byte >> (7 - i) & 1 for byte in self.data for i in range(8)]
        cut = self.fault[1] if isinstance(self.fault, tuple) and self.fault[0] == "dies" else None
        w = [[self._clks(T_GO), False], [self._clks(T_REL), True], [self._clks(T_REH), False]]
        for bit in bits[:cut]:
            w += [[self._clks(T_LOW), True], [self._clks(T_H1 if bit else T_H0), False]]
        if cut is None:
            w.append([self._clks(T_EN), True])
        return w

    def step(self, host_low):
        dev_low = False
        if self.wave:
            left, dev_low = self.wave[0]
            if host_low:
                self.errors.append("host pulled the line while the sensor was sending")
                self.wave = []
            else:
                self.wave[0][0] = left - 1
                if left <= 1:
                    self.wave.pop(0)
                    if not self.wave:
                        self.frames += 1
        elif host_low:
            self.low_for += 1
        elif self.low_for:                      # the host has just released the line
            us = self.low_for / self.per_us
            self.low_for = 0
            if not T_BE[0] <= us <= T_BE[2]:
                self.errors.append(f"start signal {us:.0f} us, allowed {T_BE[0]}..{T_BE[2]}")
            elif self.fault != "silent":
                self.wave = self._answer()
        return 0 if host_low or dev_low else 1
