`default_nettype none
// Fractional clock divider (isa.md 1.5).
//
// tick is high for one clock every div_int + div_frac/256 clocks on average.
// acc collects the fraction; each time it overflows, one period is a clock longer.
module tock_divider (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        run,
    input  wire        start,        // engine starts or restarts: first tick is the next running clock
    input  wire        resync_full,  // RESYNC: next tick in div_int clocks
    input  wire        resync_half,  // RESYNC: next tick in div_int/2 clocks
    input  wire [15:0] div_int,      // never 0, see tock_config
    input  wire [ 7:0] div_frac,
    output wire        tick
);
  reg [15:0] cnt;
  reg [7:0] acc;

  assign tick = run && cnt == 0;

  wire [8:0] acc_sum = {1'b0, acc} + {1'b0, div_frac};
  wire [15:0] half = (div_int[15:1] == 0) ? 16'd1 : {1'b0, div_int[15:1]};

  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      cnt <= 0;
      acc <= 0;
    end else if (start) begin
      cnt <= 0;
      acc <= 0;
    end else if (resync_full || resync_half) begin
      cnt <= (resync_half ? half : div_int) - 16'd1;
      acc <= 0;
    end else if (tick) begin
      cnt <= div_int - 16'd1 + {15'b0, acc_sum[8]};
      acc <= acc_sum[7:0];
    end else if (run) begin
      cnt <= cnt - 16'd1;
    end
endmodule
