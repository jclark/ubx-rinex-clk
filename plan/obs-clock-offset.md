# Plan: obs-clock-offset

## Goal

Write a tool (`ubxfixobs.py`) that populates the optional receiver clock offset field in a RINEX observation file, enabling PPP services like CSRS-PPP to report station clock offsets that directly reflect the receiver's GPS time-solution error.

The name complements `ubxfixclk.py`:
- `ubxfixclk.py` — uses UBX data to interpret/fix the PPP `.clk` output
- `ubxfixobs.py` — uses UBX data to augment the `.obs` input with clock offsets

## Background

### Why the old approach (fixobstime.py) failed

The previous implementation tried to modify the epoch timestamps from receiver time `t_R` to estimated GPS time `t_G_est = t_R - clkBias`. This approach is fundamentally broken:

1. **Measurement precision is limited**: The receiver's internal 1 kHz tick means `RXM-RAWX.rcvTow` is quantized to whole milliseconds. While RINEX F11.7 format allows 7 decimal places (100 ns), the underlying data is still 1 ms quantized.

2. **Observable mismatch**: The pseudorange and phase observables are measured at the actual receiver time `t_R`, not at `t_G_est`. Shifting the timestamp without shifting the observables creates an inconsistency.

3. **PPP interpretation**: PPP services expect the epoch timestamp to represent the actual measurement time. Modifying it invalidates the timing relationship between observables and epoch labels.

### The correct approach: populate dT(r) field

RINEX 3.x defines an optional receiver clock offset field `dT(r)` in the epoch record. The intended workflow is:

1. **Keep epoch timestamps unchanged** (they represent receiver time `t_R`)
2. **Populate the dT(r) field** with the receiver's real-time clock bias estimate
3. **Set `RCV CLOCK OFFS APPL` to 0** (offset is reported but NOT applied to observables)

When PPP processes this file:
- It sees `t_R` as the epoch label and `dT(r)` as the receiver's estimate of `t_R - t_G_est`
- The PPP station clock estimate becomes approximately `t_G_est - t_G_true`
- This equals `δ_PPP - clkBias`, the GPS time-solution error that drives PPS timing error

## RINEX 3.x Format Specification

### Epoch record format (from RINEX 3.05 Table A3)

```
DESCRIPTION                                      FORMAT
Record identifier: >                             A1
Epoch: year (4 digits)                          1X,I4
       month, day, hour, min (two digits each)  4(1X,I2.2)
       seconds                                  F11.7
Epoch flag (0=OK, 1=power failure, >1=special)  2X,I1
Number of satellites observed                   I3
(reserved)                                      6X
Receiver clock offset (seconds, optional)       F15.12
```

### Column positions (1-indexed)

| Columns  | Width | Content                    | Format  |
|----------|-------|----------------------------|---------|
| 1        | 1     | Record ID `>`              | A1      |
| 2        | 1     | space                      |         |
| 3-6      | 4     | Year                       | I4      |
| 7        | 1     | space                      |         |
| 8-9      | 2     | Month                      | I2.2    |
| 10       | 1     | space                      |         |
| 11-12    | 2     | Day                        | I2.2    |
| 13       | 1     | space                      |         |
| 14-15    | 2     | Hour                       | I2.2    |
| 16       | 1     | space                      |         |
| 17-18    | 2     | Minute                     | I2.2    |
| 19       | 1     | space                      |         |
| 20-30    | 11    | Seconds                    | F11.7   |
| 31-32    | 2     | spaces                     |         |
| 33       | 1     | Epoch flag                 | I1      |
| 34-36    | 3     | Number of satellites       | I3      |
| 37-42    | 6     | Reserved (spaces)          | 6X      |
| 43-57    | 15    | Receiver clock offset      | F15.12  |

**Example current epoch line (no clock offset):**
```
> 2025 12 17 08 14 06.0080000  0 36
```

**Example with clock offset populated:**
```
> 2025 12 17 08 14 06.0080000  0 36       0.000123456789
```

### RCV CLOCK OFFS APPL header

| Format | Description |
|--------|-------------|
| I6     | `0` = offset reported in epoch records but NOT applied to observables |
|        | `1` = offset has been applied to epoch, pseudorange, and phase |

Position: Insert before `END OF HEADER` if not present. Format:
```
     0                                                      RCV CLOCK OFFS APPL
```
(Value right-justified in columns 1-6, label in columns 61-80)

## Implementation Details

### Functions to reuse from ubxfixclk.py

The following can be imported directly:

```python
from ubxfixclk import (
    # Data structures
    NavEpoch,
    RawEpoch,
    InternalTime,
    InternalEpoch,

    # Core parsing and interpolation
    parse_ubx,
    detect_resets,
    interpolate_clk_bias,

    # Time conversions
    calendar_to_gps_tow,
    gps_tow_to_calendar,
    week_tow_to_internal,
    from_internal,
    create_internal_epoch_from_week_tow,
)
```

### Key algorithms

#### 1. Epoch line parsing

Parse the fixed-width fields from the epoch line:
```python
def parse_epoch_line(line: str) -> tuple[int, int, int, int, int, float, int, int, str]:
    """Parse RINEX epoch line.

    Returns: (year, month, day, hour, minute, second, flag, num_sats, rest_of_line)
    """
    assert line[0] == '>'
    year = int(line[2:6])
    month = int(line[7:9])
    day = int(line[10:12])
    hour = int(line[13:15])
    minute = int(line[16:18])
    second = float(line[19:30])
    flag = int(line[32:33])
    num_sats = int(line[33:36])
    rest = line[36:]  # May contain existing clock offset or trailing content
    return year, month, day, hour, minute, second, flag, num_sats, rest
```

#### 2. Epoch line formatting with clock offset

```python
def format_epoch_line(
    year: int, month: int, day: int,
    hour: int, minute: int, second: float,
    flag: int, num_sats: int,
    clock_offset: float | None,
) -> str:
    """Format RINEX epoch line with optional clock offset.

    Clock offset is formatted as F15.12 (15 chars, 12 decimal places).
    """
    base = f"> {year:4d} {month:02d} {day:02d} {hour:02d} {minute:02d} {second:11.7f}  {flag:1d}{num_sats:3d}"
    if clock_offset is not None:
        # 6 reserved spaces + F15.12 clock offset
        return base + f"      {clock_offset:15.12f}"
    else:
        return base
```

#### 3. Matching RINEX epochs to UBX data

The RINEX epoch timestamps come from `RXM-RAWX.rcvTow` (receiver time, quantized to ms). To interpolate `clkBias`:

1. Convert RINEX calendar time → GPS week/TOW → InternalTime
2. The RINEX timestamp represents measurement epoch receiver time `t_R(meas)`
3. Interpolate `clkBias(t_R)` at the nav epoch closest to this measurement time
4. Handle the measurement-vs-nav offset (F9T: ~8ms, M8T: ~0ms)

The existing logic in `ubxfixclk.py` handles this via `choose_measurement_epoch_offset()`, but for this tool we simplify: the measurement epoch receiver time IS the RINEX timestamp, and we interpolate `clkBias` directly at that receiver time (since nav epochs are at 1 Hz and measurement epochs are within ~10ms of them).

#### 4. Header modification

```python
def ensure_rcv_clock_offs_header(lines: list[str]) -> list[str]:
    """Ensure RCV CLOCK OFFS APPL header is present with value 0."""
    has_header = False
    end_idx = None

    for i, line in enumerate(lines):
        if "RCV CLOCK OFFS APPL" in line:
            has_header = True
            # Ensure value is 0 (not 1)
            lines[i] = "     0                                                      RCV CLOCK OFFS APPL\n"
        if "END OF HEADER" in line:
            end_idx = i
            break

    if not has_header and end_idx is not None:
        # Insert before END OF HEADER
        new_line = "     0                                                      RCV CLOCK OFFS APPL\n"
        lines.insert(end_idx, new_line)

    return lines
```

### Handling edge cases

#### Week rollovers

The RINEX timestamps and UBX data may span a GPS week boundary. The `InternalTime` representation in `ubxfixclk.py` handles this by using an offset from `internal_epoch` (integer seconds since GPS epoch). All comparisons and interpolations use `InternalTime`, making week rollovers transparent.

#### ±1 ms clock resets

The receiver applies discrete ±1 ms steps to keep `clkBias` bounded. These are detected by:
- `RXM-RAWX.recStat` reset flag (bit 1)
- ~1 ms discontinuities in `t_R(nav) = gpsTow + clkBias`

The `detect_resets()` function identifies reset boundaries. The `interpolate_clk_bias()` function segments the interpolation to avoid interpolating across resets.

#### Missing nav epochs

If a nav epoch is missing (e.g., receiver briefly lost lock), `interpolate_clk_bias()` falls back to single-sample propagation using `clkDrift`. If no safe interpolation is possible, it raises `ValueError` and we emit a warning, leaving the clock offset field blank for that epoch.

## Work Breakdown

### 0. (Preliminary) Refactor ubxfixclk.py for reuse

Before creating `ubxfixobs.py`, refactor `ubxfixclk.py` to maximize code reuse:

**Option A: Direct import (simpler)**
Keep all shared code in `ubxfixclk.py` and import from it. This works if:
- `ubxfixclk.py` remains the "primary" module
- No circular dependencies arise

**Option B: Extract shared module (cleaner)**
Create `ubxlib.py` containing shared functionality:
```python
# ubxlib.py - Shared UBX parsing and time utilities

# Data structures
NavEpoch, RawEpoch, InternalTime, InternalEpoch

# UBX parsing
parse_ubx()

# Clock reset detection
detect_resets()

# Clock bias interpolation
interpolate_clk_bias()

# Time conversions
calendar_to_gps_tow()
gps_tow_to_calendar()
week_tow_to_internal()
from_internal()
create_internal_epoch_from_week_tow()
create_internal_epoch_from_abs()

# Constants
GPS_EPOCH_YEAR, GPS_EPOCH_MONTH, GPS_EPOCH_DAY
SECONDS_PER_WEEK, SECONDS_PER_DAY
DISCONTINUITY_THRESHOLD, DISCONTINUITY_MAX
```

Then both `ubxfixclk.py` and `ubxfixobs.py` import from `ubxlib.py`.

**Recommendation**: Start with Option A (direct import). If the dependency becomes awkward, refactor to Option B later.

**Refactoring checklist for Option A:**
- [ ] Ensure all functions in `ubxfixclk.py` that `ubxfixobs.py` needs are module-level (not nested)
- [ ] Verify `interpolate_clk_bias()` cache doesn't cause issues when called from different modules
- [ ] Add `__all__` to `ubxfixclk.py` to document the public API
- [ ] Run existing tests to confirm no regressions

### 1. Create ubxfixobs.py scaffold

```python
#!/usr/bin/env python3
"""Populate RINEX observation file with receiver clock offsets.

Uses UBX NAV-CLOCK/NAV-TIMEGPS data to populate the optional dT(r) field
in RINEX observation epoch records, enabling PPP station clock to directly
reflect GPS time-solution error.
"""

import argparse
import sys
from typing import TextIO, BinaryIO

from ubxfixclk import (
    # Data structures
    NavEpoch,
    RawEpoch,
    InternalTime,
    InternalEpoch,
    # Core functions
    parse_ubx,
    detect_resets,
    interpolate_clk_bias,
    # Time conversions
    calendar_to_gps_tow,
    week_tow_to_internal,
)

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Add receiver clock offsets to RINEX observation file"
    )
    parser.add_argument("ubx_file", help="Input .ubx file")
    parser.add_argument("obs_file", help="Input .obs RINEX file")
    parser.add_argument(
        "-o", "--output",
        help="Output .obs file (default: stdout)"
    )
    args = parser.parse_args()

    # Implementation here
```

### 2. Implement RINEX processing

- Read input `.obs` file into memory (lines)
- Parse UBX file to get nav_epochs, raw_epochs, internal_epoch
- Detect resets
- Process header: ensure `RCV CLOCK OFFS APPL` is present with value 0
- Process each epoch line:
  - Parse calendar time
  - Convert to InternalTime
  - Interpolate clkBias
  - Format line with clock offset
- Write output

### 3. Add unit tests

Create `tests/test_ubxfixobs.py`:

```python
def test_parse_epoch_line():
    """Test parsing of RINEX epoch lines."""
    line = "> 2025 12 17 08 14 06.0080000  0 36"
    year, month, day, hour, minute, second, flag, num_sats, rest = parse_epoch_line(line)
    assert (year, month, day) == (2025, 12, 17)
    assert (hour, minute) == (8, 14)
    assert abs(second - 6.008) < 1e-7
    assert flag == 0
    assert num_sats == 36

def test_format_epoch_line_with_offset():
    """Test formatting epoch line with clock offset."""
    line = format_epoch_line(2025, 12, 17, 8, 14, 6.008, 0, 36, 0.000123456789)
    assert "0.000123456789" in line
    assert line.startswith("> 2025 12 17 08 14")

def test_header_insertion():
    """Test RCV CLOCK OFFS APPL header insertion."""
    lines = [
        "     3.04           OBSERVATION DATA    M: Mixed            RINEX VERSION / TYPE\n",
        "                                                            END OF HEADER\n",
    ]
    result = ensure_rcv_clock_offs_header(lines)
    assert any("RCV CLOCK OFFS APPL" in line for line in result)
    assert result[-1].strip().endswith("END OF HEADER")

def test_clock_offset_matches_ubxfixclk():
    """Verify clock offsets match those derived in ubxfixclk.py."""
    # Use test fixtures from test_ubxfixclk.py
    # Compare interpolated clkBias values
    pass
```

### 4. Manual validation with M8T test file

**Before any Makefile changes**, validate with a single M8T observation file:

```bash
# Generate a test .fixobs from M8T data
python ubxfixobs.py data/m8t.20251217.ubx data/m8t.20251217.obs -o data/m8t.20251217.fixobs

# Verify the output:
# 1. Check that epoch lines have clock offsets populated
head -50 data/m8t.20251217.fixobs | grep "^>"

# 2. Check RCV CLOCK OFFS APPL header is present
grep "RCV CLOCK OFFS APPL" data/m8t.20251217.fixobs

# 3. Submit to CSRS-PPP and compare station clock to ubxfixclk.py output
```

Only proceed to Makefile integration after confirming:
- Output is valid RINEX (CSRS-PPP accepts it without errors)
- Station clock in PPP output matches `ubxfixclk.py` result (within expected tolerance)

### 5. Integration with Makefile (after validation)

Add target to generate `.obs` files with clock offsets:
```makefile
%.fixobs: %.obs %.ubx
	python ubxfixobs.py $*.ubx $< -o $@
```

The `.fixobs` extension mirrors the relationship: input `.obs` → output `.fixobs` (fixed obs).

### 6. Validation checklist

- [ ] Output is valid RINEX 3.x (parseable by standard tools)
- [ ] Clock offsets match `clkBias` values from `NAV-CLOCK`
- [ ] Week rollovers handled correctly
- [ ] ±1 ms resets don't cause interpolation errors
- [ ] Header `RCV CLOCK OFFS APPL` is correctly inserted/updated
- [ ] Works with both F9T and M8T receiver data
- [ ] Epochs with interpolation failures have blank clock offset (with warning)

## Expected PPP Behavior

After processing a `.obs` file with this tool:

1. Submit to CSRS-PPP (or similar service)
2. The PPP station clock estimate should reflect `t_G_est - t_G_true`:
   - Removes the ~1 ms quantization structure from receiver time
   - Shows the receiver's GPS time-solution error directly
   - The `.clk` file can be used as-is for further analysis

3. The resulting station clock should match:
   ```
   station_clock ≈ δ_PPP - clkBias = (t_R - t_G_true) - (t_R - t_G_est) = t_G_est - t_G_true
   ```

This is the same quantity computed by `ubxfixclk.py`, but obtained directly from PPP without post-processing the `.clk` file.

## Relationship to ubxfixclk.py

| Aspect | ubxfixclk.py | ubxfixobs.py |
|--------|--------------|--------------|
| Input | `.ubx` + `.clk` (PPP output) | `.ubx` + `.obs` (pre-PPP) |
| Output | Time-solution error per epoch | Modified `.obs` with clock offsets |
| When to use | After PPP processing | Before PPP processing |
| Purpose | Compute `t_G_est - t_G_true` from PPP result | Enable PPP to report `t_G_est - t_G_true` directly |

**Workflow options:**

1. **Post-process with ubxfixclk.py** (current):
   ```
   .ubx → convbin → .obs → CSRS-PPP → .clk → ubxfixclk.py → timing error
   ```

2. **Pre-process with ubxfixobs.py** (new):
   ```
   .ubx → convbin → .obs → ubxfixobs.py → .fixobs → CSRS-PPP → timing error in .clk directly
   ```

Both should yield equivalent results for the GPS time-solution error.

## Sign Convention

The clock offset `dT(r)` in RINEX is defined as:
```
dT(r) = t_R - t_G_est = clkBias
```

This matches the sign of `NAV-CLOCK.clkBias`. The value inserted should be the interpolated `clkBias` directly from `interpolate_clk_bias()`.

Note: PPP services may use different sign conventions in their output. Verify with test data that the resulting station clock has the expected sign and magnitude.

## Status / Notes

- 2025-12-27 experiment: submitted a clock-offset-augmented observation file to CSRS-PPP. The returned RINEX clock was identical to the baseline run apart from header metadata, indicating CSRS-PPP ignored the per-epoch receiver clock offsets. Their station clock still shows the ~0.56 ms receiver-time bias, so post-processing with `ubxfixclk.py` remains necessary.
