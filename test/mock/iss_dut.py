"""Plays the chip in the bench self-test: an ISS plus the host SPI port, at pin level."""
from cocotb.triggers import RisingEdge

from host_port import HostPortModel
from tock_iss import Chip
from tock_trace import pack, snapshot


class MockChip:
    """fault(chip, cycle), if given, runs every clk and may corrupt the state."""

    def __init__(self, dut, fault=None):
        self.dut, self.fault = dut, fault

    async def run(self):
        d, m = self.dut, self.dut.user_project
        chip = None
        while True:
            await RisingEdge(d.clk)                  # inputs still show the clk that just ended
            if chip is None or not d.rst_n.value.is_resolvable or not int(d.rst_n.value):
                chip, port, cycle = Chip(), HostPortModel(), 0
                sh = miso = n = 0
                sck_d = [0, 0, 0]
            else:
                ui = int(d.ui_in.value)
                chip.ui_in, chip.uio_in = ui, int(d.uio_in.value)
                ev = port.step(ui & 1, ui >> 1 & 1, ui >> 2 & 1)
                chip.step(ev)
                # MISO: shift out on the falling edge seen through the synchronizer (isa.md 6)
                sck_d = [ui & 1] + sck_d[:2]
                if sck_d[2] and not sck_d[1] and n:
                    miso, sh, n = sh >> 15 & 1, sh << 1 & 0xFFFF, n - 1
                if ev and not ev[0]:
                    sh, n = chip.host_rdata, 16
                if self.fault:
                    self.fault(chip, cycle)
                cycle += 1
            m.uo.value, m.uio.value, m.oe.value = chip.pad[0] | miso << 7, chip.pad[1], chip.pad[2]
            m.state.value = pack(snapshot(chip))
