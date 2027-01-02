"""tools/freeze_report.py on a small made-up build."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import freeze_report as F  # noqa: E402

SDC = """# comment
create_clock -name clk -period 16.6670 [get_ports {clk}]
set_input_delay 3.3334 -clock [get_clocks {clk}] -add_delay [get_ports {ena}]
set_input_delay 3.3334 -clock [get_clocks {clk}] -add_delay [get_ports {ui_in[0]}]
set_clock_uncertainty 0.2500 clk
"""


@pytest.fixture
def run(tmp_path):
    for path, text in {
            "final/metrics.json": json.dumps({
                "timing__setup__ws__corner:nom_slow_1p08V_125C": 1.70449, "timing__hold__ws__corner:nom_slow_1p08V_125C": 0.5,
                "timing__setup__tns__corner:nom_slow_1p08V_125C": 0, "timing__hold__tns__corner:nom_slow_1p08V_125C": 0,
                "timing__setup__ws__corner:nom_typ_1p20V_25C": 7, "timing__setup__ws": 1.7, "design__lvs_error__count": 0}),
            "resolved.json": json.dumps({"meta": {"librelane_version": "3.1.0"}, "CLOCK_PERIOD": 16.667, "PDK": "ihp-sg13cmos5l",
                                         "LIB": "/x/versions/" + "ab" * 20 + "/y"}),
            "06-yosys-synthesis/yosys-synthesis.log": " Yosys 0.72 (git sha1 fef573, Release)",
            "final/sdc/t.sdc": SDC, "final/gds/t.gds": "gds"}.items():
        p = tmp_path / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return str(tmp_path)


def test_report(run):
    text = F.report(run)
    for line in ("| nom_slow_1p08V_125C | 1.704 | 0.5 | 0.0 | 0.0 |", "| nom_typ_1p20V_25C | 7.0 | missing | missing | missing |",
                 "| design__lvs_error__count | 0 |", "| route__drc_errors | not reported |", "| Flow (LibreLane) | 3.1.0 |",
                 "| PDK | ihp-sg13cmos5l, " + "ab" * 20 + " |", "| Yosys | Yosys 0.72 (git sha1 fef573, Release) |",
                 "| Magic | not printed in the logs: the one in the flow's image, ghcr.io/librelane/librelane |", "create_clock -name clk -period 16.6670 [get_ports {clk}]",
                 "set_input_delay 3.3334 -clock [get_clocks {clk}] -add_delay [each port]    ;# x 2"):
        assert line in text.split("\n"), line
    assert "src/tock_engine.v" in text and "t.gds" in text


def test_a_build_without_timing_is_an_error(run):
    with open(os.path.join(run, "final", "metrics.json"), "w") as f:
        f.write("{}")
    with pytest.raises(SystemExit):
        F.report(run)
