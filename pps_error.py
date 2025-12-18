#!/usr/bin/env python3
"""
Compute PPS timing error from UBX and PPP clock data.

This program computes the PPS error by combining:
- UBX logs (for receiver clock bias `clkBias`)
- PPP clock solution (`.clk` file, providing `δ_PPP`)

The output is the PPS error for each integer GPS second, representing how wrong
the receiver's real-time PPS was relative to true GPS time.
"""

import argparse
import bisect
import sys
from dataclasses import dataclass
from typing import BinaryIO, TextIO

from fixobstime import (
    NavEpoch,
    calendar_to_gps_tow,
    detect_resets,
    parse_ubx,
)


@dataclass
class ClkEpoch:
    """PPP clock solution epoch.

    Attributes:
        t_R: Receiver time (seconds-of-week)
        week: GPS week
        delta_ppp: Clock offset δ_PPP in seconds
        sigma: Uncertainty in seconds (optional)
    """
    t_R: float
    week: int
    delta_ppp: float
    sigma: float


def parse_clk(clk_stream: TextIO) -> list[ClkEpoch]:
    """
    Parse RINEX clock file to extract station clock offsets.

    Args:
        clk_stream: Text stream containing RINEX clock file

    Returns:
        List of ClkEpoch sorted by time
    """
    epochs: list[ClkEpoch] = []

    # Skip header
    for line in clk_stream:
        if "END OF HEADER" in line:
            break

    # Parse data lines
    for line in clk_stream:
        line = line.rstrip('\n')
        if not line or not line.startswith('AR '):
            continue

        # Parse line format:
        # AR <station> YYYY MM DD HH MM SS.SSSSSS  2  <offset>  <sigma>
        parts = line.split()
        if len(parts) < 9:
            continue

        # Extract date/time components
        # parts[0] = 'AR'
        # parts[1] = station name
        # parts[2-7] = YYYY MM DD HH MM SS.SSSSSS
        try:
            year = int(parts[2])
            month = int(parts[3])
            day = int(parts[4])
            hour = int(parts[5])
            minute = int(parts[6])
            second = float(parts[7])

            # parts[8] = '2' (number of data values following)
            # parts[9] = clock offset (delta_ppp)
            delta_ppp = float(parts[9])

            # parts[10] = sigma (if present)
            sigma = float(parts[10]) if len(parts) > 10 else 0.0

            # Convert calendar time to GPS week and TOW
            week, tow = calendar_to_gps_tow(year, month, day, hour, minute, second)

            epochs.append(ClkEpoch(
                t_R=tow,
                week=week,
                delta_ppp=delta_ppp,
                sigma=sigma
            ))
        except (ValueError, IndexError):
            # Skip malformed lines
            continue

    # Sort by week and time
    epochs.sort(key=lambda e: (e.week, e.t_R))

    return epochs


def interpolate_t_R_at_pps(
    gpsTow_target: float,
    nav_epochs: list[NavEpoch],
    reset_tR: list[float],
) -> float:
    """
    Interpolate receiver time t_R at which gpsTow = gpsTow_target.

    Uses (gpsTow, t_R) pairs from nav epochs.

    Args:
        gpsTow_target: Target GPS time-of-week (integer second)
        nav_epochs: List of navigation epochs
        reset_tR: List of receiver-time instants where clock resets occurred

    Returns:
        Receiver time t_R when PPS fires (when receiver believes t_G_est = gpsTow_target)

    Raises:
        ValueError: If the bracketing t_R endpoints span a reset
    """
    # Find bracketing nav epochs using binary search
    # We need epochs[i].gpsTow <= gpsTow_target < epochs[i+1].gpsTow
    gpsTow_values = [e.gpsTow for e in nav_epochs]
    idx = bisect.bisect_right(gpsTow_values, gpsTow_target)

    if idx == 0 or idx >= len(nav_epochs):
        raise ValueError(
            f"gpsTow_target {gpsTow_target} is outside nav data range "
            f"[{nav_epochs[0].gpsTow}, {nav_epochs[-1].gpsTow}]"
        )

    bracket_idx = idx - 1

    # Get bracketing epochs
    epoch_before = nav_epochs[bracket_idx]
    epoch_after = nav_epochs[bracket_idx + 1]

    # Compute t_R for each epoch
    t_R_before = epoch_before.t_R
    t_R_after = epoch_after.t_R

    # Check if any reset_tR lies strictly between the two t_R values
    # A reset lies between if min(t_R_before, t_R_after) < reset < max(t_R_before, t_R_after)
    t_R_min = min(t_R_before, t_R_after)
    t_R_max = max(t_R_before, t_R_after)

    for reset in reset_tR:
        if t_R_min < reset < t_R_max:
            raise ValueError(
                f"Bracketing t_R values [{t_R_before}, {t_R_after}] span a reset at t_R={reset}"
            )

    # Linear interpolation: t_R = t_R_before + (t_R_after - t_R_before) * fraction
    # where fraction = (gpsTow_target - gpsTow_before) / (gpsTow_after - gpsTow_before)
    gpsTow_before = epoch_before.gpsTow
    gpsTow_after = epoch_after.gpsTow

    fraction = (gpsTow_target - gpsTow_before) / (gpsTow_after - gpsTow_before)
    t_R_interpolated = t_R_before + (t_R_after - t_R_before) * fraction

    return t_R_interpolated


def interpolate_ppp_offset(
    t_R: float,
    clk_epochs: list[ClkEpoch],
    reset_tR: list[float],
) -> float:
    """
    Interpolate PPP clock offset δ_PPP at receiver time t_R.

    Uses .clk epoch times as the independent variable.

    Args:
        t_R: Receiver time (seconds-of-week)
        clk_epochs: List of PPP clock solution epochs
        reset_tR: List of receiver-time instants where clock resets occurred

    Returns:
        Interpolated PPP clock offset δ_PPP in seconds

    Raises:
        ValueError: If t_R is outside the .clk data range or if a
                   reset_tR lies strictly between the two bracketing .clk epochs
    """
    # Check if t_R is outside the data range
    if t_R < clk_epochs[0].t_R or t_R > clk_epochs[-1].t_R:
        raise ValueError(
            f"t_R {t_R} is outside .clk data range "
            f"[{clk_epochs[0].t_R}, {clk_epochs[-1].t_R}]"
        )

    # Find bracketing clk epochs using binary search
    # We need epochs[i].t_R <= t_R <= epochs[i+1].t_R
    t_R_values = [e.t_R for e in clk_epochs]
    idx = bisect.bisect_right(t_R_values, t_R)

    if idx == 0:
        bracket_idx = 0
    elif idx >= len(clk_epochs):
        bracket_idx = len(clk_epochs) - 2
    else:
        bracket_idx = idx - 1

    # Get bracketing epochs
    epoch_before = clk_epochs[bracket_idx]
    epoch_after = clk_epochs[bracket_idx + 1]

    # Check if any reset_tR lies strictly between the two bracketing .clk epoch times
    # A reset lies between if epoch_before.t_R < reset < epoch_after.t_R
    for reset in reset_tR:
        if epoch_before.t_R < reset < epoch_after.t_R:
            raise ValueError(
                f"Reset at t_R={reset} lies between bracketing .clk epochs "
                f"[{epoch_before.t_R}, {epoch_after.t_R}]"
            )

    # Linear interpolation of delta_ppp
    t_R_before = epoch_before.t_R
    t_R_after = epoch_after.t_R
    delta_ppp_before = epoch_before.delta_ppp
    delta_ppp_after = epoch_after.delta_ppp

    # If t_R exactly matches an epoch, return that epoch's value
    if t_R == t_R_before:
        return delta_ppp_before
    if t_R == t_R_after:
        return delta_ppp_after

    # Linear interpolation
    fraction = (t_R - t_R_before) / (t_R_after - t_R_before)
    delta_ppp_interpolated = delta_ppp_before + (delta_ppp_after - delta_ppp_before) * fraction

    return delta_ppp_interpolated


def compute_pps_errors(
    nav_epochs: list[NavEpoch],
    clk_epochs: list[ClkEpoch],
    reset_tR: list[float],
) -> list[float]:
    """
    Compute PPS error for each integer GPS second.

    Args:
        nav_epochs: List of navigation epochs
        clk_epochs: List of PPP clock solution epochs
        reset_tR: List of receiver-time instants where clock resets occurred

    Returns:
        List of error values in seconds
    """
    import math
    import sys

    if not nav_epochs:
        return []

    if not clk_epochs:
        return []

    # Step 1: Determine PPS epoch range from nav data
    # N_start = ceil(min(gpsTow)), N_end = floor(max(gpsTow))
    min_gpsTow = min(epoch.gpsTow for epoch in nav_epochs)
    max_gpsTow = max(epoch.gpsTow for epoch in nav_epochs)

    N_start = math.ceil(min_gpsTow)
    N_end = math.floor(max_gpsTow)

    # List to collect errors
    errors = []

    # Step 2: For each integer GPS second N in [N_start, N_end]
    for N in range(N_start, N_end + 1):
        try:
            # Step 2.1: Interpolate t_R(PPS) at gpsTow = N
            t_R_pps = interpolate_t_R_at_pps(float(N), nav_epochs, reset_tR)

            # Step 2.2: Check if t_R_pps is within .clk data range
            if t_R_pps < clk_epochs[0].t_R or t_R_pps > clk_epochs[-1].t_R:
                # Skip this PPS epoch - outside .clk data range
                print(
                    f"Warning: Skipping PPS at N={N}: t_R(PPS)={t_R_pps:.6f} "
                    f"outside .clk range [{clk_epochs[0].t_R:.6f}, {clk_epochs[-1].t_R:.6f}]",
                    file=sys.stderr
                )
                continue

            # Step 2.3: Interpolate δ_PPP at t_R(PPS)
            delta_ppp = interpolate_ppp_offset(t_R_pps, clk_epochs, reset_tR)

            # Step 2.4: Compute error: ε = t_R(PPS) - δ_PPP - N
            # This is equivalent to t_G_true(PPS) - N since t_G_true = t_R - δ_PPP
            error = t_R_pps - delta_ppp - N

            errors.append(error)

        except ValueError as e:
            # Interpolation failed due to reset boundary or other issue
            print(
                f"Warning: Skipping PPS at N={N}: {e}",
                file=sys.stderr
            )
            continue

    return errors


def run(ubx_input: BinaryIO, clk_input: TextIO, output: TextIO) -> None:
    """
    Orchestrate the workflow:
    1. nav_epochs, raw_epochs = parse_ubx(ubx_input)
    2. clk_epochs = parse_clk(clk_input)
    3. reset_tR = detect_resets(nav_epochs, raw_epochs)
    4. errors = compute_pps_errors(nav_epochs, clk_epochs, reset_tR)
    5. Write results to output

    Args:
        ubx_input: Binary stream containing u-blox protocol messages
        clk_input: Text stream containing RINEX clock file
        output: Text stream for output (one error value per line)
    """
    # Step 1: Parse UBX data
    nav_epochs, raw_epochs = parse_ubx(ubx_input)

    # Step 2: Parse CLK data
    clk_epochs = parse_clk(clk_input)

    # Step 3: Detect resets
    reset_tR = detect_resets(nav_epochs, raw_epochs)

    # Step 4: Compute PPS errors
    errors = compute_pps_errors(nav_epochs, clk_epochs, reset_tR)

    # Step 5: Write results to output
    for error in errors:
        output.write(f"{error}\n")


def main() -> None:
    """Parse arguments with argparse, open files, call run()."""
    parser = argparse.ArgumentParser(
        description="Compute PPS timing error from UBX and PPP clock data."
    )
    parser.add_argument(
        "ubx_file",
        help="Input .ubx file containing NAV-CLOCK, NAV-TIMEGPS, RXM-RAWX",
    )
    parser.add_argument(
        "clk_file",
        help="Input .clk file from PPP (RINEX clock format)",
    )

    args = parser.parse_args()

    try:
        with open(args.ubx_file, "rb") as ubx_input, open(args.clk_file) as clk_input:
            run(ubx_input, clk_input, sys.stdout)
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    except NotImplementedError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
