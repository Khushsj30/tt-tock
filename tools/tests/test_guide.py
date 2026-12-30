"""docs/your-own-program.md: its program, its script and its command do what the text says."""
import json
import os
import re
import subprocess
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
GUIDE = open(os.path.join(ROOT, "docs", "your-own-program.md")).read()


def run(*cmd):
    return subprocess.run([sys.executable, *cmd], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def script(faulty=False):
    main, fault = re.findall(r"```python\n(.*?)```", GUIDE, re.S)
    return main.replace("chip.write(P.CTRL, 1)", fault + "chip.write(P.CTRL, 1)") if faulty else main


def test_program_is_the_example():
    code = re.search(r"```\n(\.program.*?)```", GUIDE, re.S)[1]
    assert open(os.path.join(ROOT, "examples", "ws2812.tasm")).read().endswith(code)


def test_script():
    good = run("-c", script()).strip()
    assert good == "0" * 8 + "1" * 8 + "0" * 16
    assert run("-c", script(faulty=True)).strip() == "00010000" + good[8:]


def test_image_of_any_program(tmp_path):
    cmd = re.search(r"```sh\npython3 (.*?)\n", GUIDE)[1].split()
    run(*cmd, "-o", str(tmp_path / "own.json"))
    run("board/make_image.py", "ws2812", "-o", str(tmp_path / "ws2812.json"))
    own, known = (json.load(open(tmp_path / f)) for f in ("own.json", "ws2812.json"))
    assert own == known
