#!/usr/bin/env python3
"""Compute receiver time-solution error from UBX and PPP clock data.

This tool combines:
- PPP clock solution (.clk file) providing clock offset at measurement epochs
- UBX binary data providing the receiver's real-time clock bias estimate

to compute the receiver's GPS time-solution error (estimated minus true).
"""

from __future__ import annotations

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

# Leap second constants (as of 2025)
# TAI-UTC offset in seconds (updated when leap seconds are added)
TAI_UTC_OFFSET = 37

# GPS-TAI offset (fixed since GPS epoch: GPS = TAI - 19)
GPS_TAI_OFFSET = 19

# Derived: GPS-UTC offset in seconds (GPS is ahead of UTC by this amount)
GPS_UTC_OFFSET = TAI_UTC_OFFSET - GPS_TAI_OFFSET  # = 18

# Threshold for detecting ~1 ms discontinuity (with some tolerance)
DISCONTINUITY_THRESHOLD = 0.0009  # 0.9 ms
DISCONTINUITY_MAX = 0.0011  # 1.1 ms

# Internal time representation
# InternalTime is an offset in seconds from internal_epoch (float64).
# Important: for nanosecond-level work, avoid constructing "absolute GPS seconds"
# as a single large float like `week * SECONDS_PER_WEEK + tow`. At ~1.4e9 seconds
# since GPS epoch, float64 spacing is ~2e-7 seconds (hundreds of ns). For
# InternalTime computations, form the (week*SECONDS_PER_WEEK - internal_epoch)
# difference in integer space first, then add the (small) TOW float.
# This representation:
# - Is immune to GPS week rollovers (time is monotonic)
# - Keeps magnitudes small for good float64 precision
# - Makes epoch matching unambiguous across week boundaries
InternalTime = float  # type alias

# Internal epoch is an integer count of seconds since GPS epoch (1980-01-06 00:00:00 GPST)
InternalEpoch = int  # type alias


@dataclass
class ErrorStats:
    """Statistics for time-solution error."""

    count: int
    max_abs: float
    avg_abs: float
    avg: float

    def format_output(self) -> str:
        """Format statistics as human-readable text."""
        from datetime import timedelta

        def format_duration(seconds: float) -> str:
            """Format a duration in seconds with appropriate precision."""
            if seconds < 0:
                sign = "-"
                seconds = abs(seconds)
            else:
                sign = ""

            if seconds < 1e-6:
                return f"{sign}{seconds * 1e9:.1f} ns"
            elif seconds < 1e-3:
                return f"{sign}{seconds * 1e6:.2f} µs"
            else:
                # Use timedelta for larger durations
                td = timedelta(seconds=seconds)
                return f"{sign}{td}"

        lines = [
            f"Epochs processed: {self.count}",
            f"Max absolute error: {format_duration(self.max_abs)}",
            f"Average absolute error: {format_duration(self.avg_abs)}",
            f"Mean error: {format_duration(self.avg)}",
        ]
        return "\n".join(lines)


class StatsCollector:
    """Collects error statistics from processing results."""

    def __init__(self) -> None:
        """Initialize the stats collector."""
        self.errors: list[float] = []

    def collect(self, error: float, _timestamp: str) -> None:
        """Callback to collect an error value.

        Args:
            error: The error value in seconds
            _timestamp: The timestamp (ignored, only error is collected)
        """
        self.errors.append(error)

    def compute_stats(self) -> ErrorStats:
        """Compute statistics from collected errors.

        Returns:
            ErrorStats with computed statistics

        Raises:
            ValueError: If no errors were collected
        """
        if not self.errors:
            raise ValueError("No errors collected")

        abs_errors = [abs(e) for e in self.errors]
        return ErrorStats(
            count=len(self.errors),
            max_abs=max(abs_errors),
            avg_abs=sum(abs_errors) / len(self.errors),
            avg=sum(self.errors) / len(self.errors),
        )


def compose_handlers(
    *handlers: Callable[[float, str], None],
) -> Callable[[float, str], None]:
    """Compose multiple result handlers into a single handler.

    Args:
        *handlers: Variable number of handler functions that accept (error, timestamp)

    Returns:
        A single handler that calls all provided handlers in order
    """

    def combined_handler(error: float, timestamp: str) -> None:
        for handler in handlers:
            handler(error, timestamp)

    return combined_handler


@dataclass
class NavEpoch:
    """Navigation epoch data derived from NAV-CLOCK and NAV-TIMEGPS messages.

    Uses InternalTime representation for monotonicity across GPS week boundaries.

    Attributes:
        itow_ms: Integer time-of-week in milliseconds (from NAV-CLOCK/NAV-TIMEGPS)
        t_gps: GPS time in InternalTime representation (GPS TOW converted to InternalTime)
        clk_bias: Receiver clock bias in seconds
        clk_drift: Receiver clock drift in seconds/second
    """
    itow_ms: int
    t_gps: InternalTime
    clk_bias: float
    clk_drift: float

    @property
    def t_rcvr(self) -> InternalTime:
        """Receiver time = t_gps + clk_bias (in InternalTime representation)."""
        return self.t_gps + self.clk_bias


@dataclass
class RawEpoch:
    """Raw measurement epoch data from RXM-RAWX messages.

    Uses InternalTime representation for monotonicity across GPS week boundaries.

    Attributes:
        t_rcv: Receiver time in InternalTime representation
        reset_flag: Clock reset indicator from recStat bit 1
    """
    t_rcv: InternalTime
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

    # Avoid constructing a single huge float (precision loss at ns scale).
    gps_week = total_days // 7
    day_of_week = total_days - gps_week * 7
    tow = day_of_week * SECONDS_PER_DAY + (hour * 3600 + minute * 60 + second)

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
    # Avoid constructing a single huge float for total_seconds (precision loss at ns scale).
    # Split into integer seconds and fractional seconds early.
    tow_int = int(tow)
    tow_frac = tow - float(tow_int)
    total_seconds_int = week * SECONDS_PER_WEEK + tow_int
    total_days = total_seconds_int // SECONDS_PER_DAY
    remaining_seconds_int = total_seconds_int % SECONDS_PER_DAY
    remaining_seconds = float(remaining_seconds_int) + tow_frac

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
    remaining_seconds -= hour * 3600
    minute = int(remaining_seconds // 60)
    second = remaining_seconds - minute * 60

    return year, month, day, hour, minute, second


def gps_week_tow_to_abs_seconds(week: int, tow_s: float) -> float:
    """Convert GPS week and time-of-week to absolute GPS seconds.

    Args:
        week: GPS week number since GPS epoch (1980-01-06)
        tow_s: Time of week in seconds (0.0 - 604799.999...)

    Returns:
        Absolute GPS seconds since GPS epoch (1980-01-06 00:00:00 GPST)
    """
    return week * SECONDS_PER_WEEK + tow_s


def abs_seconds_to_gps_week_tow(t_abs: float) -> tuple[int, float]:
    """Convert absolute GPS seconds to GPS week and time-of-week.

    Args:
        t_abs: Absolute GPS seconds since GPS epoch

    Returns:
        Tuple of (gps_week, tow) where:
        - gps_week: GPS week number since GPS epoch
        - tow: Time of week in seconds (0.0 - 604799.999...)
    """
    gps_week = int(t_abs // SECONDS_PER_WEEK)
    tow = t_abs % SECONDS_PER_WEEK
    return gps_week, tow


def calendar_to_abs_gps_seconds(
    year: int, month: int, day: int, hour: int, minute: int, second: float
) -> float:
    """Convert calendar date/time (in GPST) to absolute GPS seconds.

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
        Absolute GPS seconds since GPS epoch (1980-01-06 00:00:00 GPST)
    """
    week, tow = calendar_to_gps_tow(year, month, day, hour, minute, second)
    return gps_week_tow_to_abs_seconds(week, tow)


def abs_gps_seconds_to_calendar(
    t_abs: float,
) -> tuple[int, int, int, int, int, float]:
    """Convert absolute GPS seconds to calendar date/time (in GPST).

    All output times are in GPS time (GPST), not UTC.
    No leap second handling is performed.

    Args:
        t_abs: Absolute GPS seconds since GPS epoch (1980-01-06 00:00:00 GPST)

    Returns:
        Tuple of (year, month, day, hour, minute, second) where:
        - year, month, day: Calendar date
        - hour, minute: Time components
        - second: Seconds with fractional part
    """
    week, tow = abs_seconds_to_gps_week_tow(t_abs)
    return gps_tow_to_calendar(tow, week)


def to_internal(t_abs: float, internal_epoch: int) -> InternalTime:
    """Convert absolute GPS seconds to internal time.

    Args:
        t_abs: Absolute GPS seconds since GPS epoch
        internal_epoch: Internal epoch in seconds since GPS epoch

    Returns:
        InternalTime (offset in seconds from internal_epoch)
    """
    return t_abs - internal_epoch


def week_tow_to_internal(week: int, tow_s: float, internal_epoch: InternalEpoch) -> InternalTime:
    """Convert GPS week/TOW to InternalTime without large-float precision loss."""
    return tow_s + float(week * SECONDS_PER_WEEK - internal_epoch)


def from_internal(t: InternalTime, internal_epoch: int) -> float:
    """Convert internal time to absolute GPS seconds.

    Args:
        t: InternalTime (offset in seconds from internal_epoch)
        internal_epoch: Internal epoch in seconds since GPS epoch

    Returns:
        Absolute GPS seconds since GPS epoch
    """
    return t + internal_epoch


def internal_ms_tick(t: InternalTime) -> int:
    """Convert InternalTime to nearest-millisecond integer key.

    This is useful for matching/grouping epochs that are conceptually
    millisecond-aligned but may have slight float representation differences.

    Args:
        t: InternalTime in seconds

    Returns:
        Integer millisecond tick (nearest-ms)
    """
    return int(round(t * 1000.0))


def create_internal_epoch_from_abs(t_abs: float) -> InternalEpoch:
    """Create an internal epoch from an absolute GPS time.

    Rounds down to the nearest integer second.

    Args:
        t_abs: Absolute GPS seconds since GPS epoch

    Returns:
        InternalEpoch (integer seconds since GPS epoch)
    """
    return int(t_abs)


def create_internal_epoch_from_week_tow(week: int, tow_s: float) -> InternalEpoch:
    """Create an internal epoch from GPS week and time-of-week.

    Rounds down to the nearest integer second.

    Args:
        week: GPS week number
        tow_s: Time of week in seconds

    Returns:
        InternalEpoch (integer seconds since GPS epoch)
    """
    # Avoid float construction: week*SECONDS_PER_WEEK is exact integer seconds.
    # int(tow_s) truncates the fractional part, matching int(week*... + tow_s) for tow_s >= 0.
    return week * SECONDS_PER_WEEK + int(tow_s)


def parse_ubx(ubx_stream: BinaryIO) -> tuple[list[NavEpoch], list[RawEpoch], InternalEpoch]:
    """Parse .ubx file and extract navigation and raw measurement epoch data.

    Extracts internal_epoch from the first NAV-TIMEGPS message and converts
    all timestamps to InternalTime representation for monotonicity across
    week boundaries.

    Args:
        ubx_stream: Binary stream containing u-blox protocol messages

    Returns:
        Tuple of (nav_epochs, raw_epochs, internal_epoch) where:
        - nav_epochs: List of NavEpoch with times in InternalTime
        - raw_epochs: List of RawEpoch with times in InternalTime
        - internal_epoch: InternalEpoch (integer seconds since GPS epoch) used as reference
    """
    paired_nav_epochs: list[tuple[int, int, float, float, float]] = []  # (itow, week, gps_tow, clk_bias, clk_drift)
    raw_epochs_raw: list[tuple[int, float, bool]] = []  # (week, rcv_tow, reset_flag)

    # Pairing state for NAV-CLOCK and NAV-TIMEGPS.
    #
    # We assume NAV-TIMEGPS and NAV-CLOCK are each time-ordered and typically appear
    # adjacent (or close) in the stream. Keep only the most recent unmatched message
    # for each type and pair when their iTOW matches.
    pending_timegps: tuple[int, int, float] | None = None  # (itow_ms, week, gps_tow)
    pending_clock: tuple[int, float, float] | None = None  # (itow_ms, clk_bias, clk_drift)
    first_nav_timegps: tuple[int, float] | None = None
    last_timegps_abs_ns: int | None = None
    last_timegps_fields: tuple[int, int] | None = None  # (week, itow_ms)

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
                raw_epochs_raw.append((week, rcv_tow, reset_flag))

        elif msg_class == 0x01 and msg_id == 0x20:  # NAV-TIMEGPS
            if length >= 16:
                itow, ftow, week = struct.unpack('<IiH', payload[:10])
                # Sanity check: NAV-TIMEGPS time fields should increase monotonically.
                abs_ns = week * SECONDS_PER_WEEK * 1_000_000_000 + itow * 1_000_000 + int(ftow)
                if last_timegps_abs_ns is not None and abs_ns <= last_timegps_abs_ns:
                    prev_week, prev_itow = last_timegps_fields if last_timegps_fields is not None else (-1, -1)
                    raise ValueError(
                        "NAV-TIMEGPS not monotonically increasing: "
                        f"prev week={prev_week} itow_ms={prev_itow}, "
                        f"curr week={week} itow_ms={itow}"
                    )
                last_timegps_abs_ns = abs_ns
                last_timegps_fields = (week, itow)

                # Ignore polled/async NAV-TIMEGPS messages that do not correspond to the
                # 1 Hz navigation epoch (integer-second iTOW). u-center polling can inject
                # additional messages at arbitrary iTOW values.
                if itow % 1000 != 0:
                    i = msg_end
                    continue
                gps_tow = itow / 1000.0 + ftow / 1e9
                if first_nav_timegps is None:
                    first_nav_timegps = (week, gps_tow)

                # Pair immediately if we already have NAV-CLOCK for this iTOW
                if pending_clock is not None and pending_clock[0] == itow:
                    _itow, clk_bias, clk_drift = pending_clock
                    pending_clock = None
                    paired_nav_epochs.append((itow, week, gps_tow, clk_bias, clk_drift))
                else:
                    pending_timegps = (itow, week, gps_tow)

        elif msg_class == 0x01 and msg_id == 0x22:  # NAV-CLOCK
            if length >= 20:
                itow, clk_b, clk_d = struct.unpack('<Iii', payload[:12])
                # Ignore polled/async NAV-CLOCK messages that do not correspond to the
                # 1 Hz navigation epoch (integer-second iTOW).
                if itow % 1000 != 0:
                    i = msg_end
                    continue
                clk_bias = clk_b / 1e9
                clk_drift = clk_d / 1e9

                # Pair immediately if we already have NAV-TIMEGPS for this iTOW
                if pending_timegps is not None and pending_timegps[0] == itow:
                    _itow, week, gps_tow = pending_timegps
                    pending_timegps = None
                    paired_nav_epochs.append((itow, week, gps_tow, clk_bias, clk_drift))
                else:
                    pending_clock = (itow, clk_bias, clk_drift)

        i = msg_end

    # Create internal_epoch from first NAV-TIMEGPS
    if first_nav_timegps is None:
        raise ValueError("No NAV-TIMEGPS messages found in UBX file")

    internal_epoch = create_internal_epoch_from_week_tow(first_nav_timegps[0], first_nav_timegps[1])

    # Convert paired nav epochs to InternalTime
    nav_epochs: list[NavEpoch] = []
    for itow, week, gps_tow, clk_bias, clk_drift in paired_nav_epochs:
        t_gps = week_tow_to_internal(week, gps_tow, internal_epoch)

        nav_epochs.append(NavEpoch(
            itow_ms=itow,
            t_gps=t_gps,
            clk_bias=clk_bias,
            clk_drift=clk_drift,
        ))

    # Convert raw epochs to InternalTime
    raw_epochs: list[RawEpoch] = []
    for week, rcv_tow, reset_flag in raw_epochs_raw:
        t_rcv = week_tow_to_internal(week, rcv_tow, internal_epoch)
        raw_epochs.append(RawEpoch(t_rcv=t_rcv, reset_flag=reset_flag))

    return nav_epochs, raw_epochs, internal_epoch


def detect_resets(
    nav_epochs: list[NavEpoch],
    raw_epochs: list[RawEpoch],
) -> list[InternalTime]:
    """Detect clock resets from navigation and raw epoch data.

    Works in InternalTime representation for monotonicity across week boundaries.

    Returns:
        List of receiver-time instants (in InternalTime) at which resets occurred (sorted).
    """
    reset_t_internal: list[InternalTime] = []

    # Check raw epochs for reset flags
    for raw_epoch in raw_epochs:
        if raw_epoch.reset_flag:
            if not any(abs(t - raw_epoch.t_rcv) < 0.0001 for t in reset_t_internal):
                reset_t_internal.append(raw_epoch.t_rcv)

    # Check nav epochs for discontinuities in t_rcvr sequence
    for i in range(1, len(nav_epochs)):
        prev_epoch = nav_epochs[i - 1]
        curr_epoch = nav_epochs[i]

        delta_t = curr_epoch.t_rcvr - prev_epoch.t_rcvr
        abs_delta = abs(delta_t)
        delta_from_nearest_second = abs_delta - round(abs_delta)

        if DISCONTINUITY_THRESHOLD <= abs(delta_from_nearest_second) <= DISCONTINUITY_MAX:
            reset_instant = curr_epoch.t_rcvr
            if not any(abs(t - reset_instant) < 0.0001 for t in reset_t_internal):
                reset_t_internal.append(reset_instant)

    return sorted(reset_t_internal)


def interpolate_clk_bias(
    t_rcvr_target: InternalTime,
    nav_epochs: list[NavEpoch],
    reset_t_internal: list[InternalTime],
) -> float:
    """Interpolate clock bias at a receiver time.

    Works in InternalTime representation for monotonicity across week boundaries.

    Args:
        t_rcvr_target: Receiver time (in InternalTime) at which to interpolate
        nav_epochs: Sorted list of navigation epochs
        reset_t_internal: Sorted list of reset times (in InternalTime)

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
    t_rcvr_cache: dict[int, list[InternalTime]] = getattr(interpolate_clk_bias, "_t_rcvr_cache")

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

    def crosses_reset_inclusive_end(t_start: InternalTime, t_end: InternalTime) -> bool:
        """Check if (t_start, t_end] contains any reset instant.

        Resets are recorded at the receiver-time instant *after* a discrete step.
        A sample exactly at a reset instant is therefore part of the *post-reset*
        segment and must not be used to interpolate values in the pre-reset segment.
        """
        for reset_t in reset_t_internal:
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
        f"Cannot interpolate clock bias at t_rcvr_target={t_rcvr_target}: "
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
    """Format GPS week/TOW as RFC3339 UTC string with millisecond precision."""
    # Convert GPST to UTC by subtracting the leap second offset
    t_abs_gps = gps_week_tow_to_abs_seconds(week, tow)
    t_abs_utc = t_abs_gps - GPS_UTC_OFFSET
    year, month, day, hour, minute, second = abs_gps_seconds_to_calendar(t_abs_utc)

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


def match_raw_epoch_by_internal_ms_tick(
    ms_tick: int,
    raw_by_ms: dict[int, tuple[RawEpoch, InternalTime]],
) -> tuple[RawEpoch, InternalTime]:
    """Match a CLK epoch to RXM-RAWX by InternalTime millisecond tick.

    Uses InternalTime millisecond ticks for matching, which are monotonic across
    GPS week boundaries. Both CLK and RXM-RAWX epochs are rounded to the nearest
    millisecond and matched by exact tick value.

    Args:
        ms_tick: InternalTime millisecond tick (from internal_ms_tick())
        raw_by_ms: Dictionary of RawEpoch entries keyed by InternalTime ms tick

    Returns:
        Tuple of (raw_epoch, t_rcvr_internal) where t_rcvr_internal is the receiver
        time in InternalTime representation.

    Raises:
        ValueError: If no matching RXM-RAWX epoch is found or dict is empty.
    """
    if not raw_by_ms:
        raise ValueError("No RXM-RAWX epochs available")

    result = raw_by_ms.get(ms_tick)
    if result is None:
        raise ValueError(
            f"No RXM-RAWX epoch matching internal ms_tick={ms_tick}"
        )
    return result


def choose_measurement_epoch_offset(
    t_rcvr_meas: InternalTime,
    clock_offset: float,
    nav_epochs_sorted: list[NavEpoch],
    nav_t_rcvr_sorted: list[InternalTime],
    reset_t_internal: list[InternalTime],
    *,
    max_abs_offset_s: float = 0.05,
    search_radius: int = 3,
) -> float:
    """Choose the measurement-vs-nav offset in the presence of missing nav epochs.

    When NAV epochs are missing around a clock step/reset, a simple nearest-nav
    heuristic can select an offset that is wrong by ~1 ms. Resolve this by trying
    offsets implied by a small set of nearby nav candidates and picking the one
    that yields the smallest residual timing error (PPP clock offset vs
    interpolated nav clock bias).
    """
    if not nav_t_rcvr_sorted:
        raise ValueError("No navigation epochs available")
    if len(nav_t_rcvr_sorted) != len(nav_epochs_sorted):
        raise ValueError("nav_t_rcvr_sorted and nav_epochs_sorted must be aligned")

    idx = bisect.bisect_left(nav_t_rcvr_sorted, t_rcvr_meas)
    start = max(0, idx - search_radius)
    end = min(len(nav_t_rcvr_sorted) - 1, idx + search_radius)

    best_offset: float | None = None
    best_score = float("inf")

    for j in range(start, end + 1):
        nav_t = nav_t_rcvr_sorted[j]
        raw_offset_s = t_rcvr_meas - nav_t
        offset_s = normalize_offset_seconds(raw_offset_s)
        if abs(offset_s) > max_abs_offset_s:
            continue

        t_rcvr_nav = t_rcvr_meas - offset_s
        try:
            clk_bias = interpolate_clk_bias(t_rcvr_nav, nav_epochs_sorted, reset_t_internal)
        except ValueError:
            continue

        # Convert PPP's clock offset from measurement label to nav epoch time, then compare.
        error = (clock_offset - offset_s) - clk_bias
        score = abs(error)
        if score < best_score:
            best_score = score
            best_offset = offset_s

    if best_offset is not None:
        return best_offset

    # If we cannot find any candidate that both yields a plausible offset and
    # supports safe clk_bias interpolation, treat it as a hard error. Returning a
    # heuristic fallback here risks reintroducing the ~1ms ambiguity this function
    # is meant to resolve.
    raise ValueError(
        "Cannot choose measurement-vs-nav offset: no nearby nav candidate produced "
        "a plausible offset and a usable clk_bias interpolation"
    )


def run(
    ubx_file: BinaryIO,
    clk_file: TextIO,
    on_result: Callable[[float, str], None],
) -> None:
    """Process UBX and CLK data, call on_result for each epoch.

    Uses InternalTime representation for all time computations, including
    epoch matching, interpolation, and reset detection. This ensures correct
    handling across GPS week boundaries where GPS TOW values repeat.

    Args:
        ubx_file: Binary stream containing u-blox protocol messages
        clk_file: Text stream containing PPP clock solution (RINEX clock format)
        on_result: Callback called with (error_seconds, timestamp_rfc3339) for each epoch,
            where error_seconds is the GPS time-solution error (estimated minus true)
    """
    # Parse UBX data (includes internal_epoch)
    try:
        nav_epochs, raw_epochs, internal_epoch = parse_ubx(ubx_file)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return

    if not nav_epochs:
        print("Error: No navigation epochs found in UBX file", file=sys.stderr)
        return

    # Sort nav_epochs by t_rcvr (in InternalTime)
    nav_epochs_sorted = sorted(nav_epochs, key=lambda e: e.t_rcvr)
    nav_t_rcvr_sorted = [e.t_rcvr for e in nav_epochs_sorted]

    # Build raw epoch lookup by InternalTime millisecond tick (monotonic across week boundaries)
    raw_epochs_sorted = sorted(raw_epochs, key=lambda e: e.t_rcv)
    raw_by_ms: dict[int, tuple[RawEpoch, InternalTime]] = {}
    for raw_epoch in raw_epochs_sorted:
        # Key by internal_ms_tick for monotonicity across week boundaries
        ms_tick = internal_ms_tick(raw_epoch.t_rcv)
        raw_by_ms.setdefault(ms_tick, (raw_epoch, raw_epoch.t_rcv))

    # Detect clock resets (returns InternalTime instants)
    reset_t_internal = detect_resets(nav_epochs, raw_epochs)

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
            # Convert CLK epoch to InternalTime for matching across week boundaries.
            t_clk_internal = week_tow_to_internal(week, tow, internal_epoch)
            ms_tick_clk = internal_ms_tick(t_clk_internal)

            # Match by InternalTime millisecond tick (monotonic across week boundaries).
            raw_epoch, t_rcvr_meas = match_raw_epoch_by_internal_ms_tick(ms_tick_clk, raw_by_ms)

            # Estimate the measurement-vs-nav epoch offset using nav receiver-time tags.
            # Work entirely in InternalTime space.
            meas_offset = choose_measurement_epoch_offset(
                t_rcvr_meas,
                clock_offset,
                nav_epochs_sorted,
                nav_t_rcvr_sorted,
                reset_t_internal,
            )
            t_rcvr_nav = t_rcvr_meas - meas_offset

            # Interpolate clk_bias at the corresponding nav epoch receiver time
            clk_bias = interpolate_clk_bias(t_rcvr_nav, nav_epochs_sorted, reset_t_internal)

            # Convert PPP's clock offset from the measurement time label to the nav epoch time.
            clock_offset_corrected = clock_offset - meas_offset

            # Timing error estimate (excluding quantization)
            # Use the same sign convention as the .clk clock offset:
            #   positive means the receiver's estimated GPS time is ahead of true time.
            error = clock_offset_corrected - clk_bias

            # Format output using the CLK line timestamp directly
            t_read = format_rfc3339(week, tow)
            on_result(error, t_read)

        except ValueError as e:
            print(f"Warning: Skipping epoch: {e}", file=sys.stderr)
            continue


def main(argv: list[str]) -> None:
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="Compute receiver GPS time-solution error from UBX and PPP clock data."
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
    parser.add_argument(
        "--sign", choices=["clock", "pps"],
        help="Sign convention: 'clock' for receiver clock error (matches .clk file), "
             "'pps' for PPS edge timing (sign-flipped compared to .clk file). "
             "Default: 'clock' for text, 'pps' for JSON."
    )
    parser.add_argument(
        "--stats", action="store_true",
        help="Print statistics summary to stderr after processing"
    )

    args = parser.parse_args(argv)

    # Determine sign convention: default to 'clock' for text, 'pps' for JSON
    if args.sign is None:
        sign_convention = "pps" if args.jsonl else "clock"
    else:
        sign_convention = args.sign

    def make_sign_flipper(
        handler: Callable[[float, str], None],
    ) -> Callable[[float, str], None]:
        """Create a handler that flips the sign before passing to the next handler."""
        def flipped_handler(error: float, timestamp: str) -> None:
            handler(-error, timestamp)
        return flipped_handler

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

    output_fn: Callable[[float, str], None] = write_json_line if args.jsonl else write_text_line

    # Apply sign flip if using PPS convention
    if sign_convention == "pps":
        output_fn = make_sign_flipper(output_fn)

    # Create stats collector if --stats is enabled
    stats_collector = StatsCollector() if args.stats else None

    # Compose handlers: output + stats collection (if enabled)
    if stats_collector:
        output_fn = compose_handlers(output_fn, stats_collector.collect)

    with open(args.ubx_file, "rb") as ubx_f:
        with open(args.clk_file) as clk_f:
            run(ubx_f, clk_f, output_fn)

    # Print statistics if enabled
    if stats_collector:
        try:
            stats = stats_collector.compute_stats()
            print(stats.format_output(), file=sys.stderr)
        except ValueError as e:
            print(f"Warning: Could not compute statistics: {e}", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1:])
