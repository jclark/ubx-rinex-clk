# UBX / PPP timing summary (for diagnosing PPS error)

This note describes how to combine:
- UBX logs (`*.jsonl`) from the receivers,
- a RINEX observation file (`*.obs`) produced from `RXM-RAWX`,
- a PPP clock solution (`*.clk`) produced from that RINEX,

to estimate the receiver’s PPS error **ignoring quantization** (i.e., assuming an application has already compensated `UBX-TIM-TP.qErr`, or equivalently assuming the receiver can place the PPS edge exactly where it intends).

The motivating problem: the PPS is generated in real time by the receiver based on its **estimated** GPS time. PPP gives a post-processed estimate of **true** GPS time, letting us compute how wrong that real-time PPS was.

## Time scales and epochs

Define three time quantities:
- `t_R`: receiver local time (receiver clock), expressed as time-of-week.
- `t_G_est`: the receiver’s estimated GPS time (its navigation time solution), expressed as time-of-week.
- `t_G_true`: true GPS time, expressed as time-of-week (what PPP estimates).

Background detail: u-blox receivers have an internal ~1 kHz “processing/measurement tick” clock. Much of the receiver’s timing (including raw measurement epochs) is expressed on these 1 ms tick boundaries, which is why several UBX time tags appear quantized to whole milliseconds.

Related detail: `NAV-CLOCK.clkBias` is kept bounded (in practice, < 1 ms). The receiver occasionally applies a discrete ±1 ms step (“clock reset”) to its local clock to keep `clkBias` within this bound. In the JSONL logs these show up as ±0.001 s discontinuities in time tags derived from receiver time (e.g., `rcvTow` and/or `gpsTow+clkBias`), and they are also explicitly indicated by a status bit in `RXM-RAWX` (the “clock reset” flag).

There are also multiple “epochs” (instants) that are easy to conflate:
- **Measurement epoch**: when the raw measurements are taken (this is what `RXM-RAWX` timestamps).
- **Navigation epoch**: when the navigation solution is computed/reported (this is what `NAV-TIMEGPS`/`NAV-CLOCK` refer to).
- **PPS epoch**: when the receiver outputs the PPS edge (this is what `TIM-TP` refers to).

These epochs are not guaranteed to be the same instant within a second.

## UBX fields used

### `RXM-RAWX.rcvTow` (measurement epoch)

`rcvTow` is `t_R(meas)` in seconds, and is quantized to whole milliseconds. `convbin` uses this to timestamp epochs in the generated RINEX `.obs` (see `TIME OF FIRST OBS` / the `>` epoch lines in `*.obs`).

This millisecond quantization is a real property of the receiver timebase (the internal 1 kHz tick). It is not just a logging artifact.

### `NAV-TIMEGPS` (navigation epoch)

`NAV-TIMEGPS` reports `t_G_est(nav)`:
- `iTOW` (ms) + `fTOW` (ns) together form the GPS time-of-week solution at the nav epoch.
- In the augmented logs we store `gpsTow = iTOW/1000 + fTOW/1e9` (seconds).

Important: this is the navigation-solution epoch, and it is typically **not** exactly an integer second.

### `NAV-CLOCK` (navigation epoch)

`NAV-CLOCK` reports the receiver clock state at the nav epoch:

```
clkBias = t_R - t_G_est
clkDrift = d/dt (clkBias)
```

In UBX this is `clkB` (ns) and `clkD` (ns/s). The message also includes `iTOW` (ms), the GPS time-of-week of the nav epoch to which this clock state applies. In the augmented logs we store `clkBias` in seconds.

### `TIM-TP` (PPS epoch)

`TIM-TP` reports the receiver’s description of the PPS pulse timing relative to its time solution, including `qErr` (quantization error). For this analysis we assume `qErr` has been corrected (or is irrelevant), so the PPS edge is “exactly where the receiver intended”.

## Key identities

At any instant (nav / meas / PPS), the receiver’s *estimated* GPS time relates to receiver time via `clkBias`:

```
t_G_est = t_R - clkBias
```

PPP provides (via `.clk`) a post-processed mapping between the **RINEX-tagged observation epoch times** and **true** GPS time. Concretely, the `.clk` records are keyed to the epoch timestamps in the input `.obs` (i.e., the *measurement epoch labels* derived from `RXM-RAWX.rcvTow`), not the PPS epoch.

The quantity we need from PPP is the receiver clock offset relative to true GPS time (here named `δ_PPP`):

```
δ_PPP(t) = t_R(t) - t_G_true(t)      (assumption A)
```

where `t` should be understood as the RINEX observation-epoch timestamp (the same timestamps that appear in the `.clk` file). For receivers whose measurement epochs have a fixed within-second phase (e.g., F9T epochs near `…SS.008`), this phase is part of the epoch time at which `δ_PPP` is reported.

If your `.clk` uses the opposite sign convention, replace `δ_PPP` by `-δ_PPP` everywhere below.

Then the receiver’s real-time GPS-time estimation error is:

```
t_G_est - t_G_true = (t_R - clkBias) - (t_R - δ_PPP) = δ_PPP - clkBias
```

This is the quantity that drives PPS error, because the receiver fires PPS when `t_G_est` hits an integer second.

## What the augmented logs measure (`*-aug.jsonl`)

`augment_ubx.py` decodes:
- `rcvTow` from `RXM-RAWX`
- `gpsTow` from `NAV-TIMEGPS`
- `clkBias` from `NAV-CLOCK`
and sometimes computes:

```
rcvTimeAtNav = gpsTow + clkBias      # equals t_R(nav) if gpsTow is t_G_est(nav)
diff = rcvTimeAtNav - rcvTow         # nav epoch minus meas epoch, in receiver time
```

Note: `diff` is computed by pairing “most recent” messages in the log; if the message ordering interleaves (e.g., `NAV-CLOCK` arrives after the next `RXM-RAWX`), you can see spurious `diff` values near ±1 s. The meaningful `diff` values are the ones near a few milliseconds.

Also note that if a 1 ms receiver clock reset happens between the paired epochs, `diff` can jump by an additional ±1 ms even when the pairing is otherwise correct.

## Observations in this dataset

### Measurement epoch phase within the second

From `*-aug.jsonl`:
- **M8T**: `RXM-RAWX.rcvTow` always ends in `.999` (measurement epoch ≈ 1 ms before an integer second of receiver time).
- **F9T**: `RXM-RAWX.rcvTow` is usually `.008` and sometimes `.009` (measurement epoch ≈ 8–9 ms after an integer second of receiver time).

This means “RINEX epoch time” is systematically offset from the PPS top-of-second instant (even if the PPS itself were perfect).

### Navigation vs measurement offset (`diff`)

Using `diff = (gpsTow + clkBias) - rcvTow` when correctly paired:
- **M8T**: `diff ≈ 0 ms` (nav and measurement epochs coincide to within floating-point noise).
- **F9T**: `diff ≈ -8 ms` (measurement epoch occurs ≈ 8 ms after the nav epoch).

## Computing PPS error (ignoring quantization)

Goal: for each PPS pulse, estimate its timing error relative to true GPS integer seconds.

Conceptually, define `N` as the intended integer second in the receiver’s time solution:
- PPS is generated at the instant when the receiver believes `t_G_est = N` exactly.

Procedure:
1) Extract PPS pulses and their intended `N` from `TIM-TP` (after applying `qErr` compensation, or assuming it is zero).
2) Use `NAV-CLOCK` (`clkBias`, `clkDrift`) plus `NAV-TIMEGPS` epochs to interpolate `clkBias(PPS)` at the PPS instant.
3) Convert the intended GPS second `N` into receiver time at the PPS instant:
   - since `clkBias = t_R - t_G_est`, at PPS we have `t_R(PPS) = N + clkBias(PPS)`.
4) Interpolate the PPP clock offset `δ_PPP` from the `.clk` file from measurement epochs (the `.obs`/`.clk` epoch timestamps, numerically `t_R = rcvTow`) to `t_R(PPS)`:
   - this is required because the `.clk` is provided at observation/measurement epoch tags (which may be at a non-zero within-second phase like `…SS.008`), while PPS is a different instant within the second.
5) Convert `t_R(PPS)` to true GPS time using the PPP mapping. Under assumption A:
   - `t_G_true(PPS) = t_R(PPS) - δ_PPP(PPS)`.
6) PPS error (ignoring quantization) can then be expressed as either:
   - GPS-time error: `ε = t_G_true(PPS) - N`
   - or equivalently estimation error: `t_G_est - t_G_true = δ_PPP - clkBias`, so `ε = -(δ_PPP(PPS) - clkBias(PPS))`.

After that, apply constant corrections (antenna cable delay, etc.) as separate terms.

## Alternate workflow: pre-correct the RINEX epoch times (for CSRS-PPP clock plots)

CSRS-PPP produces a nice “station clock offset” plot in its PDF report when the RINEX observation epochs are accurately tagged in GPS time. With `convbin`+`RXM-RAWX`, the epoch times come from `rcvTow`, which is quantized to whole milliseconds. That millisecond quantization (and the receiver’s bounded `clkBias`) gets pushed into the PPP-estimated station clock, producing offsets on the order of 1 ms (≈ 10⁶ ns) and swamping the interesting ns-level structure.

An alternate workflow is to post-process the generated `*.obs` so that its epoch timestamps represent the receiver’s *estimated GPS time* `t_G_est` rather than receiver local time `t_R`. Conceptually, for each measurement epoch:

```
t_G_est(meas) = t_R(meas) - clkBias(meas)
```

If you rewrite the RINEX epoch times this way (with `clkBias(meas)` suitably interpolated), then the “station clock offset” reported by PPP becomes approximately:

```
t_G_est - t_G_true = δ_PPP - clkBias
```

which is the same GPS-time estimation error that drives PPS timing error (the receiver fires PPS when `t_G_est` hits an integer second).

Practical sketch:
1) Generate the RINEX as usual (so you still get correct observables, satellite lists, etc.).
2) Build a time series of `clkBias` versus receiver time, forming `(t_R(nav), clkBias(nav))` where `t_R(nav) = t_G_est(nav) + clkBias(nav)`.
   - `t_G_est(nav)` can come from `NAV-CLOCK.iTOW` (ms resolution), but `NAV-TIMEGPS` (`iTOW` + non-zero `fTOW`) is needed if you want sub-millisecond nav-epoch tagging (which matters for clean interpolation).
3) Interpolate that `clkBias(t_R)` to each measurement epoch time in the RINEX (`t_R(meas) ≈ rcvTow`), being careful around 1 ms receiver clock resets (segment the interpolation using the `RXM-RAWX` “clock reset” flag and/or detected 1 ms discontinuities).
4) For each `>` epoch line in the RINEX, replace the timestamp with `t_G_est(meas) = t_R(meas) - clkBias(meas)` (and update `TIME OF FIRST OBS` / `TIME OF LAST OBS` accordingly).

This is effectively “moving” the receiver’s own clock-bias estimate out of the PPP station clock term and into the observation timestamps, which is what PPP services expect when the input epochs are maximally accurate.

Note: this makes the PPP-reported station clock primarily reflect `t_G_est - t_G_true` at the *measurement epoch*; PPS error is the same quantity evaluated at the PPS epoch (typically a fixed few-ms offset within the second from the measurement epoch).

## Tools / artifacts in this repo

- `Makefile`: extracts `RXM-RAWX` into `*.ubx`, converts to `*.obs` via `convbin`, and produces augmented logs (`*-aug.jsonl`).
- `augment_ubx.py`: adds `rcvTow`, `gpsTow`, `clkBias`, and derived fields (`gpsTow+clkBias`, `diff`) to the UBX JSONL logs.

Example build:

```bash
make all
```
