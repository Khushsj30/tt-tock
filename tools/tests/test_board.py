"""board/: the images, and the loader in a real MicroPython if one is installed.
The loader against the chip itself is test/test_board.py."""
import json
import os
import shutil
import subprocess
import sys

import pytest

BOARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "board")
sys.path.insert(0, BOARD)
import make_image  # noqa: E402

# A stand-in for the RP2350's `machine`: SoftSPI talks to plain registers instead of a chip.
MACHINE = '''
regs = {0x04: 0x70C0}
class Pin:
    OUT = 1
    def __init__(self, n, mode=None, value=None): self.n = n
    def __call__(self, v): SoftSPI.head = None
class SoftSPI:
    head = None
    def __init__(self, **kw): pass
    def write(self, f):
        SoftSPI.head = f[1]
        if f[0]:
            for i in range(2, len(f), 2): regs[f[1] + i // 2 - 1] = f[i] << 8 | f[i + 1]
    def read(self, n):
        out = b""
        for i in range(n // 2):
            v = regs.get(SoftSPI.head + i, 0)
            out += bytes([v >> 8, v & 255])
        return out
'''
SCRIPT = '''
import json, sys
import machine
from tock_board import Tock, FLIP
t = Tock()
e = t.load(sys.argv[1])
t.fault(e, pc=6, skip=1, kind=FLIP)
t.start(e)
t.put(e, 0x55)
print(json.dumps([[a, v] for a, v in machine.regs.items()]))
'''


@pytest.mark.parametrize("name", make_image.SETUPS)
@pytest.mark.parametrize("engine", [0, 1])
def test_image_holds_every_write(name, engine):
    eng = (0x20, 0x40)[engine]
    want = {eng + r: int(r == 2) for r in range(2, 0x12)}                # what the program does not set: reset values
    make_image.SETUPS[name](want.__setitem__, engine)
    im = json.loads(json.dumps(make_image.image(name, engine)))
    assert im["engine"] == engine
    assert {a + i: w for a, words in im["writes"] for i, w in enumerate(words)} == want
    imem = 0x80 + 0x40 * engine
    assert set(range(imem, imem + 64)) <= set(want)            # unused program memory is written too


def test_select_tock(monkeypatch):
    """The SDK calls, in order, against a stand-in for ttboard."""
    from types import ModuleType, SimpleNamespace as NS
    log, ok = [], [True]
    tt = NS(shuttle=NS(tt_um_khushsj30_tock=NS(enable=lambda: log.append("enable") or ok[0])),
            clock_project_PWM=lambda hz: log.append(hz), reset_project=lambda on: log.append(on))
    for name, attrs in (("machine", dict(Pin=None, SoftSPI=None)), ("ttboard", {}),
                        ("ttboard.demoboard", dict(DemoBoard=NS(get=lambda: tt)))):
        m = ModuleType(name)
        m.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, m)
    monkeypatch.setattr("time.sleep_ms", lambda ms: None, raising=False)
    monkeypatch.delitem(sys.modules, "tock_board", raising=False)
    import tock_board
    assert tock_board.select_tock() is tt and log == ["enable", 60000000, True, False]
    ok[0] = False
    with pytest.raises(OSError):
        tock_board.select_tock()
    del sys.modules["tock_board"]


@pytest.mark.skipif(not shutil.which("micropython"), reason="micropython not installed")
def test_loader_in_micropython(tmp_path):
    (tmp_path / "machine.py").write_text(MACHINE)
    (tmp_path / "main.py").write_text(SCRIPT)
    shutil.copy(os.path.join(BOARD, "tock_board.py"), tmp_path)
    im = make_image.image("uart_tx", 1)
    (tmp_path / "im.json").write_text(json.dumps(im))
    out = subprocess.run(["micropython", "main.py", "im.json"], cwd=tmp_path, capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr + out.stdout
    regs = {a: v for a, v in json.loads(out.stdout)}
    for addr, words in im["writes"]:
        assert [regs[addr + i] for i in range(len(words))] == words
    assert regs[0x56] == 0x0106 and regs[0x57] == 0x81 and regs[0x40] == 0x55 and regs[0x00] == 2
