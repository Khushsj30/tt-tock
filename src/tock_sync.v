`default_nettype none
// Two-flop synchroniser for WIDTH unrelated input pins.
// The first flop may go metastable; the second gives it one clock to settle.
// Each bit is independent: do not use this for a multi-bit bus that must stay coherent.
module tock_sync #(
    parameter WIDTH = 1,
    parameter [WIDTH-1:0] RESET_VALUE = 0
) (
    input  wire             clk,
    input  wire             rst_n,
    input  wire [WIDTH-1:0] async_in,
    output reg  [WIDTH-1:0] sync_out
);
  reg [WIDTH-1:0] meta;

  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      meta     <= RESET_VALUE;
      sync_out <= RESET_VALUE;
    end else begin
      meta     <= async_in;
      sync_out <= meta;
    end
endmodule
