#!/usr/bin/env python3
"""
Pre-correct RINEX observation timestamps from receiver time to estimated GPS time.

This program corrects RINEX observation epoch timestamps from receiver local time (t_R)
to the receiver's estimated GPS time (t_G_est), so that PPP-reported station clock offsets
directly reflect t_G_est - t_G_true (the GPS-time estimation error that drives PPS timing error).
"""

import argparse
import struct
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import BinaryIO, TextIO

# GPS epoch: 1980-01-06 00:00:00 UTC (which is also GPS time)
# This is the start of GPS week 0
GPS_EPOCH_YEAR = 1980
GPS_EPOCH_MONTH = 1
GPS_EPOCH_DAY = 6

SECONDS_PER_WEEK = 604800


@dataclass
class NavEpoch:
    """Navigation epoch data derived from NAV-CLOCK and NAV-TIMEGPS messages.

    Attributes:
        iTOW_ms: Integer time-of-week in milliseconds (from NAV-CLOCK/NAV-TIMEGPS)
        gpsTow: GPS time-of-week in seconds (iTOW/1000 + fTOW/1e9)
        clkBias: Receiver clock bias in seconds
        clkDrift: Receiver clock drift in seconds/second
        prev_rcvTow: rcvTow from the preceding RXM-RAWX message
    """

    iTOW_ms: int
    gpsTow: float
    clkBias: float
    clkDrift: float
    prev_rcvTow: float

    @property
    def t_R(self) -> float:
        """Receiver time = gpsTow + clkBias."""
        return self.gpsTow + self.clkBias


@dataclass
class RawEpoch:
    """Raw measurement epoch data from RXM-RAWX messages.

    Attributes:
        rcvTow: Receiver time-of-week in seconds
        reset_flag: Clock reset indicator from recStat bit 1
    """

    rcvTow: float
    reset_flag: bool


def calendar_to_gps_tow(
    year: int, month: int, day: int, hour: int, minute: int, second: float
) -> tuple[int, float]:
    """
    Convert calendar date/time (in GPST) to GPS week and time-of-week.

    All input times are assumed to be in GPS time (GPST), not UTC.
    No leap second handling is performed.

    Args:
        year: Year (e.g., 2025)
        month: Month (1-12)
        day: Day of month (1-31)
        hour: Hour (0-23)
        minute: Minute (0-59)
        second: Second with fractional part (0.0-59.999...)

    Returns:
        tuple of (gps_week, tow) where:
        - gps_week: GPS week number since GPS epoch (1980-01-06)
        - tow: Time of week in seconds (0.0 - 604799.999...)
    """
    # Calculate total seconds since GPS epoch using datetime
    # GPS epoch: 1980-01-06 00:00:00
    gps_epoch = datetime(GPS_EPOCH_YEAR, GPS_EPOCH_MONTH, GPS_EPOCH_DAY)

    # Input time (integer part of seconds)
    current_time = datetime(year, month, day, hour, minute, int(second))

    # Calculate difference
    delta = current_time - gps_epoch
    total_seconds = delta.total_seconds()

    # Add fractional seconds
    fractional_seconds = second - int(second)
    total_seconds += fractional_seconds

    # Calculate week and time-of-week
    gps_week = int(total_seconds // SECONDS_PER_WEEK)
    tow = total_seconds % SECONDS_PER_WEEK

    return gps_week, tow


def gps_tow_to_calendar(
    tow: float, week: int
) -> tuple[int, int, int, int, int, float]:
    """
    Convert GPS week and time-of-week to calendar date/time (in GPST).

    All output times are in GPS time (GPST), not UTC.
    No leap second handling is performed.

    Args:
        tow: Time of week in seconds (0.0 - 604799.999...)
        week: GPS week number since GPS epoch (1980-01-06)

    Returns:
        tuple of (year, month, day, hour, minute, second) where:
        - year, month, day: Calendar date
        - hour, minute: Time components
        - second: Seconds with fractional part
    """
    # Calculate total seconds since GPS epoch
    total_seconds = week * SECONDS_PER_WEEK + tow

    # GPS epoch: 1980-01-06 00:00:00
    gps_epoch = datetime(GPS_EPOCH_YEAR, GPS_EPOCH_MONTH, GPS_EPOCH_DAY)

    # Add the time delta
    result_time = gps_epoch + timedelta(seconds=total_seconds)

    # Extract fractional seconds
    fractional_seconds = tow - int(tow)
    second_with_fraction = result_time.second + fractional_seconds

    return (
        result_time.year,
        result_time.month,
        result_time.day,
        result_time.hour,
        result_time.minute,
        second_with_fraction,
    )


def parse_ubx(ubx_stream: BinaryIO) -> tuple[list[NavEpoch], list[RawEpoch]]:
    """Parse .ubx file and extract navigation and raw measurement epoch data.

    Combines NAV-CLOCK and NAV-TIMEGPS messages by iTOW into NavEpoch objects,
    records rcvTow from preceding RXM-RAWX in each NavEpoch, and extracts
    RXM-RAWX timestamps and reset flags into RawEpoch objects.

    Args:
        ubx_stream: Binary stream containing u-blox protocol messages

    Returns:
        Tuple of (nav_epochs, raw_epochs) where:
            - nav_epochs: List of NavEpoch objects with timing and bias data
            - raw_epochs: List of RawEpoch objects with raw measurement times and reset flags
    """
    nav_epochs: list[NavEpoch] = []
    raw_epochs: list[RawEpoch] = []

    # Buffers for pairing NAV-CLOCK and NAV-TIMEGPS by iTOW
    nav_clock_by_itow: dict[int, tuple[float, float, float]] = {}  # iTOW -> (clkBias, clkDrift, prev_rcvTow)
    nav_timegps_by_itow: dict[int, float] = {}  # iTOW -> gpsTow

    # Track the most recent RXM-RAWX rcvTow for interleaving
    last_rcvTow: float = 0.0

    # UBX message constants
    SYNC1 = 0xB5
    SYNC2 = 0x62

    # Message class and ID
    CLASS_NAV = 0x01
    CLASS_RXM = 0x02

    ID_NAV_TIMEGPS = 0x20
    ID_NAV_CLOCK = 0x22
    ID_RXM_RAWX = 0x15

    data = ubx_stream.read()
    i = 0

    while i < len(data) - 8:  # Need at least header + 2 bytes checksum
        # Look for sync pattern
        if data[i] != SYNC1 or data[i + 1] != SYNC2:
            i += 1
            continue

        # Parse header
        msg_class = data[i + 2]
        msg_id = data[i + 3]
        length = struct.unpack('<H', data[i + 4:i + 6])[0]

        # Check if we have the complete message
        msg_end = i + 6 + length + 2  # header + payload + checksum
        if msg_end > len(data):
            i += 1
            continue

        payload = data[i + 6:i + 6 + length]

        # Verify checksum
        ck_a = 0
        ck_b = 0
        for byte in data[i + 2:i + 6 + length]:
            ck_a = (ck_a + byte) & 0xFF
            ck_b = (ck_b + ck_a) & 0xFF

        expected_ck_a = data[i + 6 + length]
        expected_ck_b = data[i + 6 + length + 1]

        if ck_a != expected_ck_a or ck_b != expected_ck_b:
            i += 1
            continue

        # Parse message payloads
        if msg_class == CLASS_RXM and msg_id == ID_RXM_RAWX:
            # RXM-RAWX: rcvTow (double, 8 bytes), week (U2), leapS (I1), numMeas (U1),
            #           recStat (X1), version (U1, 3 bytes reserved), followed by measurements
            if length >= 16:
                rcvTow, week, leapS, numMeas, recStat = struct.unpack('<dHbbB', payload[:13])
                reset_flag = bool(recStat & 0x02)  # Bit 1 is clock reset indicator

                raw_epochs.append(RawEpoch(rcvTow=rcvTow, reset_flag=reset_flag))
                last_rcvTow = rcvTow

        elif msg_class == CLASS_NAV and msg_id == ID_NAV_TIMEGPS:
            # NAV-TIMEGPS: iTOW (U4), fTOW (I4), week (I2), leapS (I1), valid (X1), tAcc (U4)
            if length >= 16:
                iTOW, fTOW, week, leapS, valid, tAcc = struct.unpack('<IihbBI', payload[:16])
                gpsTow = iTOW / 1000.0 + fTOW / 1e9
                nav_timegps_by_itow[iTOW] = gpsTow

        elif msg_class == CLASS_NAV and msg_id == ID_NAV_CLOCK:
            # NAV-CLOCK: iTOW (U4), clkB (I4), clkD (I4), tAcc (U4), fAcc (U4)
            if length >= 20:
                iTOW, clkB, clkD, tAcc, fAcc = struct.unpack('<IiiII', payload[:20])
                clkBias = clkB / 1e9  # Convert ns to seconds
                clkDrift = clkD / 1e9  # Convert ns/s to s/s
                # Record the most recent RXM-RAWX rcvTow at the time of this NAV-CLOCK
                nav_clock_by_itow[iTOW] = (clkBias, clkDrift, last_rcvTow)

        # Move to next potential message
        i = msg_end

    # Pair NAV-CLOCK and NAV-TIMEGPS by iTOW
    for iTOW in sorted(set(nav_clock_by_itow.keys()) & set(nav_timegps_by_itow.keys())):
        clkBias, clkDrift, prev_rcvTow = nav_clock_by_itow[iTOW]
        gpsTow = nav_timegps_by_itow[iTOW]

        nav_epochs.append(NavEpoch(
            iTOW_ms=iTOW,
            gpsTow=gpsTow,
            clkBias=clkBias,
            clkDrift=clkDrift,
            prev_rcvTow=prev_rcvTow
        ))

    return (nav_epochs, raw_epochs)


def detect_resets(
    nav_epochs: list[NavEpoch],
    raw_epochs: list[RawEpoch],
) -> list[float]:
    """Detect clock resets in the navigation and raw epoch data.

    Analyzes navigation and raw epochs to identify receiver clock resets by examining:
    - RXM-RAWX recStat reset flags
    - Discontinuities (~±1 ms) in t_R(nav) = gpsTow + clkBias

    Emits warnings to stderr when discontinuities are detected.

    Args:
        nav_epochs: List of navigation epochs with clock bias data
        raw_epochs: List of raw measurement epochs with reset flags

    Returns:
        List of receiver-time instants (seconds-of-week) at which ±1 ms resets occurred
    """
    reset_tR: list[float] = []

    # Threshold for detecting ~1 ms discontinuity (with some tolerance)
    # Allow for 0.9 to 1.1 ms jumps to account for measurement noise
    DISCONTINUITY_THRESHOLD = 0.0009  # 0.9 ms
    DISCONTINUITY_MAX = 0.0011  # 1.1 ms

    # Check raw epochs for reset flags
    for raw_epoch in raw_epochs:
        if raw_epoch.reset_flag:
            print(
                f"Warning: RXM-RAWX recStat indicates clock reset at rcvTow={raw_epoch.rcvTow:.6f}",
                file=sys.stderr,
            )
            # Add to reset list if not already present (using small tolerance for duplicates)
            if not any(abs(t - raw_epoch.rcvTow) < 0.0001 for t in reset_tR):
                reset_tR.append(raw_epoch.rcvTow)

    # Check nav epochs for discontinuities in t_R sequence
    for i in range(1, len(nav_epochs)):
        prev_epoch = nav_epochs[i - 1]
        curr_epoch = nav_epochs[i]

        # Calculate time step between consecutive nav epochs
        delta_t = curr_epoch.t_R - prev_epoch.t_R

        # Expected interval between nav epochs (typically ~1 second)
        # Detect if we have a ~1 ms step on top of the normal interval
        # We look for cases where the delta differs from an integer second by ~1 ms
        abs_delta = abs(delta_t)
        delta_from_nearest_second = abs_delta - round(abs_delta)

        if DISCONTINUITY_THRESHOLD <= abs(delta_from_nearest_second) <= DISCONTINUITY_MAX:
            # Found a ~1 ms discontinuity
            # Use the t_R value at the discontinuity (current epoch)
            reset_instant = curr_epoch.t_R

            # Check if this corresponds to a reset flag
            has_reset_flag = any(
                abs(raw.rcvTow - reset_instant) < 0.01 and raw.reset_flag
                for raw in raw_epochs
            )

            if not has_reset_flag:
                print(
                    f"Warning: ~{delta_from_nearest_second*1000:.3f} ms discontinuity detected at "
                    f"t_R={curr_epoch.t_R:.6f} but RXM-RAWX recStat does not indicate reset",
                    file=sys.stderr,
                )

            # Add to reset list if not already present
            if not any(abs(t - reset_instant) < 0.0001 for t in reset_tR):
                reset_tR.append(reset_instant)

    # Sort and return
    return sorted(reset_tR)


def parse_rinex_epoch_line(line: str) -> tuple[int, int, int, int, int, float, str, str]:
    """Parse a RINEX epoch line.

    RINEX 3.x epoch line format (fixed width):
    > YYYY MM DD HH MM SS.SSSSSSS  E NN [rest]
    0 1234567890123456789012345678901234567890
    > 2025 12 17 08 11 24.9990000  0 15

    Args:
        line: RINEX epoch line starting with '>'

    Returns:
        Tuple of (year, month, day, hour, minute, second, event_flag, num_sats)

    Raises:
        ValueError: If line is not a valid epoch line
    """
    if not line.startswith('>'):
        raise ValueError(f"Not an epoch line: {line}")

    # Parse fixed-width fields
    year = int(line[2:6])
    month = int(line[7:9])
    day = int(line[10:12])
    hour = int(line[13:15])
    minute = int(line[16:18])
    second = float(line[19:30])

    # Event flag (position 31, 1 character) and number of satellites (positions 32-34, 3 characters)
    # RINEX 3.x format: positions are 1-indexed in spec, 0-indexed in Python
    # Position 32 (0-indexed 31): epoch flag
    # Positions 33-35 (0-indexed 32-34): number of satellites (I3 format)
    event_flag = line[31] if len(line) > 31 else '0'
    num_sats = line[32:35].strip() if len(line) > 32 else '0'

    return (year, month, day, hour, minute, second, event_flag, num_sats)


def format_rinex_epoch_line(
    year: int, month: int, day: int,
    hour: int, minute: int, second: float,
    event_flag: str, num_sats: str
) -> str:
    """Format a RINEX epoch line with corrected timestamp.

    Handles rounding/carry correctly: if seconds rounds to 60.0, it rolls over
    to the next minute, which may cascade to hours, days, etc.

    Args:
        year: 4-digit year
        month: month (1-12)
        day: day of month (1-31)
        hour: hour (0-23)
        minute: minute (0-59)
        second: second with fractional part (0-59.9999999)
        event_flag: event flag (usually '0')
        num_sats: number of satellites

    Returns:
        Formatted RINEX epoch line (without newline)
    """
    # Round to 7 decimal places for RINEX format
    second_rounded = round(second, 7)

    # Handle carry-over if rounding caused seconds to reach 60
    if second_rounded >= 60.0:
        minute += 1
        second_rounded = 0.0

        if minute >= 60:
            hour += 1
            minute = 0

            if hour >= 24:
                # Carry to next day
                dt = datetime(year, month, day) + timedelta(days=1)
                year, month, day = dt.year, dt.month, dt.day
                hour = 0

    # Format with fixed widths matching RINEX specification
    # > YYYY MM DD HH MM SS.SSSSSSS  E NNN
    # Epoch flag is 1 character, num_sats is 3 characters (I3 format)
    line = f"> {year:4d} {month:2d} {day:2d} {hour:2d} {minute:2d} {second_rounded:12.7f} {event_flag:>2s}{num_sats:>3s}"

    return line


def interpolate_clk_bias(
    t_R_meas: float,
    nav_epochs: list[NavEpoch],
    reset_tR: list[float],
) -> float:
    """Interpolate clock bias at a measurement epoch.

    Uses two-sample linear interpolation when possible, falling back to
    one-sample propagation using clkDrift when a reset boundary is crossed.

    Algorithm:
    1. Find nearest preceding nav sample (t_prev <= t_R_meas)
    2. Find nearest following nav sample (t_next >= t_R_meas)
    3. Check if each candidate crosses a reset
    4. If both usable and no reset in between: two-sample linear interpolation
    5. Otherwise: one-sample propagation using clkDrift

    Args:
        t_R_meas: Receiver time of measurement (seconds-of-week)
        nav_epochs: Sorted list of navigation epochs
        reset_tR: Sorted list of reset times (seconds-of-week)

    Returns:
        Interpolated clock bias in seconds

    Raises:
        ValueError: If no safe interpolation is possible
    """
    if not nav_epochs:
        raise ValueError("No navigation epochs available")

    # Find nearest preceding and following nav samples
    prev_epoch = None
    next_epoch = None

    for epoch in nav_epochs:
        if epoch.t_R <= t_R_meas:
            prev_epoch = epoch
        if epoch.t_R >= t_R_meas and next_epoch is None:
            next_epoch = epoch
            break

    def crosses_reset(t_start: float, t_end: float) -> bool:
        """Check if interval (t_start, t_end) contains any reset."""
        for reset_t in reset_tR:
            if t_start < reset_t < t_end:
                return True
        return False

    # Check if each candidate is usable without crossing a reset
    prev_ok = False
    next_ok = False

    if prev_epoch is not None:
        # Check if (prev_epoch.t_R, t_R_meas] crosses a reset
        prev_ok = not crosses_reset(prev_epoch.t_R, t_R_meas)

    if next_epoch is not None:
        # Check if [t_R_meas, next_epoch.t_R) crosses a reset
        next_ok = not crosses_reset(t_R_meas, next_epoch.t_R)

    # Prefer two-sample interpolation if both samples are usable
    if prev_ok and next_ok and prev_epoch is not None and next_epoch is not None:
        # Two-sample linear interpolation
        dt = next_epoch.t_R - prev_epoch.t_R
        if dt == 0:
            return prev_epoch.clkBias

        alpha = (t_R_meas - prev_epoch.t_R) / dt
        clk_bias = prev_epoch.clkBias + alpha * (next_epoch.clkBias - prev_epoch.clkBias)
        return clk_bias

    # Fall back to one-sample propagation using clkDrift
    if prev_ok and prev_epoch is not None:
        # Propagate forward from preceding sample
        dt = t_R_meas - prev_epoch.t_R
        clk_bias = prev_epoch.clkBias + prev_epoch.clkDrift * dt
        return clk_bias

    if next_ok and next_epoch is not None:
        # Propagate backward from following sample
        dt = t_R_meas - next_epoch.t_R
        clk_bias = next_epoch.clkBias + next_epoch.clkDrift * dt
        return clk_bias

    # No safe correction available
    raise ValueError(
        f"Cannot interpolate clock bias at t_R={t_R_meas}: "
        f"all candidates cross reset boundaries"
    )


def fix_obs_times(
    nav_epochs: list[NavEpoch],
    reset_tR: list[float],
    lines: list[str],
) -> None:
    """Correct RINEX observation epoch timestamps in place.

    Mutates the list of RINEX lines by:
    - Correcting epoch line timestamps (lines starting with '>')
    - Updating TIME OF FIRST OBS and TIME OF LAST OBS in the header

    Args:
        nav_epochs: List of navigation epochs with clock bias data for interpolation
        reset_tR: List of receiver-time instants where clock resets occurred
        lines: List of RINEX file lines to modify in place
    """
    if not nav_epochs:
        print("Warning: No navigation epochs available, skipping correction",
              file=sys.stderr)
        return

    # Sort nav_epochs by t_R to ensure binary search works
    nav_epochs_sorted = sorted(nav_epochs, key=lambda e: e.t_R)
    reset_tR_sorted = sorted(reset_tR)

    # GPS week will be determined from each epoch's calendar date
    # (gpsTow is already time-of-week, not total seconds since epoch)

    # Track first and last corrected times
    first_corrected_time = None
    last_corrected_time = None

    # Pass 1: Correct epoch lines
    for i, line in enumerate(lines):
        if not line.startswith('>'):
            continue

        try:
            # Parse epoch line
            year, month, day, hour, minute, second, event_flag, num_sats = \
                parse_rinex_epoch_line(line)

            # Convert to GPS week and time-of-week (receiver time)
            gps_week, t_R_meas = calendar_to_gps_tow(year, month, day, hour, minute, second)

            # Interpolate clock bias
            clk_bias = interpolate_clk_bias(t_R_meas, nav_epochs_sorted, reset_tR_sorted)

            # Compute corrected GPS time: t_G_est = t_R - clkBias
            t_G_est = t_R_meas - clk_bias

            # Handle week rollover if t_G_est goes negative
            if t_G_est < 0:
                t_G_est += SECONDS_PER_WEEK
                gps_week -= 1
            elif t_G_est >= SECONDS_PER_WEEK:
                t_G_est -= SECONDS_PER_WEEK
                gps_week += 1

            # Convert back to calendar time
            year_c, month_c, day_c, hour_c, minute_c, second_c = \
                gps_tow_to_calendar(t_G_est, gps_week)

            # Format corrected epoch line
            corrected_line = format_rinex_epoch_line(
                year_c, month_c, day_c, hour_c, minute_c, second_c,
                event_flag, num_sats
            )

            # Preserve any trailing content from original line
            if len(line) > 36:
                corrected_line += line[36:].rstrip('\n')

            # Add newline if original had one
            if line.endswith('\n'):
                corrected_line += '\n'

            # Replace line
            lines[i] = corrected_line

            # Track first and last times
            corrected_time = (year_c, month_c, day_c, hour_c, minute_c, second_c)
            if first_corrected_time is None:
                first_corrected_time = corrected_time
            last_corrected_time = corrected_time

        except (ValueError, IndexError) as e:
            print(f"Warning: Failed to correct epoch line {i+1}: {e}", file=sys.stderr)
            print(f"  Line: {line.rstrip()}", file=sys.stderr)
            continue

    # Pass 2: Update header TIME OF FIRST/LAST OBS
    if first_corrected_time is None or last_corrected_time is None:
        print("Warning: No epochs were corrected", file=sys.stderr)
        return

    for i, line in enumerate(lines):
        if 'TIME OF FIRST OBS' in line:
            year, month, day, hour, minute, second = first_corrected_time
            # Format: "  YYYY    MM    DD    HH    MM   SS.SSSSSSS     GPS         TIME OF FIRST OBS   "
            new_line = f"  {year:4d}    {month:2d}    {day:2d}    {hour:2d}    {minute:2d}   {second:11.7f}     GPS         TIME OF FIRST OBS   "
            if line.endswith('\n'):
                new_line += '\n'
            lines[i] = new_line

        elif 'TIME OF LAST OBS' in line:
            year, month, day, hour, minute, second = last_corrected_time
            # Format: "  YYYY    MM    DD    HH    MM   SS.SSSSSSS     GPS         TIME OF LAST OBS    "
            new_line = f"  {year:4d}    {month:2d}    {day:2d}    {hour:2d}    {minute:2d}   {second:11.7f}     GPS         TIME OF LAST OBS    "
            if line.endswith('\n'):
                new_line += '\n'
            lines[i] = new_line


def run(ubx_input: BinaryIO, obs_input: TextIO, obs_output: TextIO) -> None:
    """Orchestrate the RINEX timestamp correction workflow.

    Steps:
    1. Parse UBX file to extract navigation and raw epochs
    2. Detect clock resets
    3. Read RINEX observation file
    4. Correct epoch timestamps
    5. Write corrected RINEX to output

    Args:
        ubx_input: Binary stream of u-blox protocol data
        obs_input: Text stream of RINEX observation file
        obs_output: Text stream for corrected RINEX output
    """
    # Step 1: Parse UBX data
    nav_epochs, raw_epochs = parse_ubx(ubx_input)

    # Step 2: Detect resets
    reset_tR = detect_resets(nav_epochs, raw_epochs)

    # Step 3: Read RINEX
    lines = obs_input.readlines()

    # Step 4: Correct timestamps
    fix_obs_times(nav_epochs, reset_tR, lines)

    # Step 5: Write output
    obs_output.writelines(lines)


def main() -> None:
    """
    Parse command-line arguments and run the program.
    """
    parser = argparse.ArgumentParser(
        description="Pre-correct RINEX observation timestamps from receiver time to estimated GPS time."
    )
    parser.add_argument(
        "obs_file",
        help="Input .obs RINEX file generated from the same .ubx",
    )
    parser.add_argument(
        "ubx_file",
        help="Input .ubx file containing NAV-CLOCK, NAV-TIMEGPS, RXM-RAWX",
    )

    args = parser.parse_args()

    try:
        with open(args.obs_file) as obs_input, open(args.ubx_file, "rb") as ubx_input:
            run(ubx_input, obs_input, sys.stdout)
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
