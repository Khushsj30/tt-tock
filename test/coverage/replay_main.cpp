// Replays pin recordings (tb.v, +record=FILE) through the RTL compiled by Verilator.
// Every output is compared with the recording, so this is also a check by a second simulator.
// Usage: replay COVERAGE_FILE RECORDING...
#include <cstdio>
#include <verilated.h>
#include <verilated_cov.h>
#include "Vtt_um_khushsj30_tock.h"

int main(int argc, char** argv) {
    Vtt_um_khushsj30_tock dut;
    unsigned long long clocks = 0, wrong = 0;
    for (int f = 2; f < argc; f++) {
        FILE* in = fopen(argv[f], "r");
        if (!in) { printf("cannot open %s\n", argv[f]); return 2; }
        char row[64];
        bool in_step = false;  // compare only after the first reset of each recording
        while (fgets(row, sizeof row, in)) {
            unsigned rst, ui, uio, uo, uio_out, uio_oe;
            bool known = sscanf(row, "%2x%2x%2x%2x%2x%2x", &rst, &ui, &uio, &uo, &uio_out, &uio_oe) == 6;
            if (!known) { if (in_step) { wrong++; } continue; }   // x in a pin value
            dut.ena = 1;
            dut.rst_n = rst & 1;
            dut.ui_in = ui;
            dut.uio_in = uio;
            dut.clk = 0;
            dut.eval();
            if (!(rst & 1)) in_step = true;
            if (in_step) {
                clocks++;
                if (dut.uo_out != uo || dut.uio_out != uio_out || dut.uio_oe != uio_oe) {
                    if (wrong++ < 5) printf("%s clk %llu: pins differ\n", argv[f], clocks);
                }
            }
            dut.clk = 1;
            dut.eval();
        }
        fclose(in);
    }
    VerilatedCov::write(argv[1]);
    printf("replayed %llu clks from %d recordings, %llu differ\n", clocks, argc - 2, wrong);
    return wrong != 0;
}
