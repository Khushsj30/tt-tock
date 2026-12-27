"""tools/layout_map.py on a small hand-written DEF."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import layout_map as L  # noqa: E402

DEF = r"""VERSION 5.8 ;
UNITS DISTANCE MICRONS 1000 ;
DIEAREA ( 0 0 ) ( 120000 48000 ) ;
COMPONENTS 5 ;
    - _1_ sg13cmos5l_dfrbpq_1 + PLACED ( 1000 2000 ) N ;
    - _2_ sg13cmos5l_dfrbpq_1 + PLACED ( 60000 2000 ) FS ;
    - _3_ sg13cmos5l_nand2_1 + PLACED ( 30000 30000 ) N ;
    - _4_ sg13cmos5l_dfrbpq_2 + SOURCE TIMING + PLACED ( 100000 30000 ) N ;
    - FILLER_0_1 sg13cmos5l_decap_8 + SOURCE DIST + PLACED ( 80000 2000 ) N ;
END COMPONENTS
PINS 1 ;
    - clk + NET clk + DIRECTION INPUT ;
END PINS
NETS 4 ;
    - u_e0.u_imem.mem\[3\]\[5\] ( _1_ Q ) ( _3_ A ) + USE SIGNAL
      + ROUTED Metal2 ( 1 2 ) ( 3 4 ) ;
    - u_e1.x\[0\] ( _3_ B )
      ( _2_ Q ) + USE SIGNAL ;
    - _99_ ( _4_ Q ) + USE SIGNAL ;
    - clk ( PIN clk ) ( _1_ CLK ) ( _2_ CLK ) + USE CLOCK ;
END NETS
"""


def test_blocks_and_places():
    w, h, comps, nets = L.read_def(DEF)
    assert (w, h) == (120, 48) and comps["_2_"] == ("sg13cmos5l_dfrbpq_1", 60, 2)
    assert nets == {"_1_": "u_e0.u_imem.mem[3][5]", "_2_": "u_e1.x[0]", "_4_": "_99_"}
    svg, text, n = L.draw(w, h, comps, nets)
    assert n == {"A": 1, "G": 1, "?": 1, ".": 1}               # the filler is not counted
    assert text.split("\n")[1:] == ["  .     ?  ", "A    G     "]
    assert svg.count("<rect") == 2 + 4 + len(L.BLOCKS)
