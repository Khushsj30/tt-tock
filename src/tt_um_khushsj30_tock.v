/*
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none
// TOCK top level: pins, host register map, two engines, output merge.
// The register map and every bit position come from docs/isa.md section 6.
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
  // ---- reset ---------------------------------------------------------------
  // Reset starts at once but ends in step with clk, so all flops leave it in the same clock.
  wire rst_sync_n;
  tock_sync #(.WIDTH(1)) u_rst_sync (
      .clk(clk), .rst_n(rst_n), .async_in(1'b1), .sync_out(rst_sync_n)
  );

  // ---- input pins ----------------------------------------------------------
  wire sck, mosi, csn;
  wire [12:0] pins;
  tock_sync #(.WIDTH(3), .RESET_VALUE(3'b100)) u_host_sync (
      .clk(clk), .rst_n(rst_sync_n), .async_in({ui_in[2], ui_in[1], ui_in[0]}),
      .sync_out({csn, mosi, sck})
  );
  tock_sync #(.WIDTH(13)) u_pin_sync (
      .clk(clk), .rst_n(rst_sync_n), .async_in({ui_in[7:3], uio_in}), .sync_out(pins)
  );
  wire [15:0] pins_in = {3'b0, pins};     // input space I[15:0]

  // ---- host port and address decode ----------------------------------------
  wire access, is_write, miso;
  wire [7:0] addr;
  wire [15:0] wdata;
  reg [15:0] rdata;
  tock_spi u_spi (
      .clk(clk), .rst_n(rst_sync_n), .sck(sck), .mosi(mosi), .csn(csn), .miso(miso),
      .access(access), .is_write(is_write), .addr(addr), .wdata(wdata), .rdata(rdata)
  );

  wire we = access && is_write;
  wire re = access && !is_write;
  wire sel_e0 = addr[7:5] == 3'b001;      // 0x20-0x3F
  wire sel_e1 = addr[7:5] == 3'b010;      // 0x40-0x5F
  wire sel_im0 = addr[7:6] == 2'b10;      // 0x80-0xBF
  wire sel_im1 = addr[7:6] == 2'b11;      // 0xC0-0xFF
  wire ctrl_we = we && addr == 8'h00;
  wire err_we = we && addr == 8'h02;
  wire flags_we = we && addr == 8'h03;

  // ---- engines -------------------------------------------------------------
  reg [7:0] flags;
  reg [6:0] err;
  wire [7:0] set0, set1, clr0, clr1;
  wire [15:0] val0, val1, dir0, dir1, own0, own1;
  wire [15:0] regs0, regs1, imem0, imem1;
  wire run0, run1, halted0, halted1;
  wire fire0, fire1;
  wire illegal0, illegal1, ovf0, ovf1, bad_div0, bad_div1;

  tock_engine u_e0 (
      .clk(clk), .rst_n(rst_sync_n),
      .reg_we(we && sel_e0), .reg_re(re && sel_e0), .reg_offset(addr[4:0]),
      .imem_we(we && sel_im0), .imem_addr(addr[5:0]), .host_wdata(wdata),
      .reg_rdata(regs0), .imem_rdata(imem0),
      .ctrl_we(ctrl_we), .ctrl_run(wdata[0]), .ctrl_restart(wdata[2]),
      .pins_in(pins_in), .flags(flags), .flag_set(set0), .flag_clr(clr0),
      .pinval(val0), .pindir(dir0), .own(own0), .run(run0), .halted(halted0),
      .fault_fire(fire0),
      .err_illegal(illegal0), .err_rx_ovf(ovf0), .err_bad_div(bad_div0)
  );
  tock_engine u_e1 (
      .clk(clk), .rst_n(rst_sync_n),
      .reg_we(we && sel_e1), .reg_re(re && sel_e1), .reg_offset(addr[4:0]),
      .imem_we(we && sel_im1), .imem_addr(addr[5:0]), .host_wdata(wdata),
      .reg_rdata(regs1), .imem_rdata(imem1),
      .ctrl_we(ctrl_we), .ctrl_run(wdata[1]), .ctrl_restart(wdata[3]),
      .pins_in(pins_in), .flags(flags), .flag_set(set1), .flag_clr(clr1),
      .pinval(val1), .pindir(dir1), .own(own1), .run(run1), .halted(halted1),
      .fault_fire(fire1),
      .err_illegal(illegal1), .err_rx_ovf(ovf1), .err_bad_div(bad_div1)
  );

  // ---- capture unit --------------------------------------------------------
  wire [15:0] cap_ctrl, cap_mask, cap_dt, cap_pins;
  wire [4:0] cap_level;
  wire cap_ovf;
  tock_capture #(.LOG2_DEPTH(4)) u_capture (
      .clk(clk), .rst_n(rst_sync_n), .pins(pins), .fault_fire({fire1, fire0}),
      .ctrl_we(we && addr == 8'h08), .mask_we(we && addr == 8'h09),
      .pop(re && addr == 8'h0B), .wdata(wdata),
      .ctrl_rdata(cap_ctrl), .mask_rdata(cap_mask), .dt_rdata(cap_dt), .pins_rdata(cap_pins),
      .level(cap_level), .overflow(cap_ovf)
  );

  // ---- shared flags and sticky errors --------------------------------------
  // An IMEM write to a running engine is ignored by the engine and reported here.
  wire imem_busy = we && ((sel_im0 && run0) || (sel_im1 && run1));
  wire [6:0] err_new = {cap_ovf, imem_busy, bad_div0 || bad_div1, ovf1, ovf0, illegal1, illegal0};

  always @(posedge clk or negedge rst_sync_n)
    if (!rst_sync_n) begin
      flags <= 0;
      err   <= 0;
    end else begin
      // Set wins over clear, a host write wins over both.
      flags <= flags_we ? wdata[7:0] : (flags & ~(clr0 | clr1)) | set0 | set1;
      // Writing 1 clears a bit, but an error raised in the same clock stays.
      err   <= (err & ~(err_we ? wdata[6:0] : 7'd0)) | err_new;
    end

  // ---- host read mux -------------------------------------------------------
  always @*
    if (sel_im0) rdata = imem0;
    else if (sel_im1) rdata = imem1;
    else if (sel_e0) rdata = regs0;
    else if (sel_e1) rdata = regs1;
    else
      case (addr)
        8'h01:   rdata = {8'b0, cap_level[4:2], |(own0 & own1), halted1, halted0, run1, run0};
        8'h02:   rdata = {9'b0, err};
        8'h03:   rdata = {8'b0, flags};
        8'h04:   rdata = 16'h70C0;
        8'h08:   rdata = cap_ctrl;
        8'h09:   rdata = cap_mask;
        8'h0A:   rdata = cap_dt;
        8'h0B:   rdata = cap_pins;
        default: rdata = 16'd0;
      endcase

  // ---- output merge (isa.md 1.3) -------------------------------------------
  // Per pin: engine 1 if it owns the pin, else engine 0 if it does, else released.
  wire [15:0] merged_val = (own1 & val1) | (~own1 & own0 & val0);
  wire [15:0] merged_dir = (own1 & dir1) | (~own1 & own0 & dir0);

  // One output register, so pins never glitch and the latency is constant.
  reg [14:0] out_val;
  reg [7:0] out_dir;
  always @(posedge clk or negedge rst_sync_n)
    if (!rst_sync_n) begin
      out_val <= 0;
      out_dir <= 0;
    end else begin
      out_val <= merged_val[14:0];
      out_dir <= merged_dir[7:0];
    end

  assign uio_out = out_val[7:0];
  assign uio_oe  = out_dir;
  assign uo_out  = {miso, out_val[14:8]};

  wire _unused = &{ena, cap_level[1:0], merged_val[15], merged_dir[15:8], 1'b0};

`ifdef FORMAL
  tock_props_pins u_props (
      .clk(clk), .rst_n(rst_sync_n), .running({run1, run0}), .own0(own0[7:0]), .own1(own1[7:0]),
      .dir0(dir0[7:0]), .dir1(dir1[7:0]), .uio_oe(uio_oe)
  );
`endif
endmodule
