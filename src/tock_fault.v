`default_nettype none
// Fault slot: breaks one chosen execution of one chosen instruction in one known way,
// without changing the program. The host picks the instruction (pc), how many of its
// executions to let through first (skip), and the kind of fault:
//
//   LATE  hold the instruction for arg ticks before it begins
//   FLIP  invert the data of its main pin write (not side-set)
//   MUTE  drop all its pin writes, side-set included
//   STOP  stop the engine before the instruction does anything
//
// The slot fires once and disarms itself. While it is disarmed and idle all four
// outputs are 0 and the engine behaves as if this module were not there.
module tock_fault (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        clear,         // engine restart
    input  wire        at_we,         // host writes FAULT_AT
    input  wire        ctl_we,        // host writes FAULT_CTL
    input  wire [15:0] wdata,
    output wire [15:0] at_rdata,
    output wire [15:0] ctl_rdata,
    output wire [15:0] stat_rdata,
    input  wire        ready,         // the engine could execute an instruction in this tick
    input  wire        first,         // ... and it would be that instruction's first tick
    input  wire [ 5:0] pc,
    input  wire        done,          // the instruction completes if it executes in this tick
    output wire        fire,          // a fault begins in this tick
    output wire        hold,          // LATE: do not execute in this tick
    output wire        flip,
    output wire        mute,
    output wire        stop
);
  localparam LATE = 2'd0, FLIP = 2'd1, MUTE = 2'd2, STOP = 2'd3;

  reg [5:0] at_pc;
  reg [7:0] skip, arg;                // both count down in place
  reg [1:0] kind;
  reg armed, fired;
  reg holding;                        // LATE in progress
  reg active;                         // FLIP or MUTE waits for its instruction to complete

  wire opportunity = ready && first && armed && !holding && pc == at_pc;
  assign fire = opportunity && skip == 0;

  assign hold = (fire && kind == LATE && arg != 0) || (ready && holding);
  assign stop = fire && kind == STOP;
  assign flip = (fire || active) && kind == FLIP;
  assign mute = (fire || active) && kind == MUTE;

  assign at_rdata   = {skip, 2'b0, at_pc};
  assign ctl_rdata  = {arg, armed, 5'b0, kind};
  assign stat_rdata = {14'b0, fired, armed};

  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      at_pc   <= 0;
      skip    <= 0;
      arg     <= 0;
      kind    <= LATE;
      armed   <= 0;
      fired   <= 0;
      holding <= 0;
      active  <= 0;
    end else if (clear) begin
      at_pc   <= 0;
      skip    <= 0;
      arg     <= 0;
      kind    <= LATE;
      armed   <= 0;
      fired   <= 0;
      holding <= 0;
      active  <= 0;
    end else begin
      if (opportunity && !fire) skip <= skip - 8'd1;
      if (fire) begin
        armed <= 0;
        fired <= 1'b1;
      end
      if (hold) begin
        arg     <= arg - 8'd1;
        holding <= arg != 8'd1;
      end
      if (ready && (flip || mute)) active <= !done;

      // Host writes come last, so they win (isa.md 6.3).
      if (at_we) begin
        at_pc <= wdata[5:0];
        skip  <= wdata[15:8];
      end
      if (ctl_we) begin
        kind    <= wdata[1:0];
        armed   <= wdata[7];
        arg     <= wdata[15:8];
        fired   <= 0;
        holding <= 0;
        active  <= 0;
      end
    end

  wire _unused = &{wdata[6], 1'b0};

`ifdef FORMAL
  tock_props_fault u_props (
      .clk(clk), .rst_n(rst_n), .clear(clear), .at_we(at_we), .ctl_we(ctl_we), .wdata(wdata),
      .ready(ready), .first(first), .pc(pc), .done(done),
      .fire(fire), .hold(hold), .flip(flip), .mute(mute), .stop(stop),
      .at_pc(at_pc), .skip(skip), .arg(arg), .kind(kind),
      .armed(armed), .holding(holding), .active(active)
  );
`endif
endmodule
