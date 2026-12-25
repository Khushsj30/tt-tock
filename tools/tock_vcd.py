"""Minimal VCD writer, so sigrok-cli and GTKWave can read ISS pin traces."""


def write_vcd(path, clk_hz, signals):
    """signals: {name: [level per clk cycle]}, all the same length."""
    ns = 1e9 / clk_hz
    ids = {n: chr(33 + i) for i, n in enumerate(signals)}
    with open(path, "w") as f:
        f.write("$timescale 1 ns $end\n$scope module tock $end\n")
        for n, c in ids.items():
            f.write(f"$var wire 1 {c} {n} $end\n")
        f.write("$upscope $end\n$enddefinitions $end\n")
        last, length = {}, len(next(iter(signals.values())))
        for t in range(length):
            ch = [f"{lv[t]}{ids[n]}" for n, lv in signals.items() if last.get(n) != lv[t]]
            if ch:
                f.write(f"#{round(t * ns)}\n" + "\n".join(ch) + "\n")
                last = {n: lv[t] for n, lv in signals.items()}
        f.write(f"#{round(length * ns)}\n")
