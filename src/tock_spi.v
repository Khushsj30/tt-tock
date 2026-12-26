`default_nettype none
// Host port: SPI target, mode 0, MSB first (isa.md 6).
//
// Frame: 16 header bits {write, 7'b0, address}, then 16-bit data words. The address
// goes up by one after every word, except when writing a TX FIFO: then it stays, so
// one frame can fill the FIFO.
//
// sck, mosi and csn arrive here already synchronised, so SCK is treated as data and
// everything runs on clk. The clock after the last bit of a header or data word,
// `access` is high for one clock with is_write, addr and wdata valid.
module tock_spi (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        sck,
    input  wire        mosi,
    input  wire        csn,
    output reg         miso,
    output reg         access,
    output reg         is_write,
    output reg  [ 7:0] addr,
    output wire [15:0] wdata,
    input  wire [15:0] rdata      // value at addr, sampled in the access clock of a read
);
  reg        sck_prev;
  reg [15:0] rx_shift;
  reg [15:0] tx_shift;
  reg [ 3:0] bit_cnt;
  reg        header_done;

  wire sck_rise = !csn && sck && !sck_prev;
  wire sck_fall = !csn && !sck && sck_prev;
  wire last_bit = sck_rise && bit_cnt == 4'd15;

  assign wdata = rx_shift;

  wire tx_fifo_write = is_write && (addr == 8'h20 || addr == 8'h40);

  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      sck_prev    <= 0;
      rx_shift    <= 0;
      tx_shift    <= 0;
      bit_cnt     <= 0;
      header_done <= 0;
      miso        <= 0;
      access      <= 0;
      is_write    <= 0;
      addr        <= 0;
    end else begin
      sck_prev <= sck;

      // Receive: the host changes MOSI on the falling edge, sample on the rising edge.
      if (sck_rise) begin
        rx_shift <= {rx_shift[14:0], mosi};
        bit_cnt  <= bit_cnt + 4'd1;
      end

      // A read needs its data right after the header, a write after each data word.
      access <= last_bit && (header_done || !rx_shift[14]);
      if (access && !tx_fifo_write) addr <= addr + 8'd1;
      if (last_bit && !header_done) begin
        header_done <= 1;
        is_write    <= rx_shift[14];
        addr        <= {rx_shift[6:0], mosi};
      end

      // Transmit: load the word in the access clock, shift out on falling edges.
      if (access && !is_write) tx_shift <= rdata;
      else if (sck_fall) tx_shift <= {tx_shift[14:0], 1'b0};
      if (sck_fall) miso <= tx_shift[15];

      // CSn high ends the frame and drops a partial word.
      if (csn) begin
        bit_cnt     <= 0;
        header_done <= 0;
        tx_shift    <= 0;
        miso        <= 0;
      end
    end
endmodule
