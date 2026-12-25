`default_nettype none
// Formal properties (verification-plan.md layer 7). The RTL instantiates these modules
// inside `ifdef FORMAL and only connects signals; every claim is written here.
// All inputs of the module under proof are left free: any program, configuration, pin
// activity and host access, in any clock.

// (a) timing contract, isa.md 1.6: one instance per engine.
module tock_props_timing (
    input wire        clk,
    input wire        rst_n,
    input wire        restart,
    input wire        tick,        // divider enable, already gated by RUN
    input wire        exec,        // an instruction executes in this tick
    input wire        done,        // ... and completes
    input wire        first,       // this is the instruction's first executed tick
    input wire        push_pending,// ... which already shifted and waits for the RX FIFO
    input wire [15:0] ir,
    input wire [ 3:0] dly_field,   // delay of the current instruction, side-set bits removed
    input wire        is_halt,
    input wire [ 5:0] pc,
    input wire [ 3:0] delay_cnt,
    input wire [15:0] x, y, isr, osr, pinval, pindir,
    input wire [15:0] main_pin_we  // pins the main operation writes
);
  reg past_ok = 0;
  always @(posedge clk) past_ok <= rst_n;
  initial assume (!rst_n);

  wire [2:0] op = ir[15:13];
  wire can_stall = op == 3'd1 || op == 3'd2 || op == 3'd3 || op == 3'd4 ||
                   (op == 3'd7 && ir[8:6] == 3'd0);

  always @(posedge clk) if (past_ok && rst_n && !$past(restart)) begin
    // Rule 4: only ticks advance state, and a fault hold or stop advances nothing.
    if (!$past(tick) || ($past(delay_cnt) == 0 && !$past(exec)))
      a_frozen: assert ({pc, delay_cnt, x, y, isr, osr, pinval, pindir} ==
                        $past({pc, delay_cnt, x, y, isr, osr, pinval, pindir}));
    // A delay tick counts down and does nothing else.
    if ($past(tick && delay_cnt != 0)) begin
      a_count: assert (delay_cnt == $past(delay_cnt) - 4'd1);
      a_delay_quiet: assert ({pc, x, y, isr, osr, pinval, pindir} ==
                             $past({pc, x, y, isr, osr, pinval, pindir}));
    end
    // Rules 1 and 2: completion loads exactly the delay; a stall does not move on.
    if ($past(exec && done))
      a_load: assert (delay_cnt == ($past(is_halt) ? 4'd0 : $past(dly_field)));
    if ($past(exec && !done))
      a_stall: assert (pc == $past(pc) && delay_cnt == 0);
    // Rule 3: after the first tick a side-set pin is not driven again by the side-set.
    if ($past(exec && !first))
      a_side_once: assert (((pinval ^ $past(pinval)) & ~$past(main_pin_we)) == 0);
  end

  always @(posedge clk) if (rst_n) begin
    // No instruction starts or executes during a delay.
    if (exec) a_exec: assert (tick && delay_cnt == 0);
    // Rule 1: the instructions that cannot stall complete in their first tick.
    if (push_pending) a_pending: assert (!first);
    if (exec && first && !can_stall) a_no_stall: assert (done);
  end
endmodule

// (b) FIFO: no overflow, no underflow, exact level, and data order.
module tock_props_fifo (
    input wire        clk,
    input wire        rst_n,
    input wire        flush,
    input wire        push,        // accepted push
    input wire        pop,         // accepted pop
    input wire [15:0] wdata,
    input wire [ 2:0] level,
    input wire [ 1:0] wr_ptr, rd_ptr,
    input wire [15:0] m0, m1, m2, m3   // the storage
);
  reg past_ok = 0;
  always @(posedge clk) past_ok <= rst_n;
  initial assume (!rst_n);

  always @(posedge clk) if (rst_n) begin
    a_range: assert (level <= 4);
    if (push) a_no_overflow: assert (level < 4);
    if (pop) a_no_underflow: assert (level > 0);
    if (past_ok)
      a_count: assert (level == ($past(flush) ? 3'd0 : $past(level) + $past(push) - $past(pop)));
  end

  // Data order: a reference queue, written as a plain shift register (oldest word in q0).
  reg [15:0] q0, q1, q2, q3;
  wire [2:0] slot = level - {2'b0, pop};   // where a push lands after a pop in the same clock
  always @(posedge clk) begin
    if (pop) begin q0 <= q1; q1 <= q2; q2 <= q3; end
    if (push) case (slot[1:0])
      2'd0: q0 <= wdata;
      2'd1: q1 <= wdata;
      2'd2: q2 <= wdata;
      2'd3: q3 <= wdata;
    endcase
  end
  // Every stored word equals its place in the queue, so the head (what a pop returns) does.
  wire [63:0] mem = {m3, m2, m1, m0};
  wire [1:0] p1 = rd_ptr + 2'd1, p2 = rd_ptr + 2'd2, p3 = rd_ptr + 2'd3;
  always @(posedge clk) if (rst_n) begin
    a_ptrs: assert (level[1:0] == wr_ptr - rd_ptr);
    if (level > 0) a_data0: assert (mem[rd_ptr*16 +: 16] == q0);
    if (level > 1) a_data1: assert (mem[p1*16 +: 16] == q1);
    if (level > 2) a_data2: assert (mem[p2*16 +: 16] == q2);
    if (level > 3) a_data3: assert (mem[p3*16 +: 16] == q3);
  end
endmodule

// (d) fault slot: no effect unless armed or in progress, and one firing per arming.
module tock_props_fault (
    input wire clk,
    input wire rst_n,
    input wire rearm,              // host writes FAULT_CTL
    input wire armed,
    input wire idle,               // no LATE, FLIP or MUTE in progress
    input wire fire,
    input wire any_effect          // hold, flip, mute or stop
);
  reg past_ok = 0, fired_since_arm = 0;
  initial assume (!rst_n);
  always @(posedge clk) begin
    past_ok <= rst_n;
    fired_since_arm <= rst_n && !rearm && (fired_since_arm || fire);
  end
  always @(posedge clk) if (rst_n) begin
    if (!armed && idle) a_disarmed: assert (!any_effect);
    if (fire) a_once: assert (!fired_since_arm);
    if (past_ok && fired_since_arm) a_stays_off: assert (!armed);
  end
endmodule

// (c) pins released: one instance at chip level.
module tock_props_pins (
    input wire       clk,
    input wire       rst_n,
    input wire [1:0] running,
    input wire [7:0] own0, own1,   // OWN[7:0] of each engine
    input wire [7:0] dir0, dir1,   // PINDIR[7:0] of each engine
    input wire [7:0] uio_oe
);
  reg past_ok = 0, ever_ran = 0;
  always @(posedge clk) begin
    past_ok <= rst_n;
    ever_ran <= rst_n && (ever_ran || running != 0);
  end
  initial assume (!rst_n);

  always @(posedge clk) if (rst_n) begin
    // Nothing is driven until an engine has run since reset.
    if (!ever_ran) a_reset_released: assert (uio_oe == 0);
    if (!ever_ran && running == 0) a_dir_reset: assert (dir0 == 0 && dir1 == 0);
    // A pin nobody owned is never driven (one output register stage).
    if (past_ok) a_unowned_released: assert ((uio_oe & ~$past(own0 | own1)) == 0);
  end
endmodule
