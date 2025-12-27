#!/usr/bin/env python3
"""Populate RINEX observation file with receiver clock offsets.

Uses UBX NAV-CLOCK/NAV-TIMEGPS data to populate the optional dT(r) field
in RINEX observation epoch records, enabling PPP station clock to directly
reflect GPS time-solution error.
"""

from __future__ import annotations

import argparse
import sys
from typing import TextIO

from ubxfixclk import (
    InternalEpoch,
    InternalTime,
    NavEpoch,
    RawEpoch,
    calendar_to_gps_tow,
    detect_resets,
    interpolate_clk_bias,
    parse_ubx,
    week_tow_to_internal,
)


def parse_epoch_line(line: str) -> tuple[int, int, int, int, int, float, int, int, str]:
    """Parse RINEX epoch line.

    Args:
        line: A line starting with '>' from the RINEX observation file

    Returns:
        Tuple of (year, month, day, hour, minute, second, flag, num_sats, rest_of_line)
        where rest_of_line contains any content after the satellite count (columns 35+)

    Raises:
        ValueError: If the line format is invalid
    """
    if not line or line[0] != '>':
        raise ValueError(f"Line does not start with '>': {line[:20]}...")

    try:
        year = int(line[2:6])
        month = int(line[7:9])
        day = int(line[10:12])
        hour = int(line[13:15])
        minute = int(line[16:18])
        second = float(line[18:29])  # Includes leading space, float() handles it
        flag = int(line[31:32])
        num_sats = int(line[32:35])
        rest = line[35:] if len(line) > 35 else ""
        return year, month, day, hour, minute, second, flag, num_sats, rest
    except (ValueError, IndexError) as e:
        raise ValueError(f"Failed to parse epoch line: {e}") from e


def format_clock_offset(clock_offset: float) -> str:
    """Format clock offset field for RINEX epoch line.

    Args:
        clock_offset: Receiver clock offset in seconds

    Returns:
        Formatted clock offset field (6 reserved spaces + F15.12 value)
    """
    return f"      {clock_offset:15.12f}"


def replace_epoch_clock_offset(original_line: str, clock_offset: float) -> str:
    """Replace or add clock offset in a RINEX epoch line.

    Preserves the first 35 characters of the original line (the fixed header)
    and replaces/appends the clock offset field.

    Args:
        original_line: Original epoch line (with or without trailing newline)
        clock_offset: New clock offset value in seconds

    Returns:
        Modified epoch line with clock offset (without trailing newline)
    """
    # Strip any trailing whitespace/newline
    line = original_line.rstrip()
    # Keep first 35 chars (header through num_sats), append clock offset
    header = line[:35]
    return header + format_clock_offset(clock_offset)


def ensure_rcv_clock_offs_header(lines: list[str]) -> list[str]:
    """Ensure RCV CLOCK OFFS APPL header is present with value 0.

    Args:
        lines: List of header lines (will be modified in place)

    Returns:
        The modified lines list
    """
    has_header = False
    end_idx = None

    for i, line in enumerate(lines):
        if "RCV CLOCK OFFS APPL" in line:
            has_header = True
            # Ensure value is 0 (not 1) - offset is reported but NOT applied
            lines[i] = "     0                                                      RCV CLOCK OFFS APPL\n"
        if "END OF HEADER" in line:
            end_idx = i
            break

    if not has_header and end_idx is not None:
        # Insert before END OF HEADER
        new_line = "     0                                                      RCV CLOCK OFFS APPL\n"
        lines.insert(end_idx, new_line)

    return lines


def process_obs_file(
    obs_lines: list[str],
    nav_epochs: list[NavEpoch],
    raw_epochs: list[RawEpoch],
    internal_epoch: InternalEpoch,
    reset_t_internal: list[InternalTime],
    output: TextIO,
    *,
    verbose: bool = False,
) -> tuple[int, int]:
    """Process RINEX observation file and add clock offsets.

    Args:
        obs_lines: Lines from input observation file
        nav_epochs: Navigation epochs from UBX data
        raw_epochs: Raw measurement epochs from UBX data (unused, kept for API)
        internal_epoch: Internal epoch reference
        reset_t_internal: Clock reset times
        output: Output stream to write to
        verbose: If True, print warnings for interpolation failures

    Returns:
        Tuple of (epochs_processed, epochs_failed)
    """
    # Sort nav epochs by receiver time for interpolation
    nav_epochs_sorted = sorted(nav_epochs, key=lambda e: e.t_rcvr)

    # Find header end
    header_end_idx = None
    for i, line in enumerate(obs_lines):
        if "END OF HEADER" in line:
            header_end_idx = i
            break

    if header_end_idx is None:
        raise ValueError("No END OF HEADER found in observation file")

    # Process header: ensure RCV CLOCK OFFS APPL is present
    header_lines = obs_lines[: header_end_idx + 1]
    header_lines = ensure_rcv_clock_offs_header(header_lines)

    # Write header
    for line in header_lines:
        output.write(line)

    # Process data lines
    epochs_processed = 0
    epochs_failed = 0
    i = header_end_idx + 1

    while i < len(obs_lines):
        line = obs_lines[i]

        if line.startswith(">"):
            # Parse epoch line
            try:
                year, month, day, hour, minute, second, _, _, _ = (
                    parse_epoch_line(line)
                )

                # Convert to GPS week/TOW, then to InternalTime
                week, tow = calendar_to_gps_tow(year, month, day, hour, minute, second)
                t_rcvr = week_tow_to_internal(week, tow, internal_epoch)

                # Interpolate clock bias
                try:
                    clk_bias = interpolate_clk_bias(
                        t_rcvr, nav_epochs_sorted, reset_t_internal
                    )
                    # Success: write modified line with clock offset
                    new_line = replace_epoch_clock_offset(line, clk_bias)
                    output.write(new_line + "\n")
                    epochs_processed += 1
                except ValueError as e:
                    if verbose:
                        print(
                            f"Warning: Cannot interpolate clock bias at "
                            f"{year:04d}-{month:02d}-{day:02d} "
                            f"{hour:02d}:{minute:02d}:{second:06.3f}: {e}",
                            file=sys.stderr,
                        )
                    # Interpolation failed: write original line unchanged
                    output.write(line)
                    epochs_failed += 1

            except ValueError as e:
                if verbose:
                    print(f"Warning: Failed to parse epoch line: {e}", file=sys.stderr)
                # Parse failed: write original line unchanged
                output.write(line)
                epochs_failed += 1
        else:
            # Non-epoch line (satellite data), write as-is
            output.write(line)

        i += 1

    return epochs_processed, epochs_failed


def main(argv: list[str] | None = None) -> int:
    """Main entry point.

    Args:
        argv: Command-line arguments (defaults to sys.argv[1:])

    Returns:
        Exit code (0 for success, 1 for error)
    """
    parser = argparse.ArgumentParser(
        description="Add receiver clock offsets to RINEX observation file"
    )
    parser.add_argument("ubx_file", help="Input .ubx file with NAV-CLOCK/NAV-TIMEGPS data")
    parser.add_argument("obs_file", help="Input .obs RINEX observation file")
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Print warnings for interpolation failures",
    )
    parser.add_argument(
        "--stats",
        action="store_true",
        help="Print processing statistics to stderr",
    )

    args = parser.parse_args(argv)

    # Parse UBX data
    try:
        with open(args.ubx_file, "rb") as ubx_f:
            nav_epochs, raw_epochs, internal_epoch = parse_ubx(ubx_f)
    except FileNotFoundError:
        print(f"Error: UBX file not found: {args.ubx_file}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"Error parsing UBX file: {e}", file=sys.stderr)
        return 1

    if not nav_epochs:
        print("Error: No navigation epochs found in UBX file", file=sys.stderr)
        return 1

    # Detect clock resets
    reset_t_internal = detect_resets(nav_epochs, raw_epochs)

    # Read observation file
    try:
        with open(args.obs_file) as obs_f:
            obs_lines = obs_f.readlines()
    except FileNotFoundError:
        print(f"Error: Observation file not found: {args.obs_file}", file=sys.stderr)
        return 1

    # Process and write output to stdout
    try:
        epochs_processed, epochs_failed = process_obs_file(
            obs_lines,
            nav_epochs,
            raw_epochs,
            internal_epoch,
            reset_t_internal,
            sys.stdout,
            verbose=args.verbose,
        )
    except ValueError as e:
        print(f"Error processing observation file: {e}", file=sys.stderr)
        return 1

    # Print statistics if requested
    if args.stats:
        total = epochs_processed + epochs_failed
        print(f"Epochs processed: {epochs_processed}/{total}", file=sys.stderr)
        if epochs_failed > 0:
            print(f"Epochs without clock offset: {epochs_failed}", file=sys.stderr)

    return 0


if __name__ == "__main__":
    sys.exit(main())
