`default_nettype none
// Configuration registers of one engine (isa.md 5). The host writes them; every
// register can be read back. Out-of-range values are clamped when written, so the
// rest of the engine never has to handle them.
module tock_config (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        we,
    input  wire [ 4:0] offset,
    input  wire [15:0] wdata,
    output reg  [15:0] rdata,        // 0 for offsets that are not config registers
    output reg  [15:0] div_int,
    output reg  [ 7:0] div_frac,
    output reg  [ 3:0] out_base,
    output reg  [ 4:0] out_count,
    output reg  [ 3:0] set_base,
    output reg  [ 2:0] set_count,
    output reg  [ 3:0] side_base,
    output reg  [ 1:0] side_count,
    output reg  [ 3:0] in_base,
    output reg  [ 3:0] jmp_pin,
    output reg  [11:0] shiftctrl,
    output reg  [ 5:0] wrap_bottom,
    output reg  [ 5:0] wrap_top,
    output reg  [15:0] own,
    output reg  [15:0] t_lo,
    output reg  [15:0] t_mid,
    output reg  [15:0] t_hi,
    output reg  [ 7:0] pat_mask,
    output reg  [ 7:0] pat_match
);
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      div_int     <= 16'd1;
      div_frac    <= 0;
      out_base    <= 0;
      out_count   <= 0;
      set_base    <= 0;
      set_count   <= 0;
      side_base   <= 0;
      side_count  <= 0;
      in_base     <= 0;
      jmp_pin     <= 0;
      shiftctrl   <= 0;
      wrap_bottom <= 6'd0;
      wrap_top    <= 6'd63;
      own         <= 0;
      t_lo        <= 0;
      t_mid       <= 0;
      t_hi        <= 0;
      pat_mask    <= 0;
      pat_match   <= 0;
    end else if (we) begin
      case (offset)
        5'h02: div_int <= (wdata == 0) ? 16'd1 : wdata;
        5'h03: div_frac <= wdata[7:0];
        5'h04: out_base <= wdata[3:0];
        5'h05: out_count <= (wdata[4:0] > 5'd16) ? 5'd16 : wdata[4:0];
        5'h06: set_base <= wdata[3:0];
        5'h07: set_count <= (wdata[2:0] > 3'd5) ? 3'd5 : wdata[2:0];
        5'h08: begin
          side_base  <= wdata[3:0];
          side_count <= (wdata[5:4] == 2'd3) ? 2'd2 : wdata[5:4];
        end
        5'h09: in_base <= wdata[3:0];
        5'h0A: jmp_pin <= wdata[3:0];
        5'h0B: shiftctrl <= wdata[11:0];
        5'h0C: {wrap_top, wrap_bottom} <= wdata[11:0];
        5'h0D: own <= wdata;
        5'h0E: t_lo <= wdata;
        5'h0F: t_mid <= wdata;
        5'h10: t_hi <= wdata;
        5'h11: {pat_match, pat_mask} <= wdata;
        default: ;
      endcase
    end

  always @* begin
    case (offset)
      5'h02:   rdata = div_int;
      5'h03:   rdata = {8'b0, div_frac};
      5'h04:   rdata = {12'b0, out_base};
      5'h05:   rdata = {11'b0, out_count};
      5'h06:   rdata = {12'b0, set_base};
      5'h07:   rdata = {13'b0, set_count};
      5'h08:   rdata = {10'b0, side_count, side_base};
      5'h09:   rdata = {12'b0, in_base};
      5'h0A:   rdata = {12'b0, jmp_pin};
      5'h0B:   rdata = {4'b0, shiftctrl};
      5'h0C:   rdata = {4'b0, wrap_top, wrap_bottom};
      5'h0D:   rdata = own;
      5'h0E:   rdata = t_lo;
      5'h0F:   rdata = t_mid;
      5'h10:   rdata = t_hi;
      5'h11:   rdata = {pat_match, pat_mask};
      default: rdata = 16'd0;
    endcase
  end
endmodule
