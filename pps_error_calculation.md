# How to Calculate PPS Timing Error

## The Goal

At each navigation epoch, the receiver estimates GPS time as `gpsTow`. The PPS error is how wrong this estimate is:

```
PPS error = true_GPS_time - gpsTow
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
PPS error = true_GPS_time - gpsTow
          = (rcvTow - clock_offset) - (rcvTow_nav - clkBias)
          = rcvTow - clock_offset - rcvTow_nav + clkBias
          = (rcvTow - rcvTow_nav) - clock_offset + clkBias
          = meas_offset - clock_offset + clkBias
          = clkBias - (clock_offset - meas_offset)
```

where `meas_offset = rcvTow - rcvTow_nav`.

## Worked Example

Real values from f9t.20251217:

**From NAV-TIMEGPS / NAV-CLOCK:**
- `gpsTow` = 288854.999574658
- `clkBias` = 0.000425342
- `rcvTow_nav` = 288855.000

**From PPP:**
- `rcvTow` = 288855.008
- `clock_offset` = 0.008425339357

**Compute:**
```
meas_offset = 288855.008 - 288855.000 = 0.008

PPS error = clkBias - (clock_offset - meas_offset)
          = 0.000425342 - (0.008425339357 - 0.008)
          = 0.000425342 - 0.000425339357
          = 2.6 nanoseconds
```

**Verify:** The PPP-mapped GPS time for the measurement epoch matches the nav-solution `gpsTow` for that second:
- `true_GPS_time` = 288855.008 - 0.008425339 = 288854.999574661
- `gpsTow` = 288854.999574658
- Difference = 2.6 ns

## Practical Notes

In real data, the program has to handle two practical issues:

**Interpolation:**
- Need `clkBias` at the nav time tag `rcvTow_nav = rcvTow - meas_offset`.
- `NAV-CLOCK` provides `clkBias` (and `clkDrift`) at discrete nav epochs.
- Estimate `clkBias(rcvTow_nav)` from nearby nav epochs using linear interpolation when possible, otherwise short extrapolation using `clkDrift`.
- Worked example: `rcvTow_nav = 288855.000` is before the first nav sample in `f9t.20251217.ubx`, so `clkBias` is extrapolated back from `rcvTow_nav = 288873.000`.

**Clock resets:**
- u-blox receivers sometimes apply a discrete ±1 ms step (“clock reset”) to keep `clkBias` bounded.
- The program detects these and avoids interpolating across a reset boundary; otherwise the computed PPS error would be wrong by about 1 ms.
