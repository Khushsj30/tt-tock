`default_nettype none
// Capture unit: a small logic analyser on the input pins (docs/capture.md).
//
// It stores one 32-bit record per change of a watched pin: the time since the previous
// record, the pin levels, and a mark if a fault fired in that clock. The first record
// holds the starting levels. Capture stops when a record does not fit, so the times that
// are stored are always right.
module tock_capture #(
    parameter LOG2_DEPTH = 4
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [12:0] pins,        // synchronised pins, as the engines see them in this clock
    input  wire [ 1:0] fault_fire,  // engine 1, engine 0
    input  wire        ctrl_we,
    input  wire        mask_we,
    input  wire        pop,         // host reads CAP_PINS
    input  wire [15:0] wdata,
    output wire [15:0] ctrl_rdata,
    output wire [15:0] mask_rdata,
    output wire [15:0] dt_rdata,
    output wire [15:0] pins_rdata,
    output wire [LOG2_DEPTH:0] level,
    output wire        overflow     // a record was lost in this clock
);
  reg enable, wait_fault, started;
  reg [12:0] mask, prev;
  reg [15:0] dt;                    // clocks since the last record

  wire full = level[LOG2_DEPTH];
  wire go = enable && (started || !wait_fault || fault_fire != 0);
  wire changed = ((pins ^ prev) & mask) != 0;
  wire record = go && (!started || changed || fault_fire != 0 || dt == 16'hFFFF);

  assign overflow = record && full;

  wire [31:0] oldest;
  tock_fifo #(.WIDTH(32), .LOG2_DEPTH(LOG2_DEPTH)) u_fifo (
      .clk(clk), .rst_n(rst_n), .flush(ctrl_we && wdata[2]),
      .push(record), .wdata({started ? dt : 16'd0, fault_fire, 1'b0, pins}),
      .pop(pop), .rdata(oldest), .level(level)
  );

  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      enable     <= 0;
      wait_fault <= 0;
      started    <= 0;
      mask       <= 0;
      prev       <= 0;
      dt         <= 0;
    end else begin
      if (enable) prev <= pins;
      if (record && !full) begin
        started <= 1'b1;
        dt      <= 16'd1;
      end else if (go && !record) begin
        dt <= dt + 16'd1;
      end
      if (overflow) enable <= 0;

      // Host writes come last, so they win (isa.md 6.3).
      if (mask_we) mask <= wdata[12:0];
      if (ctrl_we) begin
        enable     <= wdata[0];
        wait_fault <= wdata[1];
        if (wdata[0]) started <= 0;
      end
    end

  wire empty = level == 0;
  wire [4:0] level5 = level;        // widened if the parameter makes the FIFO smaller
  assign ctrl_rdata = {3'b0, level5, 6'b0, wait_fault, enable};
  assign mask_rdata = {3'b0, mask};
  assign dt_rdata   = empty ? 16'd0 : oldest[31:16];
  assign pins_rdata = empty ? 16'd0 : oldest[15:0];

  wire _unused = &{wdata[15:13], 1'b0};
endmodule
