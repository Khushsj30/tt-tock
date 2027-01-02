`default_nettype none
// Synchronous FIFO, 2^LOG2_DEPTH words of WIDTH bits.
//
// full and empty come from the level at the start of the clock, so a push into a
// full FIFO is dropped even if a pop happens in the same clock (isa.md 6.3 rule 3).
// The oldest word is always visible on rdata; pop removes it.
module tock_fifo #(
    parameter WIDTH = 16,
    parameter LOG2_DEPTH = 2
) (
    input  wire                  clk,
    input  wire                  rst_n,
    input  wire                  flush,  // empty the FIFO; wins over push and pop
    input  wire                  push,
    input  wire [     WIDTH-1:0] wdata,
    input  wire                  pop,
    output wire [     WIDTH-1:0] rdata,
    output reg  [LOG2_DEPTH : 0] level   // 0 to 2^LOG2_DEPTH
);
  reg [WIDTH-1:0] mem[0:(1<<LOG2_DEPTH)-1];
  reg [LOG2_DEPTH-1:0] wr_ptr, rd_ptr;

  wire full = level[LOG2_DEPTH];          // only the full level has this bit set
  wire empty = level == 0;
  wire do_push = push && !full;
  wire do_pop = pop && !empty;

  assign rdata = mem[rd_ptr];

  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      wr_ptr <= 0;
      rd_ptr <= 0;
      level  <= 0;
    end else if (flush) begin
      wr_ptr <= 0;
      rd_ptr <= 0;
      level  <= 0;
    end else begin
      if (do_push) wr_ptr <= wr_ptr + 1'b1;
      if (do_pop) rd_ptr <= rd_ptr + 1'b1;
      if (do_push && !do_pop) level <= level + 1'b1;
      if (do_pop && !do_push) level <= level - 1'b1;
    end

  // The storage needs no reset: a word is only read after it was written.
  always @(posedge clk) if (do_push) mem[wr_ptr] <= wdata;

`ifdef FORMAL_FIFO
  wire [(WIDTH << LOG2_DEPTH)-1:0] all_words;
  genvar i;
  generate for (i = 0; i < (1 << LOG2_DEPTH); i = i + 1) begin : g_all
    assign all_words[i*WIDTH +: WIDTH] = mem[i];
  end endgenerate
  tock_props_fifo #(.WIDTH(WIDTH), .LOG2_DEPTH(LOG2_DEPTH)) u_props (
      .clk(clk), .rst_n(rst_n), .flush(flush), .ask_push(push), .ask_pop(pop),
      .push(do_push), .pop(do_pop), .wdata(wdata), .rdata(rdata), .level(level), .wr_ptr(wr_ptr), .rd_ptr(rd_ptr), .mem(all_words)
  );
`endif
endmodule
