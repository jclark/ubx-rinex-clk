# Plan: ubxfixclk.py

## Purpose

Compute PPS timing error by combining:
- PPP clock solution (`.clk` file) providing clock offset at measurement epochs
- UBX binary data providing the receiver's real-time clock bias estimate

## Background

### Time Scales

Three time scales are relevant:

- **Receiver time (`t_R`)**: The receiver's internal clock, expressed as time-of-week in seconds. This is what timestamps the raw measurements.

- **Estimated GPS time (`t_G_est`)**: The receiver's real-time estimate of true GPS time, derived from its navigation solution.

- **True GPS time (`t_G_true`)**: Actual GPS time, determined post-hoc by PPP processing.

### Clock Offsets

The receiver reports `clkBias` in NAV-CLOCK messages:
```
clkBias = t_R - t_G_est
```

PPP processing produces a `.clk` file containing `clock_offset` at each measurement epoch:
```
clock_offset = t_R - t_G_true
```

### PPS Timing Error

The receiver generates PPS pulses when its estimated GPS time equals an integer second (`t_G_est = N`).

The PPS timing error is how far true GPS time is from that integer second when PPS fires:
```
t_R(PPS) = N + clkBias       (from clkBias = t_R - t_G_est, with t_G_est = N)
t_G_true(PPS) = t_R - clock_offset
error = t_G_true - N = (N + clkBias) - clock_offset - N = clkBias - clock_offset
```

Or equivalently, the GPS estimation error at any instant is:
```
t_G_est - t_G_true = clock_offset - clkBias
```

This estimation error, evaluated at measurement epochs, tells us how wrong the receiver's real-time GPS estimate is—which directly determines PPS error.

## Design Decisions

### Time Representation

Use an **internal epoch** approach:
- Reference point: first NAV-TIMEGPS message (week + iTOW), rounded down to an integer second, expressed as seconds since GPS epoch (1980-01-06 00:00:00)
- All times represented as `float64` offsets from this reference
- Precision for typical observation durations:
  - 1 day: ~10 picoseconds
  - 1 week: ~70 picoseconds

This provides sub-nanosecond precision for observation files up to ~1 week.

### Algorithm

Iterate over `.clk` epochs (measurement times):
- For each `.clk` epoch at receiver time `t_R`:
  - `clock_offset` is given directly by the `.clk` file
  - Interpolate `clkBias` from UBX nav data at the same `t_R`
  - Compute: `error = clkBias - clock_offset`

This approach works directly with the measurement times where `clock_offset` is defined.

Note: The output represents clock estimation error at measurement epochs (typically ~8ms offset from integer seconds), not at the exact PPS instant. For statistical characterization of PPS accuracy over a session, this is equivalent—the consistent phase offset introduces no bias, and any sub-nanosecond drift-related differences average out over many samples.

## Command-Line Interface

```
usage: ubxfixclk.py [-h] ubx_file clk_file

Compute PPS timing error from UBX and PPP clock data.

positional arguments:
  ubx_file    Input .ubx file
  clk_file    Input .clk file from PPP (RINEX clock format)

options:
  -h, --help  show this help message and exit
```

Output is JSON Lines to stdout, one object per measurement epoch.

## Output Format

Each line is a JSON object with:

- `interval`: Time interval in seconds between when the PPS was emitted and true GPS time (float)
- `tRead`: RFC3339 timestamp string of the measurement time

Example:
```json
{"interval": -1.234567e-08, "tRead": "2025-12-17T12:34:56.008000Z"}
{"interval": -1.345678e-08, "tRead": "2025-12-17T12:34:57.008000Z"}
```

## Program Structure

### Entry Point

```python
def main(argv: list[str]) -> None:
    """Main entry point. Parses arguments and orchestrates the workflow."""
    ...

if __name__ == "__main__":
    main(sys.argv[1:])
```

The `main` function receives the argument vector (excluding the program name), making it directly testable without mocking `sys.argv`.

### Run Function

```python
def run(ubx_file: BinaryIO, clk_file: TextIO, output: TextIO) -> None:
    """Process UBX and CLK data, write JSON Lines output."""
    ...
```

The `main` function parses arguments, opens the files, and calls `run` with the open file handles. This separates I/O setup from processing logic, allowing `run` to be tested with in-memory streams.

### Data Structures

```python
from typing import TypeAlias

InternalTime: TypeAlias = float
"""Offset in seconds from the internal epoch (a float64)."""

@dataclass
class NavEpoch:
    """Navigation epoch from NAV-CLOCK and NAV-TIMEGPS."""
    t_gps: InternalTime   # GPS time estimate (from NAV-TIMEGPS: week, iTOW, fTOW)
    t_rcvr: InternalTime  # Receiver time = t_gps + clkBias
    clk_drift: float      # Clock drift in seconds/second

@dataclass
class RawEpoch:
    """Raw measurement epoch from RXM-RAWX."""
    t: InternalTime    # Measurement time (rcvTow)
    reset_flag: bool   # Clock reset indicator from recStat bit 1
```

### parse_ubx

```python
def parse_ubx(ubx_file: BinaryIO) -> tuple[int, list[NavEpoch], list[RawEpoch]]:
    """Parse UBX file and extract timing data.

    Returns:
        Tuple containing:
        - internal_epoch: Integer seconds since GPS epoch (1980-01-06 00:00:00),
          derived from the first NAV-TIMEGPS (week + iTOW) rounded to an integer second
        - nav_epochs: List of NavEpoch with times relative to internal_epoch
        - raw_epochs: List of RawEpoch with times relative to internal_epoch
    """
    ...
```

The internal epoch is computed from the first NAV-TIMEGPS message (week + iTOW), rounded down to an integer second, then expressed as seconds since GPS epoch. All subsequent times in both UBX and CLK parsing are represented as `float64` offsets from this reference.

### detect_resets

```python
def detect_resets(
    nav_epochs: list[NavEpoch],
    raw_epochs: list[RawEpoch],
) -> list[InternalTime]:
    """Detect clock resets from navigation and raw epoch data.

    Returns:
        List of internal times at which clock resets occurred.
    """
    ...
```

### parse_clk_line

```python
def parse_clk_line(line: str, internal_epoch: int) -> tuple[InternalTime, float]:
    """Parse an AR line from the CLK file.

    Args:
        line: A line starting with "AR" from the CLK file
        internal_epoch: Reference epoch in seconds since GPS epoch

    Returns:
        Tuple of (t_measure, clock_offset) where:
        - t_measure: InternalTime of the measurement
        - clock_offset: Clock offset in seconds (float64)
    """
    ...
```

### interpolate_clk_bias

```python
def interpolate_clk_bias(
    t_rcvr_target: InternalTime,
    nav_epochs: list[NavEpoch],
    resets: list[InternalTime],
) -> float:
    """Interpolate clock bias at a receiver time.

    Clock bias is defined as t_rcvr - t_gps.

    Uses binary search to find NavEpochs bracketing t_rcvr_target by their
    t_rcvr values. Then uses two-sample linear interpolation when possible,
    falling back to one-sample propagation using clk_drift when a reset
    boundary is crossed.

    Algorithm:
    1. Binary search nav_epochs by t_rcvr to find bracketing samples
    2. Check if each candidate crosses a reset
    3. If both usable and no reset in between: two-sample linear interpolation
    4. Otherwise: one-sample propagation using clk_drift

    Args:
        t_rcvr_target: Receiver time at which to interpolate
        nav_epochs: List of navigation epochs (sorted by t_rcvr)
        resets: Sorted list of reset times

    Returns:
        Interpolated clock bias (t_rcvr - t_gps) in seconds

    Raises:
        ValueError: If no safe interpolation is possible (both sides cross resets)
    """
    ...
```

### compute_corrected_delta

```python
def compute_corrected_delta(
    nav_epochs: list[NavEpoch],
    resets: list[InternalTime],
    t_measure: InternalTime,
    clock_offset: float,
) -> float:
    """Compute the corrected delta (PPS error) for a measurement epoch.

    Args:
        nav_epochs: List of navigation epochs
        resets: List of reset times
        t_measure: Time of the CLK measurement (receiver time)
        clock_offset: Clock offset from CLK file (t_rcvr - t_gps_true)

    Returns:
        PPS error: clk_bias - clock_offset
        where clk_bias = t_rcvr - t_gps_est (interpolated from nav_epochs)

    Raises:
        ValueError: If interpolation fails (propagated from interpolate_clk_bias)
    """
    clk_bias = interpolate_clk_bias(t_measure, nav_epochs, resets)
    return clk_bias - clock_offset
```

### write_output_line

```python
def write_output_line(
    internal_epoch: int,
    t_measure: InternalTime,
    corrected_delta: float,
    output: TextIO,
) -> None:
    """Write a JSON line to output.

    Args:
        internal_epoch: Reference epoch in seconds since GPS epoch
        t_measure: Time of the measurement
        corrected_delta: The computed PPS error
        output: Output stream
    """
    ...
```

### process_clk_file

```python
def process_clk_file(
    nav_epochs: list[NavEpoch],
    resets: list[InternalTime],
    internal_epoch: int,
    clk_file: TextIO,
    output: TextIO,
) -> None:
    """Parse CLK file and compute PPS errors, writing JSON Lines to output.

    For each AR line in the CLK file:
    1. parse_clk_line → t_measure, clock_offset
    2. compute_corrected_delta → corrected_delta
    3. write_output_line
    """
    ...
```

The `run` function orchestrates:
1. `parse_ubx` → internal_epoch, nav_epochs, raw_epochs
2. `detect_resets` → resets
3. `process_clk_file` → writes output

## Dependencies

Runtime:
- Python standard library only (struct, sys, json, dataclasses, argparse, datetime)

Development:
- pytest, mypy, ruff (same as fixobstime.py)

## Test Coverage

**GPS time conversion tests**:
- `gps_seconds_to_datetime` with known values
- Round-trip consistency with internal epoch calculations

**`parse_ubx` tests**:
- Parse NAV-CLOCK and NAV-TIMEGPS messages
- Verify internal_epoch calculation (first NAV-TIMEGPS rounded to integer second)
- Verify NavEpoch t_gps and t_rcvr are correct offsets from internal_epoch
- Parse RXM-RAWX and verify RawEpoch extraction

**`detect_resets` tests**:
- No resets: continuous sequence → empty list
- Reset flag in RawEpoch → reset time in list
- ≈±1 ms discontinuity in nav data → reset time in list
- Multiple resets

**`parse_clk_line` tests**:
- Parse AR line with known epoch and clock_offset
- Verify t_measure is correct offset from internal_epoch
- Handle various clock_offset magnitudes and signs

**`interpolate_clk_bias` tests**:
- Normal two-sample interpolation between nav epochs
- One-sample propagation when reset boundary crossed
- Raise ValueError when both sides cross resets
- Edge cases at start/end of nav data

**`compute_corrected_delta` tests**:
- Verify formula: clk_bias - clock_offset
- Propagates ValueError from interpolate_clk_bias

**`write_output_line` tests**:
- Verify JSON format with interval and tRead fields
- Verify tRead is RFC3339 format

**`process_clk_file` tests**:
- End-to-end with synthetic nav_epochs and clk lines
- Skips non-AR lines
- Handles errors gracefully

**Integration tests**:
- End-to-end with actual F9T/M8T data
- Verify JSON Lines output format

## Implementation Steps

### Step 1: Create skeleton with argument parsing

- Create `ubxfixclk.py` with argparse setup
- Implement `main(argv)` that parses arguments and opens files
- Implement `run(ubx_file, clk_file, output)` stub
- Verify: `python ubxfixclk.py --help` works

### Step 2: Implement GPS time utilities

- Implement `gps_seconds_to_datetime(gps_seconds: int) -> datetime`
  - Convert seconds since GPS epoch to datetime
- Implement `datetime_to_rfc3339(dt: datetime, frac_seconds: float) -> str`
  - Format as RFC3339 string with microsecond precision
- Write unit tests
- Verify: `make test` passes

### Step 3: Implement `parse_ubx`

- Define `NavEpoch` and `RawEpoch` dataclasses
- Implement UBX message parsing (sync, class, id, length, payload)
- Extract NAV-CLOCK, NAV-TIMEGPS, RXM-RAWX fields
- Compute internal_epoch from first NAV-TIMEGPS (week + iTOW → GPS seconds, rounded down)
- Return (internal_epoch, nav_epochs, raw_epochs)
- Write unit tests
- Verify: `make test` passes

### Step 4: Implement `detect_resets`

- Detect resets from RawEpoch reset flags
- Detect ≈±1 ms discontinuities in NavEpoch t_rcvr sequence
- Return sorted list of reset times (as InternalTime)
- Write unit tests
- Verify: `make test` passes

### Step 5: Implement `parse_clk_line`

- Parse AR line format: `AR <station> YYYY MM DD HH MM SS.SSSSSS  2  <offset>  <sigma>`
- Convert calendar time to GPS seconds, then to InternalTime offset
- Return (t_measure, clock_offset)
- Write unit tests
- Verify: `make test` passes

### Step 6: Implement `interpolate_clk_bias`

- Binary search nav_epochs by t_rcvr to find bracketing samples
- Check reset boundaries for each candidate
- Two-sample linear interpolation when both usable
- One-sample propagation using clk_drift when reset crossed
- Raise ValueError if no safe interpolation possible
- Write unit tests
- Verify: `make test` passes

### Step 7: Implement `compute_corrected_delta` and `write_output_line`

- `compute_corrected_delta`: call interpolate_clk_bias, return clk_bias - clock_offset
- `write_output_line`: format JSON with interval and tRead, write to output
- Write unit tests
- Verify: `make test` passes

### Step 8: Implement `process_clk_file`

- Iterate over clk_file lines
- Skip non-AR lines
- For each AR line: parse, compute delta, write output
- Handle ValueError from interpolation (skip epoch, warn to stderr)
- Write unit tests
- Verify: `make test` passes

### Step 9: Wire together and integration test

- Implement `run()` to orchestrate full workflow
- Test end-to-end with F9T and M8T data
- Verify JSON Lines output format
- Verify: `make check` passes

## Example Output

For F9T (timing receiver):
```json
{"interval": -1.234567e-08, "tRead": "2025-12-17T12:34:56.008000Z"}
{"interval": -1.345678e-08, "tRead": "2025-12-17T12:34:57.008000Z"}
```

The `interval` values should be tens of nanoseconds for a well-functioning timing receiver. Negative means the receiver's GPS estimate is ahead of true GPS time (PPS fires early).

