`default_nettype none
// Pulse Classifier, the datapath of the MEASURE instruction (isa.md 4).
//
// Counts the ticks for which a pin keeps the level it had in the first tick, then
// sorts the width into four classes with three host-set thresholds.
module tock_measure (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        clear,      // engine restart
    input  wire        active,     // MEASURE executes in this tick
    input  wire        first,      // ... and this is its first tick
    input  wire        level,      // the measured pin
    input  wire [15:0] t_lo,
    input  wire [15:0] t_mid,
    input  wire [15:0] t_hi,
    output wire        complete,   // the width is final in this tick
    output wire [ 1:0] class_now,  // class of that width, valid with complete
    output reg  [15:0] mcount,     // width of the last finished MEASURE
    output reg  [ 1:0] mclass      // class of the last finished MEASURE
);
  // width is 0 in the first tick and grows by 1 per stalled tick. It cannot wrap:
  // at 0xFFFF the timeout compare is true for every t_hi.
  reg [15:0] width;
  reg start_level;

  wire edge_seen = !first && level != start_level;
  wire timeout = width >= t_hi;

  assign complete = edge_seen || timeout;
  assign class_now = timeout       ? 2'd3 :
                     width < t_lo  ? 2'd0 :
                     width < t_mid ? 2'd1 : 2'd2;

  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      width       <= 0;
      start_level <= 0;
      mcount      <= 0;
      mclass      <= 0;
    end else if (clear) begin
      width       <= 0;
      start_level <= 0;
      mcount      <= 0;
      mclass      <= 0;
    end else if (active) begin
      if (first) start_level <= level;
      if (complete) begin
        width  <= 0;
        mcount <= width;
        mclass <= class_now;
      end else begin
        width <= width + 16'd1;
      end
    end
endmodule
