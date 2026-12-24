`default_nettype none
// Instruction memory: 64 words of 16 bits in flip-flops, one address port.
// The read is combinational, so the engine fetches and executes in one clock.
// No reset: the host must load a program before it starts the engine (isa.md 6.5).
module tock_imem (
    input  wire        clk,
    input  wire        we,
    input  wire [ 5:0] addr,
    input  wire [15:0] wdata,
    output wire [15:0] rdata
);
  reg [15:0] mem[0:63];

  assign rdata = mem[addr];

  always @(posedge clk) if (we) mem[addr] <= wdata;
endmodule
