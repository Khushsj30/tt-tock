# Area, timing and pin budget

Fill in the **Measured** columns from each hardening run (GitHub Actions `gds` job artifacts: `runs/wokwi/final/metrics.csv` or the LibreLane report [verify exact path on first run]). Every estimate is labelled; nothing here is a measured number yet.

## 1. Fixed limits (sources)

| Limit | Value | Source |
|---|---|---|
| Tile block | 8x4, 1724.16 × 710.64 µm = 1.225 mm² | tt-support-tools `tech/ihp-sg13cmos5l/tile_sizes.yaml` |
| Logic guide | about 1K cells per tile, about 32K for 8x4 | rules p.5 |
| Placement density | template `PL_TARGET_DENSITY_PCT` 60 (up to 80 "worked well") | template `src/config.json` |
| Flop area | about 52 µm² per flop (CMOS5L) | Ken Pettit's IHP SRAM walkthrough |
| Clock | 60 MHz target (16.67 ns); fallback 50 MHz | rules p.8-9; decisions D3 |
| Supply | 1.2 V core, 3.3 V board I/O | rules p.8-9 |

## 2. Area budget by block

Rule of thumb used for the estimates: combinational area ≈ 1.5-2.5× flop area [estimate, replace with measured after W1].

| Block | Flops (est.) | Flop area µm² (est.) | Measured cells | Measured area µm² | Notes |
|---|---|---|---|---|---|
| IMEM 2 × 64 × 16 | 2,048 | 106,500 | | 154,764 | plus a 64:1 × 16 read mux per engine |
| Engine core × 2 (PC, X, Y, ISR, OSR, counters, PINVAL/DIR) | 2 × 150 | 15,600 | | 58,652 | barrel rotators for pin mapping are combinational |
| FIFOs 2 × (TX 4×16 + RX 4×16) | 512 | 26,600 | | 22,316 | D-open-1 decides 4 vs 2 deep |
| Pulse Classifier × 2 | 2 × 70 | 7,300 | | 7,968 | 16-bit counter + 3 thresholds + 3 comparators |
| Divider × 2 (16.8) | 2 × 40 | 4,200 | | 7,864 | |
| PAT config × 2 | 2 × 16 | 1,700 | | | |
| Config registers × 2 | 2 × 100 | 10,400 | | 24,388 | bases, counts, shiftctrl, wrap, own |
| Capture unit, 16 × 32 | 512 + 40 | 28,700 | | 45,914 | depth is a parameter (decisions D10: 16) |
| Host SPI + flags + ctrl | about 80 | 4,200 | | 3,871 | |
| Synchronizers + output regs | about 64 | 3,300 | | | |
| Fault slot × 2 (added 23 Dec) | | | | 5,692 | isa.md 4b |
| Pin mapper × 4 | | | | 9,340 | |
| **Total** | **about 3,900** | **about 208,500 (17 %)** | 20,921 (3,719 flops) | **347,000** | estimate is flops only; measured includes logic |
| Total incl. combinational [estimate] | | **about 520,000-730,000 (42-60 %)** | | | must land ≤ 60 % density |

**Area columns in section 2: estimate, before clock tree and routing** (copied from `rtl-review.md`, 23 Dec). Block areas come from
a synthesis that keeps the hierarchy (347,000 um2). The flattened build is 362,019 um2 of cells, 33 % utilisation
after placement on 8x4. Cells per block were not reported.

**Decision rule (W1).** If measured utilisation is under 40 %, spend area in this order: capture depth 16 → 32, IMEM 64 → 128 words, a third engine. If it is over 60 %, cut FIFOs to 2-deep, then capture to 8.

## 3. Timing budget

| Path (expected critical) | Budget | Measured slack (typ / slow) | Fix if failing |
|---|---|---|---|
| IMEM read mux → decode → X/Y/ISR update | 16.67 ns | | register the fetch (not done: fetch stays combinational, D25) |
| Pin rotators (IN_BASE / OUT_BASE) → PINVAL | 16.67 ns | | pre-rotate on config write |
| MEASURE comparators (3 × 16-bit) | 16.67 ns | | compare against the registered count |
| Host SPI decode → register write | 16.67 ns | | already multi-cycle by design (SCK ≤ clk/4) | 3,871 

| Run | Date | Commit | Clock | WNS typ | WNS slow | Utilisation | Cells | Notes |
|---|---|---|---|---|---|---|---|---|
| M0 trivial | | | 50 MHz | | | | | flow sanity |
| Complete RTL, local Yosys + OpenROAD | 23 Dec | not committed | 60 MHz | +5.93 ns | -0.15 ns | 33 % | 20,921 | **estimate, before clock tree and routing** |
| Complete RTL, local TT flow (LibreLane 3.1.0rc1), routed | 24 Dec | not committed | 60 MHz | +6.83 ns | +1.17 ns | 47 % | 34,617 | hold +0.09 ns; setup margin 3.0, hold margin 0.2. Needs the settings in `repo2/proposed/config.json` (approved by Khush 24 Dec). Not the GitHub run |
| Template example at 8x4 (M0 part A), GitHub run | 24 Dec | 56bfe1c | 50 MHz | n/a | n/a | n/a | n/a | `gds` job 49 min. Numbers are in the `GDS_logs` artifact, which the cloud session could not download |
| Complete RTL, GitHub run (LibreLane 3.1.0) | 24 Dec | 84e98d3 | 60 MHz | Fmax 105.4 MHz (+7.2 ns) | Fmax 66.7 MHz (+1.7 ns) | 46.7 % (placement) | n/a | 0 violations; precheck and gl_test (43/43) pass. `gds` 2 h 10 min, gl_test 1 h 36 min, precheck 47 min. Slack is computed from Fmax |

Routed numbers (`rtl-review.md`, "Routed timing"): with the stock wire load the same RTL misses 60 MHz by 6.38 ns in the
slow corner, so a first GitHub run without the proposed settings would fail, and 50 MHz would miss too (about -3.0 ns,
calculated, not run). Critical path: run or PC, IMEM read, decode, shifter, PINVAL. The per-path slack column above is
still empty. 50 MHz remains the fallback clock (decisions D3).

## 4. Pin budget

| Pin | Use |
|---|---|
| `ui_in[0]` | host SCK |
| `ui_in[1]` | host MOSI |
| `ui_in[2]` | host CSn |
| `ui_in[3]-[7]` | engine inputs I8-I12 (`ui_in[3]` = demo-board UART RX path) |
| `uo_out[0]-[6]` | engine outputs O8-O14 (`uo_out[4]` = demo-board UART TX path) |
| `uo_out[7]` | host MISO |
| `uio[0]-[7]` | engine bidir O0-O7 / I0-I7 (Pmod SPI/I2C/UART rows per TT pinouts) |

## 5. Khush hours budget (decisions D10)

| Week | Planned | Actual | Main use |
|---|---|---|---|
| W0 | 3 | | setup, review isa.md |
| W1 | 6 | | review RTL v0, first harden numbers |
| W2 | 4 | | phone review only |
| W3 | 6 | | verification review, freeze |
| W4 | 6 | | DHT22 review, write-up draft |
| W5 | 6 | | final checks, submit |
| **Total** | **31** | | 20,921 (3,719 flops) | **347,000** 
