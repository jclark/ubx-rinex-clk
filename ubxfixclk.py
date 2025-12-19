#!/usr/bin/env python3
"""Compute PPS timing error from UBX and PPP clock data.

This tool combines:
- PPP clock solution (.clk file) providing clock offset at measurement epochs
- UBX binary data providing the receiver's real-time clock bias estimate

to compute PPS timing errors.
"""

import argparse
import bisect
import json
import math
import struct
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import BinaryIO, TextIO

# GPS time constants
GPS_EPOCH_YEAR = 1980
GPS_EPOCH_MONTH = 1
GPS_EPOCH_DAY = 6
SECONDS_PER_WEEK = 604800
SECONDS_PER_DAY = 86400

# Threshold for detecting ~1 ms discontinuity (with some tolerance)
DISCONTINUITY_THRESHOLD = 0.0009  # 0.9 ms
DISCONTINUITY_MAX = 0.0011  # 1.1 ms


@dataclass
class NavEpoch:
    """Navigation epoch data derived from NAV-CLOCK and NAV-TIMEGPS messages.

    Attributes:
        itow_ms: Integer time-of-week in milliseconds (from NAV-CLOCK/NAV-TIMEGPS)
        gps_tow: GPS time-of-week in seconds (iTOW/1000 + fTOW/1e9)
        clk_bias: Receiver clock bias in seconds
        clk_drift: Receiver clock drift in seconds/second
    """
    itow_ms: int
    gps_tow: float
    clk_bias: float
    clk_drift: float

    @property
    def t_rcvr(self) -> float:
        """Receiver time = gps_tow + clk_bias."""
        return self.gps_tow + self.clk_bias


@dataclass
class RawEpoch:
    """Raw measurement epoch data from RXM-RAWX messages.

    Attributes:
        rcv_tow: Receiver time-of-week in seconds
        week: GPS week number
        reset_flag: Clock reset indicator from recStat bit 1
    """
    rcv_tow: float
    week: int
    reset_flag: bool


def days_in_month(year: int, month: int) -> int:
    """Return number of days in a given month."""
    if month in (1, 3, 5, 7, 8, 10, 12):
        return 31
    elif month in (4, 6, 9, 11):
        return 30
    elif month == 2:
        # Leap year check
        if (year % 4 == 0 and year % 100 != 0) or (year % 400 == 0):
            return 29
        return 28
    else:
        raise ValueError(f"Invalid month: {month}")


def calendar_to_gps_tow(
    year: int, month: int, day: int, hour: int, minute: int, second: float
) -> tuple[int, float]:
    """Convert calendar date/time (in GPST) to GPS week and time-of-week.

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
    # Calculate days since GPS epoch (1980-01-06)
    # Count complete years
    total_days = 0
    for y in range(GPS_EPOCH_YEAR, year):
        if (y % 4 == 0 and y % 100 != 0) or (y % 400 == 0):
            total_days += 366
        else:
            total_days += 365

    # Count complete months in current year
    for m in range(1, month):
        total_days += days_in_month(year, m)

    # Add days in current month (day is 1-indexed)
    total_days += day - 1

    # Subtract days from Jan 1 1980 to Jan 6 1980 (GPS epoch)
    total_days -= 5  # Jan 6 is day 6, so 5 days after Jan 1

    # Calculate total seconds since GPS epoch
    total_seconds = (
        total_days * SECONDS_PER_DAY
        + hour * 3600
        + minute * 60
        + second
    )

    # Calculate week and time-of-week
    gps_week = int(total_seconds // SECONDS_PER_WEEK)
    tow = total_seconds % SECONDS_PER_WEEK

    return gps_week, tow


def gps_tow_to_calendar(
    tow: float, week: int
) -> tuple[int, int, int, int, int, float]:
    """Convert GPS week and time-of-week to calendar date/time (in GPST).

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
    # Calculate total days since GPS epoch
    total_seconds = week * SECONDS_PER_WEEK + tow
    total_days = int(total_seconds // SECONDS_PER_DAY)
    remaining_seconds = total_seconds % SECONDS_PER_DAY

    # Add GPS epoch offset (Jan 6, 1980)
    total_days += 5  # Jan 6 is 5 days after Jan 1

    # Find year
    year = GPS_EPOCH_YEAR
    while True:
        days_in_year = 366 if ((year % 4 == 0 and year % 100 != 0) or (year % 400 == 0)) else 365
        if total_days < days_in_year:
            break
        total_days -= days_in_year
        year += 1

    # Find month and day
    month = 1
    while True:
        dim = days_in_month(year, month)
        if total_days < dim:
            break
        total_days -= dim
        month += 1

    day = total_days + 1  # day is 1-indexed

    # Extract time components
    hour = int(remaining_seconds // 3600)
    remaining_seconds %= 3600
    minute = int(remaining_seconds // 60)
    second = remaining_seconds % 60

    return year, month, day, hour, minute, second


def parse_ubx(ubx_stream: BinaryIO) -> tuple[list[NavEpoch], list[RawEpoch]]:
    """Parse .ubx file and extract navigation and raw measurement epoch data.

    Args:
        ubx_stream: Binary stream containing u-blox protocol messages

    Returns:
        Tuple of (nav_epochs, raw_epochs)
    """
    nav_epochs: list[NavEpoch] = []
    raw_epochs: list[RawEpoch] = []

    # Buffers for pairing NAV-CLOCK and NAV-TIMEGPS by iTOW
    nav_clock_by_itow: dict[int, tuple[float, float]] = {}  # iTOW -> (clk_bias, clk_drift)
    nav_timegps_by_itow: dict[int, float] = {}  # iTOW -> gps_tow

    data = ubx_stream.read()
    i = 0

    while i < len(data) - 8:
        # Look for sync pattern
        if data[i] != 0xB5 or data[i + 1] != 0x62:
            i += 1
            continue

        # Parse header
        msg_class = data[i + 2]
        msg_id = data[i + 3]
        length = struct.unpack('<H', data[i + 4:i + 6])[0]

        # Check if we have the complete message
        msg_end = i + 6 + length + 2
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

        if ck_a != data[i + 6 + length] or ck_b != data[i + 6 + length + 1]:
            i += 1
            continue

        # Parse message payloads
        if msg_class == 0x02 and msg_id == 0x15:  # RXM-RAWX
            if length >= 16:
                rcv_tow, week, leap_s, num_meas, rec_stat = struct.unpack('<dHbbB', payload[:13])
                reset_flag = bool(rec_stat & 0x02)
                raw_epochs.append(RawEpoch(rcv_tow=rcv_tow, week=week, reset_flag=reset_flag))

        elif msg_class == 0x01 and msg_id == 0x20:  # NAV-TIMEGPS
            if length >= 16:
                itow, ftow, week = struct.unpack('<IiH', payload[:10])
                gps_tow = itow / 1000.0 + ftow / 1e9
                nav_timegps_by_itow[itow] = gps_tow

        elif msg_class == 0x01 and msg_id == 0x22:  # NAV-CLOCK
            if length >= 20:
                itow, clk_b, clk_d = struct.unpack('<Iii', payload[:12])
                clk_bias = clk_b / 1e9
                clk_drift = clk_d / 1e9
                nav_clock_by_itow[itow] = (clk_bias, clk_drift)

        i = msg_end

    # Pair NAV-CLOCK and NAV-TIMEGPS by iTOW
    for itow in sorted(set(nav_clock_by_itow.keys()) & set(nav_timegps_by_itow.keys())):
        clk_bias, clk_drift = nav_clock_by_itow[itow]
        gps_tow = nav_timegps_by_itow[itow]

        nav_epochs.append(NavEpoch(
            itow_ms=itow,
            gps_tow=gps_tow,
            clk_bias=clk_bias,
            clk_drift=clk_drift,
        ))

    return nav_epochs, raw_epochs


def detect_resets(
    nav_epochs: list[NavEpoch],
    raw_epochs: list[RawEpoch],
) -> list[float]:
    """Detect clock resets from navigation and raw epoch data.

    Returns:
        List of receiver-time instants (TOW) at which resets occurred (sorted).
    """
    reset_t_rcvr: list[float] = []

    # Check raw epochs for reset flags
    for raw_epoch in raw_epochs:
        if raw_epoch.reset_flag:
            if not any(abs(t - raw_epoch.rcv_tow) < 0.0001 for t in reset_t_rcvr):
                reset_t_rcvr.append(raw_epoch.rcv_tow)

    # Check nav epochs for discontinuities in t_rcvr sequence
    for i in range(1, len(nav_epochs)):
        prev_epoch = nav_epochs[i - 1]
        curr_epoch = nav_epochs[i]

        delta_t = curr_epoch.t_rcvr - prev_epoch.t_rcvr
        abs_delta = abs(delta_t)
        delta_from_nearest_second = abs_delta - round(abs_delta)

        if DISCONTINUITY_THRESHOLD <= abs(delta_from_nearest_second) <= DISCONTINUITY_MAX:
            reset_instant = curr_epoch.t_rcvr
            if not any(abs(t - reset_instant) < 0.0001 for t in reset_t_rcvr):
                reset_t_rcvr.append(reset_instant)

    return sorted(reset_t_rcvr)


def interpolate_clk_bias(
    t_rcvr_target: float,
    nav_epochs: list[NavEpoch],
    reset_t_rcvr: list[float],
) -> float:
    """Interpolate clock bias at a receiver time.

    Uses the same algorithm as fixobstime.py.

    Args:
        t_rcvr_target: Receiver time (TOW) at which to interpolate
        nav_epochs: Sorted list of navigation epochs
        reset_t_rcvr: Sorted list of reset times (TOW)

    Returns:
        Interpolated clock bias in seconds

    Raises:
        ValueError: If no safe interpolation is possible
    """
    if not nav_epochs:
        raise ValueError("No navigation epochs available")

    # Find nearest preceding and following nav samples (binary search).
    # Cache the t_rcvr values so repeated calls don't rebuild the list.
    # Key by list identity: run() passes the same nav_epochs list each time.
    if not hasattr(interpolate_clk_bias, "_t_rcvr_cache"):
        setattr(interpolate_clk_bias, "_t_rcvr_cache", {})
    t_rcvr_cache: dict[int, list[float]] = getattr(interpolate_clk_bias, "_t_rcvr_cache")

    cache_key = id(nav_epochs)
    t_values = t_rcvr_cache.get(cache_key)
    if (
        t_values is None
        or len(t_values) != len(nav_epochs)
        or (t_values and (
            t_values[0] != nav_epochs[0].t_rcvr or t_values[-1] != nav_epochs[-1].t_rcvr
        ))
    ):
        t_values = [e.t_rcvr for e in nav_epochs]
        t_rcvr_cache[cache_key] = t_values

    idx = bisect.bisect_left(t_values, t_rcvr_target)
    if idx < len(nav_epochs) and t_values[idx] == t_rcvr_target:
        return nav_epochs[idx].clk_bias

    prev_epoch = nav_epochs[idx - 1] if idx > 0 else None
    next_epoch = nav_epochs[idx] if idx < len(nav_epochs) else None

    def crosses_reset_inclusive_end(t_start: float, t_end: float) -> bool:
        """Check if (t_start, t_end] contains any reset instant.

        Resets are recorded at the receiver-time instant *after* a discrete step.
        A sample exactly at a reset instant is therefore part of the *post-reset*
        segment and must not be used to interpolate values in the pre-reset segment.
        """
        for reset_t in reset_t_rcvr:
            if t_start < reset_t <= t_end:
                return True
        return False

    # Check if each candidate is usable without crossing a reset
    prev_ok = prev_epoch is not None and not crosses_reset_inclusive_end(prev_epoch.t_rcvr, t_rcvr_target)
    next_ok = next_epoch is not None and not crosses_reset_inclusive_end(t_rcvr_target, next_epoch.t_rcvr)

    # Prefer two-sample interpolation if both samples are usable
    if prev_ok and next_ok and prev_epoch is not None and next_epoch is not None:
        dt = next_epoch.t_rcvr - prev_epoch.t_rcvr
        if dt == 0:
            return prev_epoch.clk_bias

        alpha = (t_rcvr_target - prev_epoch.t_rcvr) / dt
        clk_bias = prev_epoch.clk_bias + alpha * (next_epoch.clk_bias - prev_epoch.clk_bias)
        return clk_bias

    # Fall back to one-sample propagation using clk_drift
    if prev_ok and prev_epoch is not None:
        dt = t_rcvr_target - prev_epoch.t_rcvr
        return prev_epoch.clk_bias + prev_epoch.clk_drift * dt

    if next_ok and next_epoch is not None:
        dt = t_rcvr_target - next_epoch.t_rcvr
        return next_epoch.clk_bias + next_epoch.clk_drift * dt

    raise ValueError(
        f"Cannot interpolate clock bias at t_rcvr={t_rcvr_target}: "
        f"all candidates cross reset boundaries"
    )


def parse_clk_line(line: str) -> tuple[int, float, float]:
    """Parse an AR line from the CLK file.

    Args:
        line: A line starting with "AR" from the CLK file

    Returns:
        Tuple of (week, tow, clock_offset) where:
        - week: GPS week number
        - tow: Time of week in seconds (receiver time)
        - clock_offset: Clock offset in seconds

    Raises:
        ValueError: If the line format is invalid
    """
    parts = line.split()

    if len(parts) < 10:
        raise ValueError("Invalid AR line: expected at least 10 fields")

    if parts[0] != "AR":
        raise ValueError("Line does not start with 'AR'")

    try:
        year = int(parts[2])
        month = int(parts[3])
        day = int(parts[4])
        hour = int(parts[5])
        minute = int(parts[6])
        second = float(parts[7])
        clock_offset = float(parts[9])

        week, tow = calendar_to_gps_tow(year, month, day, hour, minute, second)

        return week, tow, clock_offset

    except (ValueError, IndexError) as e:
        raise ValueError(f"Failed to parse AR line: {e}") from e


def format_rfc3339(week: int, tow: float) -> str:
    """Format GPS week/TOW as RFC3339 string with millisecond precision."""
    year, month, day, hour, minute, second = gps_tow_to_calendar(tow, week)

    # Handle fractional seconds
    int_second = int(second)
    frac = second - int_second
    milliseconds = int(round(frac * 1_000))

    # Handle rounding overflow
    if milliseconds >= 1_000:
        milliseconds = 0
        int_second += 1
        if int_second >= 60:
            int_second = 0
            minute += 1
            if minute >= 60:
                minute = 0
                hour += 1
                if hour >= 24:
                    hour = 0
                    # Would need to increment day, but this is rare enough to ignore

    return f"{year:04d}-{month:02d}-{day:02d}T{hour:02d}:{minute:02d}:{int_second:02d}.{milliseconds:03d}Z"


def nearest_millisecond_seconds(x: float) -> float:
    """Round x to the nearest integer millisecond, in seconds."""
    ms = x / 0.001
    if ms >= 0:
        ms_rounded = math.floor(ms + 0.5)
    else:
        ms_rounded = -math.floor(-ms + 0.5)
    return ms_rounded * 0.001


def nearest_integer(x: float) -> int:
    """Round to nearest integer with ties away from zero."""
    if x >= 0:
        return int(math.floor(x + 0.5))
    return -int(math.floor(-x + 0.5))


def seconds_to_ms(t: float) -> int:
    """Convert seconds to an integer millisecond tick (nearest-ms)."""
    return int(round(t * 1000.0))


def normalize_offset_seconds(raw_offset_s: float) -> float:
    """Reduce an offset to within about ±0.5 seconds by removing whole seconds."""
    return raw_offset_s - float(nearest_integer(raw_offset_s))


def find_nearest_index(x: float, sorted_values: list[float]) -> int:
    """Return index of the element in sorted_values closest to x."""
    if not sorted_values:
        raise ValueError("Empty sorted_values")

    idx = bisect.bisect_left(sorted_values, x)
    if idx <= 0:
        return 0
    if idx >= len(sorted_values):
        return len(sorted_values) - 1

    before = idx - 1
    after = idx
    if abs(sorted_values[after] - x) < abs(x - sorted_values[before]):
        return after
    return before


def match_raw_epoch_by_tow_ms(
    tow_label: float,
    raw_by_ms: dict[int, RawEpoch],
) -> RawEpoch:
    """Match a CLK epoch label to RXM-RAWX by integer-millisecond time tag.

    The CLK epoch labels should correspond to measurement epochs, and RXM-RAWX
    rcvTow is the authoritative measurement time tag. We match by rounding both
    to the nearest millisecond and requiring an exact millisecond match.
    """
    if not raw_by_ms:
        raise ValueError("No RXM-RAWX epochs available")

    tow_ms = seconds_to_ms(tow_label)
    raw_epoch = raw_by_ms.get(tow_ms)
    if raw_epoch is None:
        raise ValueError(
            f"No RXM-RAWX epoch matching CLK tow={tow_label:.6f} (tow_ms={tow_ms})"
        )
    return raw_epoch


def estimate_measurement_epoch_offset(
    rcv_tow_meas: float,
    nav_t_rcvr_sorted: list[float],
    *,
    max_abs_offset_s: float = 0.05,
) -> float:
    """Estimate measurement-epoch offset relative to nav epochs, in seconds.

    Uses RXM-RAWX rcv_tow for the measurement epoch and NAV-derived receiver time
    t_rcvr = gps_tow + clk_bias for the nav epochs, then reduces the difference modulo
    1 second so missing nav epochs don't produce spurious ~1s offsets.
    """
    if not nav_t_rcvr_sorted:
        raise ValueError("No navigation epochs available")

    nav_idx = find_nearest_index(rcv_tow_meas, nav_t_rcvr_sorted)
    nav_t_rcvr = nav_t_rcvr_sorted[nav_idx]
    raw_offset_s = rcv_tow_meas - nav_t_rcvr
    offset_s = normalize_offset_seconds(raw_offset_s)

    if abs(offset_s) > max_abs_offset_s:
        raise ValueError(
            f"Implausible measurement-vs-nav offset {offset_s:.6f}s at rcv_tow={rcv_tow_meas:.6f} "
            f"(nearest nav t_rcvr={nav_t_rcvr:.6f})"
        )

    return offset_s


def run(
    ubx_file: BinaryIO,
    clk_file: TextIO,
    on_result: Callable[[float, str], None],
) -> None:
    """Process UBX and CLK data, call on_result for each epoch.

    Args:
        ubx_file: Binary stream containing u-blox protocol messages
        clk_file: Text stream containing PPP clock solution (RINEX clock format)
        on_result: Callback called with (error_seconds, timestamp_rfc3339) for each epoch
    """
    # Parse UBX data
    nav_epochs, raw_epochs = parse_ubx(ubx_file)

    if not nav_epochs:
        print("Error: No navigation epochs found in UBX file", file=sys.stderr)
        return

    # Sort nav_epochs by t_rcvr
    nav_epochs_sorted = sorted(nav_epochs, key=lambda e: e.t_rcvr)
    nav_t_rcvr_sorted = [e.t_rcvr for e in nav_epochs_sorted]

    raw_epochs_sorted = sorted(raw_epochs, key=lambda e: e.rcv_tow)
    raw_by_ms: dict[int, RawEpoch] = {}
    for raw_epoch in raw_epochs_sorted:
        raw_by_ms.setdefault(seconds_to_ms(raw_epoch.rcv_tow), raw_epoch)

    # Detect clock resets
    reset_t_rcvr = detect_resets(nav_epochs, raw_epochs)

    # Get GPS week from first nav epoch (for week rollover handling)
    # Actually we get week from each CLK line

    # Skip CLK header
    for line in clk_file:
        if "END OF HEADER" in line:
            break

    # Process CLK data lines
    for line in clk_file:
        if not line.startswith("AR"):
            continue

        try:
            week, tow, clock_offset = parse_clk_line(line)

            # The CLK epoch time corresponds to the measurement epoch label (from the .obs/.clk).
            # Use RXM-RAWX rcv_tow to anchor the receiver-time tag of that measurement epoch.
            raw_epoch = match_raw_epoch_by_tow_ms(tow, raw_by_ms)
            t_rcvr_meas = raw_epoch.rcv_tow

            # Estimate the measurement-vs-nav epoch offset using nav receiver-time tags.
            meas_offset = estimate_measurement_epoch_offset(t_rcvr_meas, nav_t_rcvr_sorted)
            t_rcvr_nav = t_rcvr_meas - meas_offset

            # Interpolate clk_bias at the corresponding nav epoch receiver time
            clk_bias = interpolate_clk_bias(t_rcvr_nav, nav_epochs_sorted, reset_t_rcvr)

            # Convert PPP's clock offset from the measurement time label to the nav epoch time.
            clock_offset_corrected = clock_offset - meas_offset

            # PPS error estimate (excluding quantization)
            error = clk_bias - clock_offset_corrected

            # Format output
            t_read = format_rfc3339(week, tow)
            on_result(error, t_read)

        except ValueError as e:
            print(f"Warning: Skipping epoch: {e}", file=sys.stderr)
            continue


def main(argv: list[str]) -> None:
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="Compute PPS timing error from UBX and PPP clock data."
    )
    parser.add_argument("ubx_file", help="Input .ubx file")
    parser.add_argument("clk_file", help="Input .clk file from PPP (RINEX clock format)")
    parser.add_argument(
        "--chan", default="A->B",
        help="Channel identifier for output (default: A->B)"
    )
    parser.add_argument(
        "-j", "--jsonl", action="store_true",
        help="Output in JSON Lines format (default: plain text)"
    )

    args = parser.parse_args(argv)

    def write_json_line(error: float, t_read: str) -> None:
        try:
            record = {
                "chan": args.chan,
                "interval": f"{error:.12f}",
                "tRead": t_read,
            }
            sys.stdout.write(json.dumps(record) + "\n")
        except BrokenPipeError:
            sys.exit(0)

    def write_text_line(error: float, t_read: str) -> None:
        try:
            # Format with leading space for positive numbers to align decimal points
            if error >= 0:
                error_str = f" {error:.12f}"
            else:
                error_str = f"{error:.12f}"
            sys.stdout.write(f"{t_read} {error_str}\n")
        except BrokenPipeError:
            sys.exit(0)

    output_fn = write_json_line if args.jsonl else write_text_line

    with open(args.ubx_file, "rb") as ubx_f:
        with open(args.clk_file) as clk_f:
            run(ubx_f, clk_f, output_fn)


if __name__ == "__main__":
    main(sys.argv[1:])
