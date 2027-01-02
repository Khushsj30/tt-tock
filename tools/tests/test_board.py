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

    class Pin:
        OUT = 1

        def __init__(self, n, mode, value):
            log.append((n, value))

    tt = NS(shuttle=NS(tt_um_khushsj30_tock=NS(enable=lambda: log.append("enable") or ok[0])),
            clock_project_PWM=lambda hz: log.append(hz), reset_project=lambda on: log.append(on))
    for name, attrs in (("machine", dict(Pin=Pin, SoftSPI=None)), ("ttboard", {}),
                        ("ttboard.demoboard", dict(DemoBoard=NS(get=lambda: tt)))):
        m = ModuleType(name)
        m.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, m)
    monkeypatch.setattr("time.sleep_ms", lambda ms: None, raising=False)
    monkeypatch.delitem(sys.modules, "tock_board", raising=False)
    import tock_board
    assert tock_board.select_tock() is tt and log == ["enable", (19, 1), (17, 0), 60000000, True, False]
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


@pytest.fixture
def board(monkeypatch):
    """tock_board.py on plain registers: every access is logged. fail = raise in the next transfer."""
    from types import ModuleType
    regs, log = {0x04: 0x70C0}, []

    class Pin:
        OUT = 1

        def __init__(self, n, mode=None, value=None):
            self.level = value

        def __call__(self, v):
            self.level = v

    class SoftSPI:
        fail = None

        def __init__(self, **kw):
            pass

        def _check(self):
            if self.fail:
                error, SoftSPI.fail = self.fail, None
                raise error

        def write(self, f):
            self._check()
            self.addr = f[1]
            if f[0]:
                log.append((f[1], [f[i] << 8 | f[i + 1] for i in range(2, len(f), 2)]))
                regs.update({f[1] + i: w for i, w in enumerate(log[-1][1])})

        def read(self, n):
            self._check()
            return b"".join(regs.get(self.addr + i, 0).to_bytes(2, "big") for i in range(n // 2))

    m = ModuleType("machine")
    m.Pin, m.SoftSPI = Pin, SoftSPI
    monkeypatch.setitem(sys.modules, "machine", m)
    monkeypatch.delitem(sys.modules, "tock_board", raising=False)
    import tock_board
    t = tock_board.Tock()
    t.log, t.regs = log, regs
    yield t
    del sys.modules["tock_board"]


@pytest.mark.parametrize("running", range(4))
def test_start_stop_release_bits(board, running):
    board.regs[0x01] = running
    for f, engines, want in ((board.start, (0,), running | 1), (board.start, (1,), running | 2), (board.start, (0, 1), 3),
                             (board.start, (0, 0), running | 1), (board.start, (1, 1), running | 2),
                             (board.stop, (0,), running & 2), (board.stop, (1,), running & 1),
                             (board.release, (0,), running & 2 | 4), (board.release, (1,), running & 1 | 8)):
        board.log.clear()
        f(*engines)
        assert board.log == [(0, [want])], (f.__name__, engines)


@pytest.mark.parametrize("e", [-1, 2, 3, None, "0"])
def test_no_such_engine(board, e):
    for f in (lambda: board.start(0, e), lambda: board.stop(e), lambda: board.release(e), lambda: board.put(e, 0),
              lambda: board.get(e), lambda: board.fault(e, 0)):
        with pytest.raises(ValueError):
            f()
    assert board.log == []


def test_reads_that_lose_a_word_are_refused(board):
    """The chip fetches addr .. addr + n. No fetch may pop a word that the caller does not get."""
    for addr in range(0x100):
        for n in range(1, 0x101 - addr):
            fetched, returned = range(addr, addr + n + 1), range(addr, addr + n)
            lost = any(a in fetched and a != addr for a in (0x20, 0x40)) or (0x0B in fetched and 0x0B not in returned) \
                or (addr < 0x0A and 0x0B in fetched)
            if lost:
                with pytest.raises(ValueError):
                    board.read(addr, n)
            elif n < 3 or addr in (0x22, 0x80, 0xC0):
                assert len(board.read(addr, n)) == n
    for addr, n in ((0x04, 0), (0xFF, 2), (-1, 1)):
        with pytest.raises(ValueError):
            board.read(addr, n)


def test_writes_and_faults_out_of_range(board):
    for f in (lambda: board.write(0x100, 1), lambda: board.write(0xFF, 1, 2), lambda: board.write(-1, 1),
              lambda: board.fault(0, 64), lambda: board.fault(0, 0, skip=256), lambda: board.fault(0, 0, kind=4),
              lambda: board.fault(0, 0, arg=256), lambda: board.fault(0, -1)):
        with pytest.raises(ValueError):
            f()
    assert board.log == []
    board.fault(1, 63, 255, 3, 255)
    assert board.log == [(0x56, [0xFF3F]), (0x57, [0xFF83])]


def test_record_checks_the_level(board):
    board.regs.update({0x0A: 7, 0x0B: 0x4123})
    assert board.record() is None
    board.regs[0x08] = 1 << 8 | 1
    assert board.record() == [7, 0x4123]


@pytest.mark.parametrize("error", [OSError("bus"), KeyboardInterrupt()])
def test_chip_select_rises_after_an_error(board, error):
    for f in (lambda: board.write(0x03, 1), lambda: board.read(0x03)):
        type(board.spi).fail = error
        with pytest.raises(type(error)):
            f()
        assert board.cs.level == 1
