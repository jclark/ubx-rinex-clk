# How to Calculate GPS Time-Solution Error

## The Goal

At each navigation epoch, the receiver estimates GPS time as `gpsTow`. The GPS time-solution error is how wrong this estimate is.

This document uses the same sign convention as the PPP `.clk` clock offset: **positive means the receiver is ahead of true time**.

```
GPS time-solution error = gpsTow - true_GPS_time
```

## What We Have

**From NAV-TIMEGPS (at nav epoch):**
- `gpsTow` = receiver's estimated GPS time (iTOW + fTOW)

**From NAV-CLOCK (at the same nav epoch):**
- `clkBias` = `rcvTow_nav - gpsTow`  (receiver-time minus estimated GPS time)
- so `rcvTow_nav = gpsTow + clkBias` (derived receiver-time tag of the nav epoch)

**From PPP (at measurement epoch):**
- `rcvTow` = receiver clock reading (the .obs timestamp)
- `clock_offset` = `rcvTow - true_GPS_time`

## The Key Relationship

The nav epoch and measurement epoch both target the same nominal GPS second, but they are not the same instant. They are separated by a small receiver-time offset (8 ms in the worked example below). Therefore:

```
true_GPS_time ≈ rcvTow - clock_offset    (from PPP)
gpsTow ≈ rcvTow_nav - clkBias            (from NAV-TIMEGPS + NAV-CLOCK)
```

This assumes the PPP clock offset is essentially constant over that few-millisecond gap.

## The Formula

```
GPS time-solution error = gpsTow - true_GPS_time
               = (rcvTow_nav - clkBias) - (rcvTow - clock_offset)
               = rcvTow_nav - clkBias - rcvTow + clock_offset
               = -(rcvTow - rcvTow_nav) + clock_offset - clkBias
               = -(meas_offset) + clock_offset - clkBias
               = (clock_offset - meas_offset) - clkBias
```

where `meas_offset = rcvTow - rcvTow_nav`.

## Worked Example

Real values from f9t.20251217:

**From NAV-TIMEGPS / NAV-CLOCK:**
- `gpsTow` = 288918.999558267
- `clkBias` = 0.000441733
- `rcvTow_nav` = 288919.000

**From PPP:**
- `rcvTow` = 288919.008
- `clock_offset` = 0.008441737275073

**Compute:**
```
meas_offset = 288919.008 - 288919.000 = 0.008

GPS time-solution error = (clock_offset - meas_offset) - clkBias
               = (0.008441737275073 - 0.008) - 0.000441733
               = 0.000441737275073 - 0.000441733
               = +4.3 nanoseconds
```

**Verify:** The PPP-mapped GPS time for the measurement epoch matches the nav-solution `gpsTow` for that second:
- `true_GPS_time` = 288919.008 - 0.008441737275073 = 288918.999558263
- `gpsTow` = 288918.999558267
- `true_GPS_time - gpsTow` = -4.3 ns
- So `gpsTow - true_GPS_time` = +4.3 ns (the sign convention used here and by the program output)

## Practical Notes

In real data, the program has to handle a few practical issues:

### Interpolation

The program needs `clkBias` at the nav time tag `rcvTow_nav = rcvTow - meas_offset`, but `NAV-CLOCK` only provides `clkBias` (and `clkDrift`) at discrete nav epochs. It estimates `clkBias(rcvTow_nav)` from nearby nav epochs:
- linear interpolation when `rcvTow_nav` is bracketed, otherwise
- short extrapolation using `clkDrift` near the ends.

**Worked example (continuing the example above):**

The worked example earlier lists `clkBias` at `rcvTow_nav = 288919.000`. This is how the program derives that `clkBias` value when there is no matching `NAV-TIMEGPS`/`NAV-CLOCK` nav epoch exactly at that time tag.

**From NAV-CLOCK (bracketing nav samples):**
- `rcvTow_nav` = 288918.000, `clkBias` = 0.000441477
- `rcvTow_nav` = 288920.000, `clkBias` = 0.000441989

```
clkBias(288919.000) ≈ 0.000441477
                   + (288919.000 - 288918.000) / (288920.000 - 288918.000)
                     * (0.000441989 - 0.000441477)
                   = 0.000441733
```

### Clock resets

u-blox receivers sometimes apply a discrete ±1 ms step (“clock reset”) to keep `clkBias` bounded. The program detects these and avoids interpolating across a reset boundary; otherwise the computed timing error would be wrong by about 1 ms.

### Week rollover safety

`gpsTow`, `rcvTow`, and `rcvTow_nav` are expressed here as “time-of-week” (seconds within the GPS week). Real data can span the GPS week boundary, where time-of-week wraps back to 0. To avoid ambiguity at that rollover, the program internally represents time as a floating-point offset from the first nav epoch's second. The program can produce outputs that differ by up to about 0.1 ns from what the algorithm above would produce due to this different internal representation and floating-point rounding.
