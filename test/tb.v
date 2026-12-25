`default_nettype none
`timescale 1ns / 1ps

// Template testbench plus tap_state: the engine state the lockstep test compares.
// The hierarchy names live in taps.vh, nowhere else.
module tb ();

`ifndef NO_WAVES
  initial begin
    $dumpfile("tb.fst");
    $dumpvars(0, tb);
    #1;
  end
`endif

  reg clk;
  reg rst_n;
  reg ena;
  reg [7:0] ui_in;
  reg [7:0] uio_in;
  wire [7:0] uo_out;
  wire [7:0] uio_out;
  wire [7:0] uio_oe;

  tt_um_khushsj30_tock user_project (
      .ui_in  (ui_in),
      .uo_out (uo_out),
      .uio_in (uio_in),
      .uio_out(uio_out),
      .uio_oe (uio_oe),
      .ena    (ena),
      .clk    (clk),
      .rst_n  (rst_n)
  );

  // +record=FILE: one line per clk with every pin, for replay_main.cpp and sigrok_check.py.
  // Taken at the rising edge, before any flop changes: exactly what the flops sample.
  reg [8*200-1:0] record_name;
  integer record_file = 0;
  initial if ($value$plusargs("record=%s", record_name)) record_file = $fopen(record_name, "w");
  always @(posedge clk)
    if (record_file != 0 && rst_n !== 1'bx)
      $fwrite(record_file, "%h\n", {7'b0, rst_n, ui_in, uio_in, uo_out, uio_out, uio_oe});

`ifdef MOCK
`include "mock/taps.vh"
`elsif GL_TEST
`else
`include "taps.vh"
`endif

endmodule
