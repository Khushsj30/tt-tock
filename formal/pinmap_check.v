`default_nettype none
// Proves tock_pinmap against the sentence in isa.md 3.4, written as a plain loop:
// pin (base + i) mod 16 gets data[i] for i < count, all other pins are not written.
module pinmap_check (
    input wire [15:0] data,
    input wire [ 3:0] base,
    input wire [ 4:0] count
);
  wire [15:0] pin_we, pin_data;
  tock_pinmap dut (.data(data), .base(base), .count(count), .pin_we(pin_we), .pin_data(pin_data));

  integer i;
  reg [3:0] p;
  always @* if (count <= 16)
    for (i = 0; i < 16; i = i + 1) begin
      p = base + i[3:0];
      assert (pin_we[p] == (i < count));
      if (i < count) assert (pin_data[p] == data[i]);
    end
endmodule
