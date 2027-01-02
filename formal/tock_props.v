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

// (b) FIFO: no overflow, no underflow, exact level, and data order, for any size.
module tock_props_fifo #(
    parameter WIDTH = 16,
    parameter LOG2_DEPTH = 2,
    parameter DEPTH = 1 << LOG2_DEPTH
) (
    input wire                   clk,
    input wire                   rst_n,
    input wire                   flush,
    input wire                   ask_push, ask_pop,
    input wire                   push, pop,   // accepted by the FIFO
    input wire [      WIDTH-1:0] wdata, rdata,
    input wire [   LOG2_DEPTH:0] level,
    input wire [ LOG2_DEPTH-1:0] wr_ptr, rd_ptr,
    input wire [WIDTH*DEPTH-1:0] mem          // the storage, word 0 in the lowest bits
);
  reg past_ok = 0;
  always @(posedge clk) past_ok <= rst_n;
  initial assume (!rst_n);

  always @(posedge clk) if (rst_n) begin
    a_range: assert (level <= DEPTH);
    // Refused only when full, or empty.
    a_push: assert (push == (ask_push && level < DEPTH));
    a_pop: assert (pop == (ask_pop && level > 0));
    if (past_ok)
      a_count: assert (level == ($past(flush) ? 0 : $past(level) + $past(push) - $past(pop)));
    a_ptrs: assert (level[LOG2_DEPTH-1:0] == wr_ptr - rd_ptr);
  end

  // Data order: a reference queue, written as a plain shift register (oldest word in the lowest bits).
  reg [WIDTH*DEPTH-1:0] queue;
  wire [LOG2_DEPTH:0] slot = level - pop;     // where a push lands after a pop in the same clock
  always @(posedge clk) begin
    if (pop) queue <= queue >> WIDTH;
    if (push) queue[slot*WIDTH +: WIDTH] <= wdata;
  end
  always @(posedge clk) if (rst_n && level > 0) a_oldest: assert (rdata == queue[WIDTH-1:0]);
  // Every stored word equals its place in the queue. Needed for the induction step.
  genvar i;
  generate for (i = 0; i < DEPTH; i = i + 1) begin : g_word
    wire [LOG2_DEPTH-1:0] place = rd_ptr + i;
    always @(posedge clk) if (rst_n && level > i)
      assert (mem[place*WIDTH +: WIDTH] == queue[i*WIDTH +: WIDTH]);
  end endgenerate
endmodule

// (d) fault slot: which instruction it hits, for how long, and no effect otherwise (isa.md 4b).
// The "host_" and "n_" registers follow the host's writes and count ticks on their own.
module tock_props_fault (
    input wire        clk,
    input wire        rst_n,
    input wire        clear,       // engine restart
    input wire        at_we,       // host writes FAULT_AT
    input wire        ctl_we,      // host writes FAULT_CTL
    input wire [15:0] wdata,
    input wire        ready,       // the engine could execute in this tick
    input wire        first,       // ... for the first time in this instruction
    input wire [ 5:0] pc,
    input wire        done,
    input wire        fire, hold, flip, mute, stop,
    input wire [ 5:0] at_pc,       // the slot's own registers: only to connect them to the counts here
    input wire [ 7:0] skip, arg,
    input wire [ 1:0] kind,
    input wire        armed, holding, active
);
  initial assume (!rst_n);

  reg [5:0] host_pc;
  reg [7:0] host_skip, host_arg;
  reg [1:0] host_kind;
  reg host_armed;                  // armed by the host and not fired since
  reg [7:0] n_passed;              // times the chosen instruction began since FAULT_AT was written
  reg [7:0] n_held;                // ticks that LATE held so far
  reg late;                        // a LATE has fired and has ticks left
  reg waiting;                     // FLIP or MUTE has fired and its instruction is not complete

  wire chosen_begins = ready && first && host_armed && !late && pc == host_pc;
  wire must_fire = chosen_begins && n_passed == host_skip;
  wire late_now = must_fire ? (host_kind == 2'd0 && host_arg != 0) : late;

  always @(posedge clk)
    if (!rst_n || clear) begin
      {host_pc, host_skip, host_arg, host_kind, host_armed, n_passed, n_held, late, waiting} <= 0;
    end else begin
      if (chosen_begins && !must_fire) n_passed <= n_passed + 8'd1;
      if (must_fire) host_armed <= 0;
      if (ready && late_now) begin
        n_held <= n_held + 8'd1;
        late   <= n_held + 8'd1 != host_arg;
      end
      if (ready && (waiting || must_fire && (host_kind == 2'd1 || host_kind == 2'd2))) waiting <= !done;
      if (at_we) {host_skip, host_pc, n_passed} <= {wdata[15:8], wdata[5:0], 8'd0};
      if (ctl_we) {host_arg, host_armed, host_kind, n_held, late, waiting} <= {wdata[15:8], wdata[7], wdata[1:0], 10'd0};
    end

  always @(posedge clk) if (rst_n) begin
    // It fires exactly when the chosen instruction begins for the (SKIP + 1)th time, once per arming.
    a_fires: assert (fire == must_fire);
    // LATE holds the engine for exactly ARG ticks, this one included.
    a_late: assert (hold == (ready && late_now));
    // STOP acts in that tick only. FLIP and MUTE act from that tick until the instruction completes.
    a_stop: assert (stop == (must_fire && host_kind == 2'd3));
    a_flip: assert (flip == ((must_fire || waiting) && host_kind == 2'd1));
    a_mute: assert (mute == ((must_fire || waiting) && host_kind == 2'd2));
    // The slot's registers agree with the counts. Needed for the induction step.
    a_regs: assert ({at_pc, kind, armed, active} == {host_pc, host_kind, host_armed, waiting});
    a_skip: assert (skip == host_skip - n_passed && n_passed <= host_skip);
    a_arg: assert ((holding == late) && (n_held == 0 ? !late : arg == host_arg - n_held && n_held <= host_arg));
    if (host_armed) a_fresh: assert (n_held == 0 && !late && !waiting);
    if (waiting) a_waiting_kind: assert (host_kind == 2'd1 || host_kind == 2'd2);
    if (late) a_late_left: assert (n_held < host_arg && host_kind == 2'd0);
    if (n_held == 0) a_arg_idle: assert (arg == host_arg);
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
