`default_nettype none
// Bench self-test only. This is NOT the design: every output is a register that
// iss_dut.py writes from Python. It lets the cocotb bench run before the RTL exists.
module tt_um_khushsj30_tock (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);
  reg [7:0] uo = 0, uio = 0, oe = 0;
  reg [511:0] state = 0;
  assign uo_out  = uo;
  assign uio_out = uio;
  assign uio_oe  = oe;
endmodule
