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
1. Interpolate `clkBias` at receiver time `t_R ≈ N` from NAV-CLOCK data
2. Compute refined `t_R(PPS) = N + clkBias`
3. Interpolate `δ_PPP` at `t_R(PPS)` from .clk data
4. Compute PPS error: `ε = clkBias - δ_PPP`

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

**Important**: The .clk epoch times are in receiver time (derived from `rcvTow` in the RINEX observations). They represent `t_R(meas)`.

### 4. Build Interpolation Functions

For both `clkBias` and `δ_PPP`, provide interpolation functions:

```python
def interpolate_clk_bias(t_R: float, nav_epochs: list[NavEpoch], reset_tR: list[float]) -> float
def interpolate_ppp_offset(t_R: float, clk_epochs: list[ClkEpoch], reset_tR: list[float]) -> float
```

The `interpolate_clk_bias` function can be reused from `fixobstime.py`.

The `interpolate_ppp_offset` function is similar but operates on ClkEpoch data. Since .clk files typically have 1-second spacing (matching RINEX observation epochs), linear interpolation between samples is appropriate.

### 5. Determine PPS Epochs

Find the range of integer GPS seconds covered by both datasets:
- From UBX: first and last `t_R(nav)` values
- From .clk: first and last epoch times
- PPS range: intersection of both, rounded to integer seconds

### 6. Compute PPS Error

For each integer GPS second N in the range:

1. **Interpolate clkBias at t_R ≈ N**:
   - Use `interpolate_clk_bias(N, nav_epochs, reset_tR)`
   - Since clkBias is typically < 1 ms, using t_R = N is a good approximation

2. **Compute t_R(PPS)**:
   - `t_R(PPS) = N + clkBias`
   - This is the receiver time when PPS fires

3. **Interpolate δ_PPP at t_R(PPS)**:
   - Use `interpolate_ppp_offset(t_R(PPS), clk_epochs, reset_tR)`
   - The .clk epochs are at measurement times (e.g., N+0.008 for F9T, N-0.001 for M8T)
   - Interpolation bridges the ~8ms gap between PPS and measurement epochs

4. **Compute error**:
   - `ε = clkBias - δ_PPP`

5. **Skip if reset boundary crossed**:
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
    interpolate_clk_bias,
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

def interpolate_ppp_offset(
    t_R: float,
    clk_epochs: list[ClkEpoch],
    reset_tR: list[float],
) -> float:
    """
    Interpolate PPP clock offset at receiver time t_R.
    Similar to interpolate_clk_bias but for .clk data.
    Raises ValueError if interpolation spans a reset boundary.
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
- **Start/end of data**: First and last few PPS may lack bracketing samples; use extrapolation with clkDrift or skip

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

**`interpolate_ppp_offset` tests**:
- Normal interpolation between two samples
- Extrapolation at data boundaries
- Reject interpolation across reset boundaries

**`compute_pps_errors` tests**:
- Synthetic test with known clkBias and δ_PPP values
- Verify error = clkBias - δ_PPP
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

### Step 3: Implement `interpolate_ppp_offset`

- Linear interpolation between ClkEpoch samples
- Reject interpolation across reset boundaries
- Handle edge cases (extrapolation, gaps)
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

For F9T with δ_PPP ≈ +8.4 ms and clkBias ≈ +8.4 ms (both large, but nearly equal):
```
-1.234567e-08
-1.345678e-08
...
```

The PPS error is the difference (clkBias - δ_PPP), which should be tens of nanoseconds. A negative error means the receiver's GPS time estimate is ahead of true GPS time, so PPS fires early.

For M8T (navigation-grade receiver, less accurate time estimate):
```
2.345678e-08
2.456789e-08
...
```

Errors may be slightly larger but still in the tens of nanoseconds range for a good PPP solution.
