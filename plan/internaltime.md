# InternalTime: robust internal time representation

This document describes an internal time representation intended to make the UBX/PPP post-processing code:
- immune to GPS week rollovers,
- less dependent on "time-of-week" (TOW) as an exposed concept,
- numerically stable at nanosecond (and sub-ns) scales over typical session lengths.

**STATUS:** Foundation layer (conversion functions) completed. Next phase: integrate InternalTime into data structures and processing pipeline.

## Summary of the idea

Use an **internal epoch** (a single absolute reference time) and represent all other times as `float64` **offset seconds** from that internal epoch.

In code this is:

```python
from typing import TypeAlias

InternalTime: TypeAlias = float
"""Offset in seconds from internal_epoch (float64)."""
```

Where:
- `internal_epoch` is an **integer** count of seconds since GPS epoch (1980-01-06 00:00:00 GPST).
- Any timestamp from UBX / RINEX / `.clk` is converted to an **absolute** GPS-seconds value and then shifted:
  - `t_internal = t_abs - internal_epoch`

This makes time monotonic across week transitions and keeps magnitudes small enough that float64 retains sub-ns resolution for “normal” file spans.

## Definitions

### Absolute time axis (`t_abs`)

Use **GPS-seconds since GPS epoch** as the canonical absolute axis:

```
t_abs = gps_week * 604800 + tow_seconds
```

with the GPS epoch origin as 1980-01-06 00:00:00 GPST.

Implementation note: `t_abs` is a *conceptual* axis. In code, avoid building a single
large `float64` for `t_abs` and then subtracting `internal_epoch` if you care about
nanosecond-level accuracy, because float64 spacing at ~1.4e9 seconds is O(1e-7)s.
Instead compute the shifted value directly:

```
t_internal = tow_seconds + float(gps_week * 604800 - internal_epoch)
```

Notes:
- This is GPST, not UTC; do not apply leap seconds.
- You still need week numbers where available (UBX gives week in multiple messages).

### Internal epoch (`internal_epoch`)

Choose `internal_epoch` as:
- the first available `NAV-TIMEGPS` time (`week`, `iTOW`, `fTOW`) converted to `t_abs`, then
- rounded down to an integer second.

Rationale:
- Provides a stable, reproducible anchor derived from the file content.
- Keeps `InternalTime` values near zero at the beginning of the session.

### Internal time (`InternalTime`)

```
t = t_abs - internal_epoch
```

All subsequent operations should be performed on `t` rather than raw `(week, tow)` pairs.

## Why this helps

### Week rollover safety

TOW repeats every week. If you match epochs or interpolate using only TOW, any processing that spans a week boundary can silently mis-associate data.

With `t_abs` / `InternalTime`, time is monotonic, so:
- epoch matching is unambiguous,
- interpolation works across a week boundary (unless there is a true data gap),
- sorting is well-defined.

### Numeric stability

Working with `float64` values near zero avoids subtracting large absolute timestamps (which can lose precision).

Representing time as “seconds offset from a nearby epoch” is a standard trick in GNSS/clock work.

## Where InternalTime is used

### UBX parsing

For each relevant UBX message, convert to `InternalTime`:

- `NAV-TIMEGPS`:
  - provides `week`, `iTOW(ms)`, `fTOW(ns)` → `t_G_est_abs`
  - store `t_gps = t_G_est_abs - internal_epoch`

- `NAV-CLOCK`:
  - provides `clkBias`, `clkDrift` and `iTOW(ms)` (and sometimes `week` elsewhere)
  - pair with `NAV-TIMEGPS` at the same `iTOW` to obtain `t_gps`
  - derive receiver-time tag for that nav epoch:
    - `t_rcv = t_gps + clkBias`

- `RXM-RAWX`:
  - provides `rcvTow` (receiver time-of-week seconds) and `week`
  - convert to absolute receiver-time tag:
    - `t_rcv_abs = week*604800 + rcvTow`
  - store `t_meas = t_rcv_abs - internal_epoch`

The output of UBX parsing should be a set of time series keyed by `InternalTime`.

### `.clk` parsing (PPP output)

Parse each `AR` line calendar timestamp into `t_abs` (GPST) then shift to `InternalTime`.

The `.clk` offset value (variously called `clock_offset` or `δ_PPP`) remains in seconds; only the epoch key becomes `InternalTime`.

Important: treat `.clk` epoch labels as the epoch time axis used by PPP for the station clock entries. The implementation may still need to match these to measurement epochs by millisecond rounding, but the comparison should happen in `InternalTime`.

## Required invariants (implementation contract)

These should be maintained throughout the code:

1) **Monotonicity**: when sorted, `InternalTime` increases with true time across the entire file, including week transitions.
2) **Consistent origin**: every timestamp in a run uses the same `internal_epoch`.
3) **Explicit units**:
   - all `InternalTime` values are seconds offset from `internal_epoch`,
   - all bias/offset/drift values are in seconds (and seconds/second),
   - never mix milliseconds with seconds without naming it.
4) **Week is not optional**:
   - if a source gives a week, include it in `t_abs` conversion,
   - if a source does not give a week, it must be inferred from nearby messages with care (and documented).

## Key points to be careful about

### 1) Not all “times” are on the same physical clock

Even after converting to `InternalTime`, you still have conceptually different time tags:
- `t_G_est` (estimated GPS time, from NAV-TIMEGPS)
- `t_R` (receiver time, from RAWX and as derived via `t_R = t_G_est + clkBias`)

The program relies on relationships like:
- `clkBias = t_R - t_G_est`
- PPP `.clk` “clock offset” is typically interpreted as `t_R - t_G_true` at the measurement epochs.

InternalTime only standardizes the *axis*; it doesn’t remove the need to keep these time scales straight.

### 2) Week rollover + matching tolerance

Matching `.clk` epochs to measurement epochs should not use bare `tow` or modulo arithmetic.

Instead:
- compare in `InternalTime`,
- if you need “match by nearest millisecond”, do it explicitly:
  - `ms_tick = round(t_internal * 1000)` (or a carefully defined nearest-ms function)
  - match on `ms_tick`

Then you can safely match across a week boundary because the absolute ms tick continues increasing.

### 3) Floating-point representation vs millisecond quantization

Many epochs are “millisecond aligned” conceptually, but floats are not exact decimal.

Guideline:
- Preserve the raw numeric values as parsed, but
- for matching/grouping, use a discrete representation (e.g., integer millisecond tick derived from `InternalTime`), not float equality.

### 4) NAV message pairing and missing data

NAV-CLOCK and NAV-TIMEGPS must be paired (often by `iTOW`) to get a nav epoch with both `gpsTow` and `clkBias`.

Be careful:
- the file may contain one but not the other for some interval,
- message ordering can interleave (e.g., TIMEGPS arrives late),
- there may be gaps.

Consequence:
- interpolation/extrapolation must be robust to missing bracketing samples,
- the code should produce warnings or skip epochs when the data is insufficient.

### 5) Receiver clock resets (±1 ms steps)

The receiver may apply discrete ±1 ms steps to its receiver-time clock to keep `clkBias` bounded.

This creates discontinuities in receiver-time-tagged sequences (`t_R`), and any interpolation that crosses a reset boundary will be wrong by ~1 ms.

Rules:
- detect reset instants (from RAWX reset flag and/or discontinuities),
- segment interpolation so it never spans a reset boundary,
- when `InternalTime` is used, reset detection should be expressed in that same axis.

### 6) `.clk` sign conventions

PPP `.clk` outputs can differ by sign convention depending on producer.

Document and enforce a single internal convention, e.g.:
- `clock_offset = t_R - t_G_true`

If supporting alternate conventions, detect/flag them early and normalize to the internal convention.

### 7) Calendar time to GPS-seconds conversion

Calendar→GPS conversion must be:
- GPST-based (no leap seconds),
- correct across day/month/year boundaries,
- correct across week boundaries.

This conversion is a common place for subtle off-by-one and rounding errors, and it’s where “.008000” can become `...007999897...` as a float.

The important thing is to treat times as “close enough to a millisecond tick” for matching, not to expect exact float decimals.

## Suggested API surface (for the implementing agent)

### Core types

```python
InternalTime: TypeAlias = float
InternalEpoch: TypeAlias = int  # seconds since GPS epoch
```

### Conversion helpers

- ✅ `gps_week_tow_to_abs_seconds(week: int, tow_s: float) -> float`
- ✅ `abs_seconds_to_gps_week_tow(t_abs: float) -> tuple[int, float]`
- ✅ `calendar_to_abs_gps_seconds(year, month, day, hour, minute, second) -> float`
- ✅ `abs_gps_seconds_to_calendar(t_abs: float) -> tuple[int, int, int, int, int, float]`
- ✅ `to_internal(t_abs: float, internal_epoch: int) -> InternalTime`
- ✅ `from_internal(t: InternalTime, internal_epoch: int) -> float`
- ✅ `internal_ms_tick(t: InternalTime) -> int`  (nearest-ms integer key)
- ✅ `create_internal_epoch_from_abs(t_abs: float) -> InternalEpoch`
- ✅ `create_internal_epoch_from_week_tow(week: int, tow_s: float) -> InternalEpoch`

### Parsing outputs

Return `internal_epoch` explicitly from parsing, so all downstream logic uses the same reference.

## Implementation Progress

### ✅ COMPLETED: Foundation Layer

All core conversion functions implemented and tested:

1. **Type aliases:**
   - `InternalTime: TypeAlias = float`
   - `InternalEpoch: TypeAlias = int`

2. **Absolute time axis functions:**
   - ✅ `gps_week_tow_to_abs_seconds(week, tow_s) -> float`
   - ✅ `abs_seconds_to_gps_week_tow(t_abs) -> (week, tow)`
   - ✅ `calendar_to_abs_gps_seconds(year, month, day, hour, minute, second) -> float`
   - ✅ `abs_gps_seconds_to_calendar(t_abs) -> (year, month, day, hour, minute, second)`

3. **Internal time conversion:**
   - ✅ `to_internal(t_abs, internal_epoch) -> InternalTime`
   - ✅ `from_internal(t, internal_epoch) -> float`
   - ✅ `internal_ms_tick(t) -> int`

4. **Epoch creation:**
   - ✅ `create_internal_epoch_from_abs(t_abs) -> InternalEpoch`
   - ✅ `create_internal_epoch_from_week_tow(week, tow_s) -> InternalEpoch`

5. **Test coverage:**
   - ✅ 30 comprehensive unit tests
   - ✅ Round-trip conversion tests
   - ✅ Boundary condition tests (GPS epoch, week boundaries, etc.)
   - ✅ Float precision edge case tests
   - ✅ All tests passing

### 🔄 TODO: Data Structure Integration

Phase 2 work (for next session):

1. **Modify parse_ubx() function:**
   - Extract `internal_epoch` from first NAV-TIMEGPS message
   - Return `(nav_epochs, raw_epochs, internal_epoch)` instead of current tuple
   - Document the contract: internal_epoch must be consistent across all downstream functions

2. **Refactor NavEpoch dataclass:**
   - Replace `gps_tow: float` with `t_gps: InternalTime` (GPS time in internal representation)
   - Keep `clk_bias` and `clk_drift` as seconds (these are relative values, not absolute times)
   - Update `t_rcvr` property: `t_rcvr = t_gps + clk_bias` still holds
   - Store receiver-time in internal representation for consistency

3. **Refactor RawEpoch dataclass:**
   - Replace `rcv_tow: float` and `week: int` with `t_rcv: InternalTime` (receiver time in internal representation)
   - Keep `reset_flag` unchanged
   - Update documentation

4. **Update detect_resets() function:**
   - Adapt to work with InternalTime-based reset times
   - Return `reset_t_internal: list[InternalTime]` instead of receiver-time instants
   - Ensure reset detection still works correctly across week boundaries

5. **Refactor interpolate_clk_bias() function:**
   - Accept `t_rcvr_target: InternalTime` instead of float
   - Accept `reset_t_internal: list[InternalTime]` instead of receiver-time list
   - Internal logic remains similar, but cleaner without week boundary confusion

6. **Update parse_clk_line() function:**
   - Keep parsing calendar time unchanged
   - Convert to InternalTime before returning: return `(t_internal, clock_offset)` instead of `(week, tow, clock_offset)`
   - Requires passing `internal_epoch` to this function

7. **Refactor run() function:**
   - Accept `internal_epoch` from `parse_ubx()`
   - Pass `internal_epoch` to all downstream functions
   - Update epoch matching logic to use `internal_ms_tick()` on InternalTime values
   - Simplify week boundary logic throughout

8. **Update test suite:**
   - Modify existing tests for refactored functions
   - Add integration tests verifying week boundary handling
   - Verify `.clk` epoch matching works correctly across week transitions
   - Verify sorting/interpolation doesn't "jump backwards"

### 🎯 Validation Checklist (for Phase 2)

- [ ] Run on file entirely within a GPS week: outputs match previous behavior (within float noise)
- [ ] Run on dataset spanning GPS week boundary:
  - [ ] `.clk` epoch matching stays correct
  - [ ] Sorting/interpolation doesn't jump backwards
- [ ] Unit tests pass:
  - [ ] `calendar_to_abs_gps_seconds` around day/month/year/week boundaries
  - [ ] `internal_ms_tick` matching for boundary cases (e.g., `...00800000003` vs `...00799999997`)
  - [ ] Reset detection works across week boundaries
  - [ ] Interpolation respects resets in internal time domain
- [ ] Integration tests on real datasets (f9t, m8t) produce equivalent results to previous version
