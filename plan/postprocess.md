# Plan: pps_error.py

## Purpose

Write a Python program that computes PPS timing error by combining:
- UBX logs (for receiver clock bias `clkBias`)
- PPP clock solution (`.clk` file, providing `δ_PPP`)

The output is the PPS error for each integer GPS second, representing how wrong the receiver's real-time PPS was relative to true GPS time. This assumes the application has already compensated for quantization error (`qErr` from `TIM-TP`).

## Background

From `summary.md`:
- The receiver fires PPS when its estimated GPS time `t_G_est = N` (an integer second)
- At that instant, receiver time is `t_R(PPS) = N + clkBias(PPS)`
- PPP gives us `δ_PPP = t_R - t_G_true`, the offset between receiver time and true GPS time
- True GPS time at PPS is: `t_G_true(PPS) = t_R(PPS) - δ_PPP(PPS)`
- PPS error: `ε = t_G_true(PPS) - N = clkBias(PPS) - δ_PPP(PPS)`

If ε > 0: PPS is late (true GPS time has already passed N when PPS fires)
If ε < 0: PPS is early (true GPS time hasn't reached N yet when PPS fires)

## Usage

```
python pps_error.py <input.ubx> <input.clk> > pps_errors.txt
```

- `<input.ubx>`: u-blox binary file containing NAV-CLOCK, NAV-TIMEGPS, RXM-RAWX
- `<input.clk>`: RINEX clock file from PPP (e.g., CSRS-PPP `.clk` output)
- Output: one floating-point number per line (PPS error in seconds)

## Output Format

One floating-point number per line to stdout:
```
-0.000001234
-0.000001235
...
```

Each line is the PPS error in seconds for consecutive integer GPS seconds. Negative means PPS is early; positive means PPS is late.

## Algorithm Overview

For each integer GPS second N covered by both the UBX and .clk data:
1. Find nav samples bracketing `gpsTow = N` (the receiver's estimated GPS time)
2. Interpolate `t_R(PPS)` from `(gpsTow, t_R)` pairs at `gpsTow = N`
3. Interpolate `δ_PPP` at `t_R(PPS)` from .clk data
4. Compute PPS error: `ε = t_R(PPS) - δ_PPP(t_R(PPS)) - N`

This avoids approximating `t_R ≈ N` and naturally handles the nav↔meas epoch offset.

## Processing Steps

### 1. UBX Parsing (reuse from fixobstime.py)

Parse the binary .ubx file to extract:
- **NAV-TIMEGPS**: `iTOW` (ms) + `fTOW` (ns) → `gpsTow` (seconds)
- **NAV-CLOCK**: `iTOW` (ms), `clkB` (ns), `clkD` (ns/s) → `clkBias`, `clkDrift`
- **RXM-RAWX**: `rcvTow` (seconds), clock reset flag

Reuse `parse_ubx()` from `fixobstime.py` directly.

### 2. Handle Clock Resets (reuse from fixobstime.py)

Reuse `detect_resets()` from `fixobstime.py`, applied to the NavEpoch and RawEpoch lists from step 1.

Clock resets create discontinuities in receiver time. The interpolation must not span reset boundaries.

### 3. Parse .clk File

Parse RINEX clock file (version 3.00) to extract station clock offsets:

Header:
- Skip until `END OF HEADER`
- Note station name from `SOLN STA NAME / NUM` line

Data lines format:
```
AR <station> YYYY MM DD HH MM SS.SSSSSS  2  <offset>  <sigma>
```

Extract:
- Epoch time (calendar) → convert to GPS week + time-of-week
- Clock offset `δ_PPP` in seconds (the large floating-point value, e.g., `8.423e-03`)
- Optional: sigma (uncertainty)

**Important**: The .clk epoch labels are the RINEX epoch tags (numerically the `rcvTow` you fed PPP), so we treat them as `t_R` for interpolation. Don't be confused by the header's `TIME SYSTEM ID GPS` - those epoch labels are receiver time, not true GPS time.

### 4. Build Interpolation Functions

Two interpolation functions are needed:

```python
def interpolate_t_R_at_pps(gpsTow_target: float, nav_epochs: list[NavEpoch], reset_tR: list[float]) -> float
def interpolate_ppp_offset(t_R: float, clk_epochs: list[ClkEpoch], reset_tR: list[float]) -> float
```

**`interpolate_t_R_at_pps`**: Given a target `gpsTow = N` (integer second), find bracketing nav samples and linearly interpolate `t_R` from `(gpsTow, t_R)` pairs. This gives us `t_R(PPS)` - the receiver time when PPS fires. Reject any bracket where the two t_R endpoints span a reset (i.e., a ~1 ms discontinuity in t_R lies between them).

**`interpolate_ppp_offset`**: Given `t_R(PPS)`, interpolate `δ_PPP` from the .clk data. The .clk epoch times are the independent variable (measurement-epoch phase from RINEX). Since .clk files typically have 1-second spacing, linear interpolation between samples is appropriate. Reject if a `reset_tR` lies strictly between the two bracketing .clk epochs. For edges (start/end of data), skip rather than extrapolate.

### 5. Determine PPS Epochs

Find the range of integer GPS seconds to iterate:
- From UBX: first and last `gpsTow` values from nav epochs
- `N_start = ceil(min(gpsTow))`, `N_end = floor(max(gpsTow))`
- Candidate N: all integer seconds in `[N_start, N_end]`
- For each N, after computing `t_R(PPS)`, check if it lies within the .clk time span before attempting δ_PPP interpolation

### 6. Compute PPS Error

For each integer GPS second N in the range:

1. **Interpolate t_R(PPS) at gpsTow = N**:
   - Use `interpolate_t_R_at_pps(N, nav_epochs, reset_tR)`
   - Find nav samples bracketing `gpsTow = N` and interpolate `t_R` from `(gpsTow, t_R)` pairs
   - This gives the receiver time when PPS fires (when the receiver believes `t_G_est = N`)

2. **Interpolate δ_PPP at t_R(PPS)**:
   - Use `interpolate_ppp_offset(t_R(PPS), clk_epochs, reset_tR)`
   - The .clk epochs are at measurement times (e.g., N+0.008 for F9T, N-0.001 for M8T)
   - Interpolation bridges the gap between PPS and measurement epochs

3. **Compute error**:
   - `ε = t_R(PPS) - δ_PPP(t_R(PPS)) - N`
   - This is equivalent to `t_G_true(PPS) - N` since `t_G_true = t_R - δ_PPP`

4. **Skip if reset boundary crossed**:
   - If either interpolation fails due to reset boundaries, skip this PPS epoch
   - Emit warning to stderr

### 7. Output Results

Write to stdout:
- One line per PPS: error in seconds as a floating-point number
- No header, no other columns - just the error value

## Data Structures

```python
@dataclass
class NavEpoch:
    """Reuse from fixobstime.py"""
    iTOW_ms: int
    gpsTow: float
    clkBias: float
    clkDrift: float
    prev_rcvTow: float

    @property
    def t_R(self) -> float:
        return self.gpsTow + self.clkBias

@dataclass
class RawEpoch:
    """Reuse from fixobstime.py"""
    rcvTow: float
    reset_flag: bool

@dataclass
class ClkEpoch:
    """PPP clock solution epoch."""
    t_R: float      # Receiver time (seconds-of-week)
    week: int       # GPS week
    delta_ppp: float  # Clock offset δ_PPP in seconds
    sigma: float    # Uncertainty in seconds (optional)
```

## Program Structure

```python
# Reuse from fixobstime.py
from fixobstime import (
    NavEpoch,
    RawEpoch,
    parse_ubx,
    detect_resets,
    calendar_to_gps_tow,
    gps_tow_to_calendar,
    SECONDS_PER_WEEK,
)

@dataclass
class ClkEpoch:
    t_R: float
    week: int
    delta_ppp: float
    sigma: float

def parse_clk(clk_stream: TextIO) -> list[ClkEpoch]:
    """
    Parse RINEX clock file to extract station clock offsets.
    Returns list of ClkEpoch sorted by time.
    """

def interpolate_t_R_at_pps(
    gpsTow_target: float,
    nav_epochs: list[NavEpoch],
    reset_tR: list[float],
) -> float:
    """
    Interpolate receiver time t_R at which gpsTow = gpsTow_target.
    Uses (gpsTow, t_R) pairs from nav epochs.
    Raises ValueError if the bracketing t_R endpoints span a reset.
    """

def interpolate_ppp_offset(
    t_R: float,
    clk_epochs: list[ClkEpoch],
    reset_tR: list[float],
) -> float:
    """
    Interpolate PPP clock offset δ_PPP at receiver time t_R.
    Uses .clk epoch times as the independent variable.
    Raises ValueError if t_R is outside the .clk data range or if a
    reset_tR lies strictly between the two bracketing .clk epochs.
    """

def compute_pps_errors(
    nav_epochs: list[NavEpoch],
    clk_epochs: list[ClkEpoch],
    reset_tR: list[float],
) -> list[float]:
    """
    Compute PPS error for each integer GPS second.
    Returns list of error values in seconds.
    """

def run(ubx_input: BinaryIO, clk_input: TextIO, output: TextIO) -> None:
    """
    Orchestrate the workflow:
    1. nav_epochs, raw_epochs = parse_ubx(ubx_input)
    2. clk_epochs = parse_clk(clk_input)
    3. reset_tR = detect_resets(nav_epochs, raw_epochs)
    4. errors = compute_pps_errors(nav_epochs, clk_epochs, reset_tR)
    5. Write results to output
    """

def main() -> None:
    """Parse arguments with argparse, open files, call run()."""
```

## Sign Convention Verification

From the .clk files analyzed:
- F9T: δ_PPP ≈ +8.4 ms (positive, receiver ahead of true GPS)
- M8T: δ_PPP ≈ -0.6 ms initially, drifting to -6.1 ms (negative, receiver behind)

The CSRS-PPP clock offset follows the convention `δ_PPP = t_R - t_G_true` (assumption A in summary.md), so no sign flip is needed.

If the sign convention were opposite, we would use `-δ_PPP` in the error calculation.

## Edge Cases

- **Week rollovers**: Handle time-of-week wrapping at 604800 seconds
- **Data gaps**: If .clk or UBX has gaps, skip those PPS epochs
- **Reset boundaries**: Do not interpolate across clock resets; skip affected epochs
- **Start/end of data**: First and last few PPS may lack bracketing samples; skip them

## Dependencies

Runtime:
- Python standard library only
- Import reusable functions from `fixobstime.py`

Development:
- pytest, mypy, ruff (same as fixobstime.py)

## Command-Line Interface

```
usage: pps_error.py [-h] ubx_file clk_file

Compute PPS timing error from UBX and PPP clock data.

positional arguments:
  ubx_file    Input .ubx file containing NAV-CLOCK, NAV-TIMEGPS, RXM-RAWX
  clk_file    Input .clk file from PPP (RINEX clock format)

options:
  -h, --help  show this help message and exit
```

Output is written to stdout.

## Test Coverage

**`parse_clk` tests**:
- Parse header, extract station name
- Parse data lines with various formats
- Handle gaps in data
- Verify epoch time conversion to GPS week/tow

**`interpolate_t_R_at_pps` tests**:
- Normal interpolation between two nav samples
- Reject when bracketing t_R values span a reset (discontinuity in t_R domain)
- Reject when gpsTow is outside nav data range

**`interpolate_ppp_offset` tests**:
- Normal interpolation between two samples
- Reject when t_R is outside data range
- Reject when a reset_tR lies strictly between bracketing .clk epochs

**`compute_pps_errors` tests**:
- Synthetic test with known nav epochs and δ_PPP values
- Verify error = t_R(PPS) - δ_PPP - N
- Skip PPS epochs near resets
- Handle data range boundaries

**Integration tests**:
- End-to-end with actual F9T/M8T data
- Verify one error value per line

## Implementation Steps

### Step 1: Create skeleton with imports from fixobstime.py

- Create `pps_error.py` with argparse setup
- Import reusable functions from `fixobstime.py`
- Verify: `python pps_error.py --help` works

### Step 2: Implement `parse_clk`

- Parse RINEX clock file header
- Extract station clock data lines
- Convert epoch times to GPS week + tow
- Write unit tests
- Verify: `make test` passes

### Step 3: Implement `interpolate_t_R_at_pps` and `interpolate_ppp_offset`

- `interpolate_t_R_at_pps`: interpolate t_R from (gpsTow, t_R) pairs at target gpsTow; reject if bracketing t_R values span a reset
- `interpolate_ppp_offset`: linear interpolation between ClkEpoch samples; reject if outside data range or spans reset
- Skip at edges rather than extrapolate
- Write unit tests
- Verify: `make test` passes

### Step 4: Implement `compute_pps_errors`

- Determine PPS epoch range from data overlap
- For each integer second, compute error
- Handle reset boundaries gracefully
- Write unit tests
- Verify: `make test` passes

### Step 5: Wire together in `run()` and test end-to-end

- Orchestrate full workflow
- Write one error value per line to stdout
- Test with F9T and M8T data
- Verify: `make check` passes

## Example Output

For F9T (timing receiver) with δ_PPP ≈ +8.4 ms and clkBias bounded < 1 ms:
```
-1.234567e-08
-1.345678e-08
...
```

The PPS error `ε = t_R(PPS) - δ_PPP - N` should be tens of nanoseconds. The receiver's clkBias is kept small by periodic 1 ms resets, while δ_PPP reflects the full receiver clock offset from true GPS time. The difference between t_R(PPS) and N+δ_PPP reveals the GPS time estimation error.

A negative error means true GPS time hasn't reached N yet when PPS fires (PPS is early).

For M8T (navigation-grade receiver):
```
2.345678e-08
2.456789e-08
...
```

Errors should still be in the tens of nanoseconds range for a good PPP solution.
