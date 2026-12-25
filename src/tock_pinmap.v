`default_nettype none
// Maps the low `count` bits of `data` onto the 16 output pins, starting at pin `base`
// and wrapping from pin 15 to pin 0. Example: base 14, count 3 writes pins 14, 15, 0.
module tock_pinmap (
    input  wire [15:0] data,
    input  wire [ 3:0] base,
    input  wire [ 4:0] count,   // 0 to 16
    output wire [15:0] pin_we,  // which pins are written
    output wire [15:0] pin_data
);
  wire [15:0] mask = ~(16'hFFFF << count);

  // Rotate left by base: shift a doubled copy and keep the upper half.
  wire [31:0] mask_rot = {mask, mask} << base;
  wire [31:0] data_rot = {data, data} << base;

  assign pin_we   = mask_rot[31:16];
  assign pin_data = data_rot[31:16];

  wire _unused = &{mask_rot[15:0], data_rot[15:0], 1'b0};
endmodule
