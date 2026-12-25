`default_nettype none
// One TOCK engine: a small processor that runs one 16-bit instruction per tick
// (isa.md 1 to 4).
//
// How to read this file:
//   1. The current instruction `ir` is read from the memory at `pc` and split up.
//   2. Small datapath blocks compute every possible result in parallel.
//   3. One `case` on the opcode picks the results: the *_next signals.
//   4. The clocked block stores them, only in a tick that executes (`exec`).
//
// An instruction finishes in the tick where `done` is 1. Until then it stalls: it is
// executed again in the next tick with the same pc. After it finishes, `delay` counts
// down its delay ticks, in which nothing else happens.
module tock_engine (
    input  wire        clk,
    input  wire        rst_n,
    // host register access, already decoded for this engine
    input  wire        reg_we,
    input  wire        reg_re,
    input  wire [ 4:0] reg_offset,
    input  wire        imem_we,       // the engine ignores it while running
    input  wire [ 5:0] imem_addr,
    input  wire [15:0] host_wdata,
    output reg  [15:0] reg_rdata,
    output wire [15:0] imem_rdata,
    // CTRL register
    input  wire        ctrl_we,
    input  wire        ctrl_run,
    input  wire        ctrl_restart,
    // shared with the other engine
    input  wire [15:0] pins_in,       // synchronised input space I[15:0]
    input  wire [ 7:0] flags,
    output reg  [ 7:0] flag_set,
    output reg  [ 7:0] flag_clr,
    // to the output merge and the status registers
    output reg  [15:0] pinval,
    output reg  [15:0] pindir,
    output wire [15:0] own,
    output reg         run,
    output reg         halted,
    output wire        fault_fire,    // to the capture unit
    output wire        err_illegal,
    output wire        err_rx_ovf,
    output wire        err_bad_div
);
  // Opcodes, ir[15:13]
  localparam OP_JMP = 3'd0, OP_WAIT = 3'd1, OP_IN = 3'd2, OP_OUT = 3'd3,
             OP_PUSHPULL = 3'd4, OP_MOV = 3'd5, OP_SET = 3'd6, OP_SYS = 3'd7;
  // SYS sub-codes, ir[8:6]
  localparam SYS_MEASURE = 3'd0, SYS_FLAG = 3'd1, SYS_RESYNC = 3'd2, SYS_HALT = 3'd3,
             SYS_NOP = 3'd4;

  // ---- engine state (isa.md 1.4) -------------------------------------------
  reg [5:0] pc;
  reg [15:0] x, y;
  reg [15:0] isr, osr;
  reg [4:0] isr_cnt, osr_cnt;
  reg [3:0] delay;         // delay ticks still to wait
  reg first;               // the next executed tick is the first of its instruction
  reg push_pending;        // autopush found the RX FIFO full; only the push is left to do

  // ---- configuration -------------------------------------------------------
  wire [15:0] div_int, t_lo, t_mid, t_hi, cfg_rdata;
  wire [7:0] div_frac, pat_mask, pat_match;
  wire [3:0] out_base, set_base, side_base, in_base, jmp_pin;
  wire [4:0] out_count;
  wire [2:0] set_count;
  wire [1:0] side_count;
  wire [11:0] shiftctrl;
  wire [5:0] wrap_bottom, wrap_top;

  tock_config u_config (
      .clk(clk), .rst_n(rst_n),
      .we(reg_we), .offset(reg_offset), .wdata(host_wdata), .rdata(cfg_rdata),
      .div_int(div_int), .div_frac(div_frac),
      .out_base(out_base), .out_count(out_count),
      .set_base(set_base), .set_count(set_count),
      .side_base(side_base), .side_count(side_count),
      .in_base(in_base), .jmp_pin(jmp_pin), .shiftctrl(shiftctrl),
      .wrap_bottom(wrap_bottom), .wrap_top(wrap_top), .own(own),
      .t_lo(t_lo), .t_mid(t_mid), .t_hi(t_hi),
      .pat_mask(pat_mask), .pat_match(pat_match)
  );

  wire in_right = shiftctrl[0];
  wire out_right = shiftctrl[1];
  wire autopush = shiftctrl[2];
  wire autopull = shiftctrl[3];
  wire [4:0] push_thresh = (shiftctrl[7:4] == 0) ? 5'd16 : {1'b0, shiftctrl[7:4]};
  wire [4:0] pull_thresh = (shiftctrl[11:8] == 0) ? 5'd16 : {1'b0, shiftctrl[11:8]};

  assign err_bad_div = reg_we && reg_offset == 5'h02 && host_wdata == 0;

  // ---- fetch and decode ----------------------------------------------------
  // The memory has one address port: pc uses it while running, the host while stopped.
  wire [15:0] ir;
  tock_imem u_imem (
      .clk(clk), .we(imem_we && !run), .addr(run ? pc : imem_addr),
      .wdata(host_wdata), .rdata(ir)
  );
  assign imem_rdata = run ? 16'd0 : ir;

  wire [2:0] op = ir[15:13];
  wire [2:0] field = ir[8:6];                                     // condition, source or destination
  wire [4:0] bit_count = (ir[3:0] == 0) ? 5'd16 : {1'b0, ir[3:0]};  // for IN and OUT

  // ir[12:9] holds side-set bits on top and delay bits below (isa.md 2)
  wire [3:0] delay_field = (side_count == 2'd0) ? ir[12:9] :
                           (side_count == 2'd1) ? {1'b0, ir[11:9]} : {2'b0, ir[10:9]};
  wire [1:0] side_value = (side_count == 2'd1) ? {1'b0, ir[12]} : ir[12:11];

  wire [5:0] pc_plus1 = (pc == wrap_top) ? wrap_bottom : pc + 6'd1;

  // ---- ticks ---------------------------------------------------------------
  wire tick;
  wire fault_hold, fault_flip, fault_mute, fault_stop;   // from the fault slot, below
  reg done;                              // the instruction completes in this tick
  wire ready = tick && delay == 0;       // an instruction can execute in this clock
  wire exec = ready && !fault_hold && !fault_stop;   // ... and does
  wire is_sys = op == OP_SYS;
  wire do_halt = exec && is_sys && field == SYS_HALT;
  wire do_resync = exec && is_sys && field == SYS_RESYNC;
  wire restart = ctrl_we && ctrl_restart;
  // The host write lands after the engine's update, so an engine that stops in this
  // clock counts as stopped and the write starts it again (isa.md 6.3).
  wire start = ctrl_we && ctrl_run && (!run || do_halt || fault_stop);

  tock_divider u_divider (
      .clk(clk), .rst_n(rst_n), .run(run), .start(start || restart),
      .resync_full(do_resync && !ir[5]), .resync_half(do_resync && ir[5]),
      .div_int(div_int), .div_frac(div_frac), .tick(tick)
  );

  // ---- fault slot ----------------------------------------------------------
  // hold and stop keep an instruction from executing; flip and mute change its pin writes.
  // All four are 0 unless a fault is firing.
  wire [15:0] fault_at, fault_ctl, fault_stat;
  tock_fault u_fault (
      .clk(clk), .rst_n(rst_n), .clear(restart),
      .at_we(reg_we && reg_offset == 5'h16), .ctl_we(reg_we && reg_offset == 5'h17),
      .wdata(host_wdata),
      .at_rdata(fault_at), .ctl_rdata(fault_ctl), .stat_rdata(fault_stat),
      .ready(ready), .first(first), .pc(pc), .done(done),
      .fire(fault_fire), .hold(fault_hold), .flip(fault_flip), .mute(fault_mute), .stop(fault_stop)
  );

  // ---- FIFOs ---------------------------------------------------------------
  wire [15:0] tx_word, rx_word;
  wire [2:0] tx_level, rx_level;
  wire tx_empty = tx_level == 3'd0;
  wire rx_full = rx_level == 3'd4;
  reg tx_pop, rx_push;
  reg [15:0] rx_wdata;
  wire fifo_reg = reg_offset == 5'h00;

  tock_fifo u_tx_fifo (
      .clk(clk), .rst_n(rst_n), .flush(restart),
      .push(reg_we && fifo_reg), .wdata(host_wdata),
      .pop(exec && tx_pop), .rdata(tx_word), .level(tx_level)
  );
  tock_fifo u_rx_fifo (
      .clk(clk), .rst_n(rst_n), .flush(restart),
      .push(exec && rx_push), .wdata(rx_wdata),
      .pop(reg_re && fifo_reg), .rdata(rx_word), .level(rx_level)
  );

  // ---- input pins ----------------------------------------------------------
  // Rotate right so that in_pins[0] is pin IN_BASE.
  wire [31:0] pins_rot = {pins_in, pins_in} >> in_base;
  wire [15:0] in_pins = pins_rot[15:0];

  // ---- MEASURE -------------------------------------------------------------
  wire is_measure = is_sys && field == SYS_MEASURE;
  wire measure_done;
  wire [1:0] class_now, mclass;
  wire [15:0] mcount;
  wire merr = mclass == 2'd0 || mclass == 2'd3;

  tock_measure u_measure (
      .clk(clk), .rst_n(rst_n), .clear(restart),
      .active(exec && is_measure && !push_pending), .first(first),
      .level(in_pins[{1'b0, ir[2:0]}]), .t_lo(t_lo), .t_mid(t_mid), .t_hi(t_hi),
      .complete(measure_done), .class_now(class_now), .mcount(mcount), .mclass(mclass)
  );

  // ---- shift into the ISR: IN, and MEASURE with emit -----------------------
  reg [15:0] in_data;
  always @* begin
    if (is_measure) begin
      if (ir[3]) in_data = {15'b0, class_now == (ir[5] ? 2'd1 : 2'd2)};  // emit one bit
      else in_data = {14'b0, class_now};                                 // emit the class
    end else begin
      case (field[1:0])
        2'd0: in_data = in_pins;
        2'd1: in_data = x;
        2'd2: in_data = y;
        default: in_data = 16'd0;
      endcase
    end
  end

  wire [4:0] in_count = !is_measure ? bit_count : ir[3] ? 5'd1 : 5'd2;
  wire [15:0] in_masked = in_data & ~(16'hFFFF << in_count);
  wire [15:0] isr_shifted = in_right ? (isr >> in_count) | (in_masked << (5'd16 - in_count))
                                     : (isr << in_count) | in_masked;
  wire [5:0] isr_sum = {1'b0, isr_cnt} + {1'b0, in_count};
  wire [4:0] isr_cnt_shifted = (isr_sum > 6'd16) ? 5'd16 : isr_sum[4:0];

  // ---- shift out of the OSR: OUT -------------------------------------------
  wire osr_empty = osr_cnt >= pull_thresh;
  wire autopull_now = autopull && osr_empty;       // OUT first refills the OSR, in the same tick
  wire [15:0] osr_src = autopull_now ? tx_word : osr;
  wire [4:0] osr_src_cnt = autopull_now ? 5'd0 : osr_cnt;

  wire [15:0] out_data = out_right ? osr_src & ~(16'hFFFF << bit_count)
                                   : osr_src >> (5'd16 - bit_count);
  wire [15:0] osr_shifted = out_right ? osr_src >> bit_count : osr_src << bit_count;
  wire [5:0] osr_sum = {1'b0, osr_src_cnt} + {1'b0, bit_count};
  wire [4:0] osr_cnt_shifted = (osr_sum > 6'd16) ? 5'd16 : osr_sum[4:0];

  // ---- MOV value -----------------------------------------------------------
  reg [15:0] mov_src, mov_reversed;
  integer i;
  always @* begin
    case (ir[2:0])
      3'd0: mov_src = in_pins;
      3'd1: mov_src = x;
      3'd2: mov_src = y;
      3'd3: mov_src = 16'd0;
      3'd4: mov_src = {10'b0, rx_level, tx_level};
      3'd5: mov_src = isr;
      3'd6: mov_src = osr;
      default: mov_src = mcount;
    endcase
    for (i = 0; i < 16; i = i + 1) mov_reversed[i] = mov_src[15-i];
  end
  wire [15:0] mov_data = (ir[5:4] == 2'd1) ? ~mov_src :
                         (ir[5:4] == 2'd2) ? mov_reversed : mov_src;

  // ---- output pins ---------------------------------------------------------
  // OUT, MOV and SET share one pin mapper. SET has its own base and count.
  reg write_pins, write_dirs;            // set by the case below
  wire [15:0] main_data = (op == OP_OUT) ? out_data :
                          (op == OP_MOV) ? mov_data : {11'b0, ir[4:0]};
  wire [15:0] main_we, main_bits, side_we, side_bits;

  tock_pinmap u_main_map (
      .data(main_data),
      .base((op == OP_SET) ? set_base : out_base),
      .count((op == OP_SET) ? {2'b0, set_count} : out_count),
      .pin_we(main_we), .pin_data(main_bits)
  );
  tock_pinmap u_side_map (
      .data({14'b0, side_value}), .base(side_base), .count({3'b0, side_count}),
      .pin_we(side_we), .pin_data(side_bits)
  );

  // Side-set acts in the first tick only, and wins over the main write.
  wire [15:0] val_side_we = first ? side_we : 16'd0;
  // The fault slot acts here: FLIP inverts the main data, MUTE blocks every write.
  wire [15:0] main_bits_f = main_bits ^ {16{fault_flip}};
  wire [15:0] val_we = fault_mute ? 16'd0 : (write_pins ? main_we : 16'd0) | val_side_we;
  wire [15:0] val_bits = (main_bits_f & ~val_side_we) | (side_bits & val_side_we);
  wire [15:0] dir_we = (write_dirs && !fault_mute) ? main_we : 16'd0;

  // ---- WAIT and JMP conditions ---------------------------------------------
  reg wait_input;
  always @*
    case (ir[7:6])
      2'd0: wait_input = pins_in[ir[3:0]];
      2'd1: wait_input = in_pins[ir[3:0]];
      2'd2: wait_input = flags[ir[2:0]];
      default: wait_input = (in_pins[7:0] & pat_mask) == pat_match;
    endcase

  reg jmp_taken;
  always @*
    case (field)
      3'd0: jmp_taken = 1'b1;
      3'd1: jmp_taken = x == 0;
      3'd2: jmp_taken = x != 0;
      3'd3: jmp_taken = y == 0;
      3'd4: jmp_taken = y != 0;
      3'd5: jmp_taken = x != y;
      3'd6: jmp_taken = pins_in[jmp_pin];
      default: jmp_taken = merr;
    endcase

  // ---- execute -------------------------------------------------------------
  reg illegal, rx_overflow;
  reg shift_in, want_push;
  reg push_pending_next;
  reg [5:0] pc_next;
  reg [15:0] x_next, y_next, isr_next, osr_next;
  reg [4:0] isr_cnt_next, osr_cnt_next;

  always @* begin
    // Default: a one-tick instruction that changes nothing.
    done         = 1'b1;
    illegal      = 1'b0;
    rx_overflow  = 1'b0;
    pc_next      = pc_plus1;
    x_next       = x;
    y_next       = y;
    isr_next     = isr;
    isr_cnt_next = isr_cnt;
    osr_next     = osr;
    osr_cnt_next = osr_cnt;
    tx_pop       = 1'b0;
    write_pins   = 1'b0;
    write_dirs   = 1'b0;
    flag_set     = 8'd0;
    flag_clr     = 8'd0;
    shift_in     = 1'b0;
    want_push    = 1'b0;

    if (push_pending) begin
      want_push = 1'b1;                  // the shift is done, only retry the push
    end else begin
      case (op)
        OP_JMP: begin
          if (jmp_taken) pc_next = ir[5:0];
          if (field == 3'd2) x_next = x - 16'd1;
          if (field == 3'd4) y_next = y - 16'd1;
        end

        OP_WAIT: begin
          done = wait_input == ir[8];
          if (done && ir[8] && ir[7:6] == 2'd2) flag_clr[ir[2:0]] = 1'b1;
        end

        OP_IN:
          if (field[2]) illegal = 1'b1;
          else shift_in = 1'b1;

        OP_OUT:
          if (field == 3'd7) illegal = 1'b1;
          else if (autopull_now && tx_empty) done = 1'b0;
          else begin
            tx_pop       = autopull_now;
            osr_next     = osr_shifted;
            osr_cnt_next = osr_cnt_shifted;
            case (field)
              3'd0: write_pins = 1'b1;
              3'd1: x_next = out_data;
              3'd2: y_next = out_data;
              3'd4: write_dirs = 1'b1;
              3'd5: pc_next = out_data[5:0];
              3'd6: begin
                isr_next     = out_data;
                isr_cnt_next = bit_count;
              end
              default: ;                 // NULL: the bits are dropped
            endcase
          end

        OP_PUSHPULL:                     // ir[8] = pull, ir[7] = only if full/empty, ir[6] = block
          if (!ir[8]) begin
            if (!ir[7] || isr_cnt >= push_thresh) begin
              if (rx_full && !ir[6]) begin              // noblock: the word is lost
                rx_overflow  = 1'b1;
                isr_next     = 16'd0;
                isr_cnt_next = 5'd0;
              end else want_push = 1'b1;
            end
          end else begin
            if (!ir[7] || osr_empty) begin
              if (tx_empty && ir[6]) done = 1'b0;
              else begin                                // noblock on empty copies X
                tx_pop       = !tx_empty;
                osr_next     = tx_empty ? x : tx_word;
                osr_cnt_next = 5'd0;
              end
            end
          end

        OP_MOV:
          if (field == 3'd7 || ir[5:4] == 2'd3) illegal = 1'b1;
          else
            case (field)
              3'd0: write_pins = 1'b1;
              3'd1: x_next = mov_data;
              3'd2: y_next = mov_data;
              3'd3: write_dirs = 1'b1;
              3'd4: pc_next = mov_data[5:0];
              3'd5: begin
                isr_next     = mov_data;
                isr_cnt_next = 5'd0;
              end
              default: begin
                osr_next     = mov_data;
                osr_cnt_next = 5'd0;
              end
            endcase

        OP_SET:
          case (field)
            3'd0: write_pins = 1'b1;
            3'd1: x_next = {11'b0, ir[4:0]};
            3'd2: y_next = {11'b0, ir[4:0]};
            3'd4: write_dirs = 1'b1;
            default: illegal = 1'b1;
          endcase

        default:                         // OP_SYS
          case (field)
            SYS_MEASURE:
              if (!measure_done) done = 1'b0;
              else if (ir[4:3] == 2'd3) illegal = 1'b1;
              else shift_in = ir[4:3] != 2'd0;
            SYS_FLAG:
              if (ir[5]) flag_clr[ir[2:0]] = 1'b1;
              else flag_set[ir[2:0]] = 1'b1;
            SYS_RESYNC: ;                // handled by the divider
            SYS_HALT: pc_next = pc;      // run is cleared below
            SYS_NOP: ;
            default: illegal = 1'b1;
          endcase
      endcase
    end

    if (shift_in) begin
      isr_next     = isr_shifted;
      isr_cnt_next = isr_cnt_shifted;
      want_push    = autopush && isr_cnt_shifted >= push_thresh;
    end

    // One place for every push to the RX FIFO: PUSH, autopush, and the retry of both.
    rx_wdata          = isr_next;
    rx_push           = want_push && !rx_full;
    push_pending_next = want_push && rx_full;
    if (rx_push) begin
      isr_next     = 16'd0;
      isr_cnt_next = 5'd0;
    end
    if (push_pending_next) done = 1'b0;

    // Flags are shared, so an engine that does not execute must not touch them.
    if (!exec) begin
      flag_set = 8'd0;
      flag_clr = 8'd0;
    end
  end

  assign err_illegal = exec && illegal;
  assign err_rx_ovf  = exec && rx_overflow;

  // ---- state update --------------------------------------------------------
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      pc           <= 0;
      x            <= 0;
      y            <= 0;
      isr          <= 0;
      isr_cnt      <= 0;
      osr          <= 0;
      osr_cnt      <= 5'd16;
      pinval       <= 0;
      pindir       <= 0;
      delay        <= 0;
      first        <= 1'b1;
      push_pending <= 0;
    end else if (restart) begin
      pc           <= 0;
      x            <= 0;
      y            <= 0;
      isr          <= 0;
      isr_cnt      <= 0;
      osr          <= 0;
      osr_cnt      <= 5'd16;
      pinval       <= 0;
      pindir       <= 0;
      delay        <= 0;
      first        <= 1'b1;
      push_pending <= 0;
    end else if (exec) begin
      x            <= x_next;
      y            <= y_next;
      isr          <= isr_next;
      isr_cnt      <= isr_cnt_next;
      osr          <= osr_next;
      osr_cnt      <= osr_cnt_next;
      pinval       <= (pinval & ~val_we) | (val_bits & val_we);
      pindir       <= (pindir & ~dir_we) | (main_bits_f & dir_we);
      push_pending <= push_pending_next;
      first        <= done;
      if (done) begin
        pc    <= pc_next;
        delay <= do_halt ? 4'd0 : delay_field;
      end
    end else if (tick && delay != 0) begin
      delay <= delay - 4'd1;
    end

  // run and halted: a CTRL write wins over a HALT in the same clock
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      run    <= 0;
      halted <= 0;
    end else if (ctrl_we) begin
      run <= ctrl_run;
      if (ctrl_run || ctrl_restart) halted <= 0;
      else if (do_halt) halted <= 1'b1;
    end else if (do_halt) begin
      run    <= 0;
      halted <= 1'b1;
    end else if (fault_stop) begin
      run <= 0;
    end

  // ---- host reads ----------------------------------------------------------
  always @*
    case (reg_offset)
      5'h00:   reg_rdata = (rx_level == 0) ? 16'd0 : rx_word;
      5'h01:   reg_rdata = {10'b0, rx_level, tx_level};
      5'h12:   reg_rdata = {10'b0, pc};
      5'h13:   reg_rdata = x;
      5'h14:   reg_rdata = y;
      5'h15:   reg_rdata = mcount;
      5'h16:   reg_rdata = fault_at;
      5'h17:   reg_rdata = fault_ctl;
      5'h18:   reg_rdata = fault_stat;
      default: reg_rdata = cfg_rdata;
    endcase

  wire _unused = &{pins_rot[31:16], 1'b0};

`ifdef FORMAL
  // Properties live in formal/tock_props.v; this only connects them.
  tock_props_timing u_props (
      .clk(clk), .rst_n(rst_n), .restart(restart), .tick(tick), .exec(exec), .done(done),
      .first(first), .push_pending(push_pending), .ir(ir), .dly_field(delay_field),
      .is_halt(do_halt), .pc(pc), .delay_cnt(delay), .x(x), .y(y), .isr(isr), .osr(osr),
      .pinval(pinval), .pindir(pindir),
      .main_pin_we(write_pins ? main_we : 16'd0)
  );
`endif
endmodule
