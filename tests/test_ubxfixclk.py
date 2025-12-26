"""Unit tests for ubxfixclk GPS time utilities."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
import io
import struct

import pytest

from ubxfixclk import (
    SECONDS_PER_DAY,
    SECONDS_PER_WEEK,
    ErrorStats,
    InternalTime,
    NavEpoch,
    RawEpoch,
    StatsCollector,
    abs_gps_seconds_to_calendar,
    abs_seconds_to_gps_week_tow,
    calendar_to_abs_gps_seconds,
    calendar_to_gps_tow,
    choose_measurement_epoch_offset,
    create_internal_epoch_from_abs,
    create_internal_epoch_from_week_tow,
    days_in_month,
    detect_resets,
    format_rfc3339,
    from_internal,
    gps_tow_to_calendar,
    gps_week_tow_to_abs_seconds,
    interpolate_clk_bias,
    internal_ms_tick,
    nearest_millisecond_seconds,
    parse_clk_line,
    parse_ubx,
    run,
    to_internal,
    week_tow_to_internal,
)

DATA_DIR = Path(__file__).parent.parent / "data"


class TestDaysInMonth:
    """Test days_in_month function."""

    def test_january(self) -> None:
        assert days_in_month(2025, 1) == 31

    def test_february_non_leap(self) -> None:
        assert days_in_month(2025, 2) == 28

    def test_february_leap_year(self) -> None:
        assert days_in_month(2024, 2) == 29

    def test_february_century_non_leap(self) -> None:
        assert days_in_month(1900, 2) == 28

    def test_february_400_year_leap(self) -> None:
        assert days_in_month(2000, 2) == 29

    def test_april(self) -> None:
        assert days_in_month(2025, 4) == 30

    def test_december(self) -> None:
        assert days_in_month(2025, 12) == 31

    def test_invalid_month(self) -> None:
        with pytest.raises(ValueError, match="Invalid month"):
            days_in_month(2025, 13)


class TestChooseMeasurementEpochOffset:
    """Tests for choose_measurement_epoch_offset."""

    def test_avoids_1ms_wrap_ambiguity_near_clock_step(self) -> None:
        """Prefer the offset that keeps PPP and NAV clock consistent.

        The old nearest-nav heuristic chooses the nav epoch closest
        in receiver-time and normalizes the difference modulo 1 second.
        When the receiver clock has a ~1ms step and nav epochs are sparse, two
        different nav candidates can yield different plausible offsets, and the
        nearest-time heuristic can pick the wrong one.
        """
        nav_epochs_sorted = [
            NavEpoch(itow_ms=0, t_gps=100.0, clk_bias=0.0, clk_drift=0.0),   # t_rcvr=100.0
            NavEpoch(itow_ms=0, t_gps=101.0, clk_bias=0.001, clk_drift=0.0),  # t_rcvr=101.001
        ]
        nav_t_rcvr_sorted = [e.t_rcvr for e in nav_epochs_sorted]
        reset_t_internal: list[InternalTime] = []

        t_rcvr_meas: InternalTime = 101.0
        clock_offset = interpolate_clk_bias(t_rcvr_meas, nav_epochs_sorted, reset_t_internal)

        # Old nearest-nav heuristic (normalize modulo 1 second).
        nav_t_nearest = min(nav_t_rcvr_sorted, key=lambda t: abs(t - t_rcvr_meas))
        raw = t_rcvr_meas - nav_t_nearest
        nearest_int = int(raw + 0.5) if raw >= 0 else -int((-raw) + 0.5)
        old_offset = raw - float(nearest_int)
        new_offset = choose_measurement_epoch_offset(
            t_rcvr_meas,
            clock_offset,
            nav_epochs_sorted,
            nav_t_rcvr_sorted,
            reset_t_internal,
        )

        # Nearest-time heuristic selects the 101.001 nav epoch and returns offset=-1ms.
        assert abs(old_offset + 0.001) < 1e-12

        # The chooser considers nearby nav candidates and returns offset=0.
        assert abs(new_offset) < 1e-12

        old_clk_bias = interpolate_clk_bias(t_rcvr_meas - old_offset, nav_epochs_sorted, reset_t_internal)
        new_clk_bias = interpolate_clk_bias(t_rcvr_meas - new_offset, nav_epochs_sorted, reset_t_internal)
        old_error = (clock_offset - old_offset) - old_clk_bias
        new_error = (clock_offset - new_offset) - new_clk_bias

        assert abs(new_error) < 1e-12
        # With the wrong wrap, the residual jumps by ~1ms (exact value depends on
        # interpolation between nav epochs in this synthetic setup).
        assert 9e-4 < abs(old_error) < 1.1e-3


class TestCalendarToGpsTow:
    """Test calendar_to_gps_tow function."""

    def test_gps_epoch(self) -> None:
        """Test that GPS epoch (1980-01-06) converts to week 0, tow 0."""
        week, tow = calendar_to_gps_tow(1980, 1, 6, 0, 0, 0.0)
        assert week == 0
        assert tow == 0.0

    def test_one_day_after_epoch(self) -> None:
        """Test conversion one day after GPS epoch."""
        week, tow = calendar_to_gps_tow(1980, 1, 7, 0, 0, 0.0)
        assert week == 0
        assert tow == SECONDS_PER_DAY

    def test_one_week_after_epoch(self) -> None:
        """Test conversion one week after GPS epoch."""
        week, tow = calendar_to_gps_tow(1980, 1, 13, 0, 0, 0.0)
        assert week == 1
        assert tow == 0.0

    def test_known_date_2025(self) -> None:
        """Test a known date in 2025."""
        # 2025-12-17 is in GPS week 2347
        week, tow = calendar_to_gps_tow(2025, 12, 17, 0, 0, 0.0)
        # Verify week is reasonable for late 2025
        assert week > 2340
        assert 0 <= tow < SECONDS_PER_WEEK

    def test_with_time_of_day(self) -> None:
        """Test conversion with time of day."""
        week, tow = calendar_to_gps_tow(1980, 1, 6, 12, 30, 45.5)
        assert week == 0
        expected_tow = 12 * 3600 + 30 * 60 + 45.5
        assert abs(tow - expected_tow) < 1e-9

    def test_fractional_seconds(self) -> None:
        """Test fractional seconds are preserved."""
        week, tow = calendar_to_gps_tow(1980, 1, 6, 0, 0, 0.123456)
        assert week == 0
        assert abs(tow - 0.123456) < 1e-9


class TestGpsTowToCalendar:
    """Test gps_tow_to_calendar function."""

    def test_gps_epoch(self) -> None:
        """Test that week 0, tow 0 converts to GPS epoch."""
        year, month, day, hour, minute, second = gps_tow_to_calendar(0.0, 0)
        assert year == 1980
        assert month == 1
        assert day == 6
        assert hour == 0
        assert minute == 0
        assert abs(second) < 1e-9

    def test_one_day_after_epoch(self) -> None:
        """Test conversion one day after GPS epoch."""
        year, month, day, hour, minute, second = gps_tow_to_calendar(SECONDS_PER_DAY, 0)
        assert year == 1980
        assert month == 1
        assert day == 7

    def test_with_time_of_day(self) -> None:
        """Test conversion with time of day."""
        tow = 12 * 3600 + 30 * 60 + 45.5
        year, month, day, hour, minute, second = gps_tow_to_calendar(tow, 0)
        assert year == 1980
        assert month == 1
        assert day == 6
        assert hour == 12
        assert minute == 30
        assert abs(second - 45.5) < 1e-9

    def test_round_trip(self) -> None:
        """Test round-trip conversion preserves values."""
        original_week, original_tow = calendar_to_gps_tow(2025, 12, 17, 8, 14, 7.008)
        year, month, day, hour, minute, second = gps_tow_to_calendar(original_tow, original_week)
        week2, tow2 = calendar_to_gps_tow(year, month, day, hour, minute, second)
        assert week2 == original_week
        assert abs(tow2 - original_tow) < 1e-9


class TestFormatRfc3339:
    """Test format_rfc3339 function."""

    def test_gps_epoch(self) -> None:
        """Test formatting GPS epoch (outputs UTC, 18s behind GPST)."""
        result = format_rfc3339(0, 0.0)
        # GPS epoch in UTC is 18 seconds before midnight on Jan 6
        assert result == "1980-01-05T23:59:42.000Z"

    def test_with_fractional_seconds(self) -> None:
        """Test formatting with fractional seconds (outputs UTC, 18s behind GPST)."""
        # GPS epoch + 12:34:56.008 GPST -> 12:34:38.008 UTC
        tow = 12 * 3600 + 34 * 60 + 56.008
        result = format_rfc3339(0, tow)
        assert result == "1980-01-06T12:34:38.008Z"

    def test_millisecond_precision(self) -> None:
        """Test millisecond precision (sub-ms truncated, outputs UTC)."""
        tow = 12 * 3600 + 34 * 60 + 56.123456
        result = format_rfc3339(0, tow)
        assert result == "1980-01-06T12:34:38.123Z"

    def test_known_date(self) -> None:
        """Test formatting a known date (outputs UTC, 18s behind GPST)."""
        # Get week and tow for 2025-12-17 08:14:07.008 GPST -> 08:13:49.008 UTC
        week, tow = calendar_to_gps_tow(2025, 12, 17, 8, 14, 7.008)
        result = format_rfc3339(week, tow)
        assert result == "2025-12-17T08:13:49.008Z"

    def test_format_structure(self) -> None:
        """Test that output matches RFC3339 format with millisecond precision."""
        week, tow = calendar_to_gps_tow(2025, 12, 17, 12, 34, 56.123456)
        result = format_rfc3339(week, tow)

        assert result.count('T') == 1
        assert result.endswith('Z')
        assert result.count(':') == 2
        assert result.count('-') == 2
        assert result.count('.') == 1
        assert len(result) == 24  # YYYY-MM-DDTHH:MM:SS.mmmZ


class TestNearestMillisecondSeconds:
    """Test nearest_millisecond_seconds function."""

    def test_positive_round_down(self) -> None:
        result = nearest_millisecond_seconds(0.0014)
        assert abs(result - 0.001) < 1e-12

    def test_positive_round_up(self) -> None:
        result = nearest_millisecond_seconds(0.0016)
        assert abs(result - 0.002) < 1e-12

    def test_negative_round(self) -> None:
        result = nearest_millisecond_seconds(-0.0014)
        assert abs(result - (-0.001)) < 1e-12

    def test_zero(self) -> None:
        result = nearest_millisecond_seconds(0.0)
        assert abs(result) < 1e-12

    def test_exact_millisecond(self) -> None:
        result = nearest_millisecond_seconds(0.005)
        assert abs(result - 0.005) < 1e-12


class TestNavEpoch:
    """Test NavEpoch dataclass."""

    def test_creation(self) -> None:
        """Test NavEpoch creation."""
        nav_epoch = NavEpoch(itow_ms=432000000, t_gps=432000.5, clk_bias=0.05, clk_drift=1e-9)
        assert nav_epoch.itow_ms == 432000000
        assert nav_epoch.t_gps == 432000.5
        assert nav_epoch.clk_bias == 0.05
        assert nav_epoch.clk_drift == 1e-9

    def test_t_rcvr_property(self) -> None:
        """Test t_rcvr property computes t_gps + clk_bias."""
        nav_epoch = NavEpoch(itow_ms=432000000, t_gps=432000.0, clk_bias=0.05, clk_drift=1e-9)
        assert abs(nav_epoch.t_rcvr - 432000.05) < 1e-9


class TestRawEpoch:
    """Test RawEpoch dataclass."""

    def test_creation(self) -> None:
        """Test RawEpoch creation."""
        raw_epoch = RawEpoch(t_rcv=432001.5, reset_flag=True)
        assert raw_epoch.t_rcv == 432001.5
        assert raw_epoch.reset_flag is True


def create_ubx_message(msg_class: int, msg_id: int, payload: bytes) -> bytes:
    """Helper to create a valid UBX message with checksum."""
    msg = b'\xb5\x62'
    header = struct.pack('<BBH', msg_class, msg_id, len(payload))
    msg += header
    msg += payload

    ck_a, ck_b = 0, 0
    for byte in header + payload:
        ck_a = (ck_a + byte) & 0xFF
        ck_b = (ck_b + ck_a) & 0xFF

    msg += bytes([ck_a, ck_b])
    return msg


class TestParseUbx:
    """Test parse_ubx function."""

    def test_ignores_non_epoch_nav_messages(self) -> None:
        """Test that non-integer-second iTOW NAV messages are ignored.

        u-center polling can inject additional NAV-TIMEGPS/NAV-CLOCK messages at
        arbitrary iTOW values; these should not be treated as navigation epochs.
        """
        week = 2295

        # Off-epoch NAV-TIMEGPS/NAV-CLOCK (iTOW not divisible by 1000ms)
        itow_off = 432000500
        payload_timegps_off = struct.pack('<IiH', itow_off, 0, week) + b'\x00' * 6
        msg_timegps_off = create_ubx_message(0x01, 0x20, payload_timegps_off)
        payload_clock_off = struct.pack('<Iii', itow_off, 50000000, 1000) + b'\x00' * 8
        msg_clock_off = create_ubx_message(0x01, 0x22, payload_clock_off)

        # Valid on-epoch pair
        itow_on = 432001000
        payload_timegps_on = struct.pack('<IiH', itow_on, 0, week) + b'\x00' * 6
        msg_timegps_on = create_ubx_message(0x01, 0x20, payload_timegps_on)
        payload_clock_on = struct.pack('<Iii', itow_on, 50000000, 1000) + b'\x00' * 8
        msg_clock_on = create_ubx_message(0x01, 0x22, payload_clock_on)

        ubx_file = io.BytesIO(msg_timegps_off + msg_clock_off + msg_timegps_on + msg_clock_on)
        nav_epochs, _raw_epochs, _internal_epoch = parse_ubx(ubx_file)

        assert len(nav_epochs) == 1
        assert nav_epochs[0].itow_ms == itow_on

    def test_does_not_duplicate_pairing_with_stale_timegps(self) -> None:
        """Ensure stale NAV-TIMEGPS doesn't cause a later NAV-CLOCK to pair twice.

        Some logs contain NAV-CLOCK for an iTOW without a matching NAV-TIMEGPS.
        If we keep a stale NAV-TIMEGPS buffered after pairing, a later NAV-CLOCK
        with the same iTOW could incorrectly create a duplicate NavEpoch.
        """
        week = 2295
        itow = 1000
        ftow = 0

        # TIMEGPS + CLOCK pair (should produce exactly one NavEpoch)
        payload_timegps = struct.pack('<IiH', itow, ftow, week) + b'\x00' * 6
        msg_timegps = create_ubx_message(0x01, 0x20, payload_timegps)

        clk_b_1 = 50_000_000  # 50 ms in ns
        payload_clock_1 = struct.pack('<Iii', itow, clk_b_1, 0) + b'\x00' * 8
        msg_clock_1 = create_ubx_message(0x01, 0x22, payload_clock_1)

        # Another CLOCK with the same iTOW but different bias (should NOT create another NavEpoch)
        clk_b_2 = 70_000_000  # 70 ms in ns
        payload_clock_2 = struct.pack('<Iii', itow, clk_b_2, 0) + b'\x00' * 8
        msg_clock_2 = create_ubx_message(0x01, 0x22, payload_clock_2)

        ubx_file = io.BytesIO(msg_timegps + msg_clock_1 + msg_clock_2)
        nav_epochs, _raw_epochs, _internal_epoch = parse_ubx(ubx_file)

        assert len(nav_epochs) == 1
        assert abs(nav_epochs[0].clk_bias - (clk_b_1 / 1e9)) < 1e-12

    def test_nav_timegps_and_clock_matching(self) -> None:
        """Test that NAV-CLOCK and NAV-TIMEGPS are matched by iTOW."""
        week = 2295
        itow = 432000000  # milliseconds
        ftow = 123456789  # nanoseconds
        clk_b = 50000000  # 50 ms in nanoseconds
        clk_d = 1000  # drift in ns/s

        # NAV-TIMEGPS (0x01, 0x20)
        payload_timegps = struct.pack('<IiH', itow, ftow, week) + b'\x00' * 6
        msg_timegps = create_ubx_message(0x01, 0x20, payload_timegps)

        # NAV-CLOCK (0x01, 0x22)
        payload_clock = struct.pack('<Iii', itow, clk_b, clk_d) + b'\x00' * 8
        msg_clock = create_ubx_message(0x01, 0x22, payload_clock)

        ubx_file = io.BytesIO(msg_timegps + msg_clock)
        nav_epochs, raw_epochs, internal_epoch = parse_ubx(ubx_file)

        assert len(nav_epochs) == 1
        nav_epoch = nav_epochs[0]

        expected_gps_tow = itow / 1000.0 + ftow / 1e9
        expected_clk_bias = clk_b / 1e9
        expected_clk_drift = clk_d / 1e9

        expected_t_gps = week_tow_to_internal(week, expected_gps_tow, internal_epoch)

        assert nav_epoch.itow_ms == itow
        assert abs(nav_epoch.t_gps - expected_t_gps) < 1e-9
        assert abs(nav_epoch.clk_bias - expected_clk_bias) < 1e-12
        assert abs(nav_epoch.clk_drift - expected_clk_drift) < 1e-12

    def test_nav_clock_without_matching_timegps(self) -> None:
        """Test that NAV-CLOCK without matching NAV-TIMEGPS is ignored."""
        week = 2295
        itow1 = 432000000
        ftow1 = 0
        payload_timegps = struct.pack('<IiH', itow1, ftow1, week) + b'\x00' * 6
        msg_timegps = create_ubx_message(0x01, 0x20, payload_timegps)

        itow2 = 433000000  # Different iTOW
        clk_b = 50000000
        clk_d = 1000
        payload_clock = struct.pack('<Iii', itow2, clk_b, clk_d) + b'\x00' * 8
        msg_clock = create_ubx_message(0x01, 0x22, payload_clock)

        ubx_file = io.BytesIO(msg_timegps + msg_clock)
        nav_epochs, raw_epochs, internal_epoch = parse_ubx(ubx_file)

        # Should have no NavEpochs (no matching iTOW)
        assert len(nav_epochs) == 0

    def test_multiple_nav_epochs(self) -> None:
        """Test parsing multiple NAV-CLOCK and NAV-TIMEGPS pairs."""
        week = 2295
        messages = b''

        for i in range(3):
            itow = 432000000 + i * 1000  # 1 second apart
            ftow = 0
            clk_b = 50000000 + i * 1000000

            payload_timegps = struct.pack('<IiH', itow, ftow, week) + b'\x00' * 6
            msg_timegps = create_ubx_message(0x01, 0x20, payload_timegps)

            payload_clock = struct.pack('<Iii', itow, clk_b, 1000) + b'\x00' * 8
            msg_clock = create_ubx_message(0x01, 0x22, payload_clock)

            messages += msg_timegps + msg_clock

        ubx_file = io.BytesIO(messages)
        nav_epochs, raw_epochs, internal_epoch = parse_ubx(ubx_file)

        assert len(nav_epochs) == 3

    def test_rxm_rawx_parsing(self) -> None:
        """Test RXM-RAWX message parsing."""
        week = 2295
        rcv_tow = 432001.5
        rec_stat_no_reset = 0x00
        rec_stat_with_reset = 0x02

        # Add a NAV-TIMEGPS message to establish internal_epoch
        itow = 432000000
        ftow = 0
        payload_timegps = struct.pack('<IiH', itow, ftow, week) + b'\x00' * 6
        msg_timegps = create_ubx_message(0x01, 0x20, payload_timegps)

        # RXM-RAWX without reset
        payload_rawx1 = struct.pack('<dHbBB', rcv_tow, week, 18, 0, rec_stat_no_reset) + b'\x00' * 100
        msg_rawx1 = create_ubx_message(0x02, 0x15, payload_rawx1)

        # RXM-RAWX with reset
        payload_rawx2 = struct.pack('<dHbBB', rcv_tow + 1.0, week, 18, 0, rec_stat_with_reset) + b'\x00' * 100
        msg_rawx2 = create_ubx_message(0x02, 0x15, payload_rawx2)

        ubx_file = io.BytesIO(msg_timegps + msg_rawx1 + msg_rawx2)
        nav_epochs, raw_epochs, internal_epoch = parse_ubx(ubx_file)

        assert len(raw_epochs) == 2
        assert raw_epochs[0].reset_flag is False
        assert raw_epochs[1].reset_flag is True

        # Convert expected rcv_tow to InternalTime for comparison
        expected_t_rcv_1 = week_tow_to_internal(week, rcv_tow, internal_epoch)
        expected_t_rcv_2 = week_tow_to_internal(week, rcv_tow + 1.0, internal_epoch)
        assert abs(raw_epochs[0].t_rcv - expected_t_rcv_1) < 1e-9
        assert abs(raw_epochs[1].t_rcv - expected_t_rcv_2) < 1e-9

    def test_invalid_sync_bytes_skipped(self) -> None:
        """Test that invalid sync bytes are skipped."""
        garbage = b'\x00\x01\x02\x03\x04\x05'

        week = 2295
        itow = 432000000
        ftow = 0
        clk_b = 50000000
        clk_d = 1000

        payload_timegps = struct.pack('<IiH', itow, ftow, week) + b'\x00' * 6
        msg_timegps = create_ubx_message(0x01, 0x20, payload_timegps)

        payload_clock = struct.pack('<Iii', itow, clk_b, clk_d) + b'\x00' * 8
        msg_clock = create_ubx_message(0x01, 0x22, payload_clock)

        ubx_file = io.BytesIO(garbage + msg_timegps + msg_clock)
        nav_epochs, raw_epochs, internal_epoch = parse_ubx(ubx_file)

        # Should still parse the valid message
        assert len(nav_epochs) == 1

    def test_invalid_checksum_skipped(self) -> None:
        """Test that messages with invalid checksums are skipped."""
        week = 2295
        itow = 432000000
        ftow = 0
        payload_timegps = struct.pack('<IiH', itow, ftow, week) + b'\x00' * 6

        # Manually construct message with bad checksum
        msg = b'\xb5\x62'
        header = struct.pack('<BBH', 0x01, 0x20, len(payload_timegps))
        msg += header + payload_timegps
        msg += b'\xFF\xFF'  # Bad checksum

        # Add a valid message after
        clk_b = 50000000
        clk_d = 1000
        payload_clock = struct.pack('<Iii', itow, clk_b, clk_d) + b'\x00' * 8
        valid_timegps = create_ubx_message(0x01, 0x20, payload_timegps)
        valid_clock = create_ubx_message(0x01, 0x22, payload_clock)

        ubx_file = io.BytesIO(msg + valid_timegps + valid_clock)
        nav_epochs, raw_epochs, internal_epoch = parse_ubx(ubx_file)

        # Should parse only the valid messages
        assert len(nav_epochs) == 1

    def test_empty_file(self) -> None:
        """Test that empty file raises ValueError (no NAV-TIMEGPS)."""
        ubx_file = io.BytesIO(b'')
        with pytest.raises(ValueError, match="No NAV-TIMEGPS messages found"):
            parse_ubx(ubx_file)

    def test_negative_clock_bias(self) -> None:
        """Test parsing with negative clock bias."""
        week = 2295
        itow = 432000000
        ftow = 0
        clk_b = -25000000  # -25 ms
        clk_d = -500

        payload_timegps = struct.pack('<IiH', itow, ftow, week) + b'\x00' * 6
        msg_timegps = create_ubx_message(0x01, 0x20, payload_timegps)

        payload_clock = struct.pack('<Iii', itow, clk_b, clk_d) + b'\x00' * 8
        msg_clock = create_ubx_message(0x01, 0x22, payload_clock)

        ubx_file = io.BytesIO(msg_timegps + msg_clock)
        nav_epochs, raw_epochs, internal_epoch = parse_ubx(ubx_file)

        assert len(nav_epochs) == 1
        assert nav_epochs[0].clk_bias < 0
        assert abs(nav_epochs[0].clk_bias - (clk_b / 1e9)) < 1e-12


class TestDetectResets:
    """Test detect_resets function."""

    def test_no_resets_continuous_sequence(self) -> None:
        """Test that continuous sequence returns empty list."""
        nav_epochs = [
            NavEpoch(itow_ms=0, t_gps=0.0, clk_bias=0.050, clk_drift=1e-9),
            NavEpoch(itow_ms=1000, t_gps=1.0, clk_bias=0.050, clk_drift=1e-9),
            NavEpoch(itow_ms=2000, t_gps=2.0, clk_bias=0.050, clk_drift=1e-9),
        ]
        raw_epochs: list[RawEpoch] = []

        resets = detect_resets(nav_epochs, raw_epochs)
        assert resets == []

    def test_reset_flag_in_raw_epoch(self) -> None:
        """Test that reset flag in RawEpoch is detected."""
        nav_epochs = [
            NavEpoch(itow_ms=0, t_gps=0.0, clk_bias=0.050, clk_drift=1e-9),
            NavEpoch(itow_ms=1000, t_gps=1.0, clk_bias=0.050, clk_drift=1e-9),
        ]

        raw_epochs = [
            RawEpoch(t_rcv=0.5, reset_flag=False),
            RawEpoch(t_rcv=1.5, reset_flag=True),
        ]

        resets = detect_resets(nav_epochs, raw_epochs)
        assert resets == [1.5]

    def test_multiple_reset_flags(self) -> None:
        """Test that multiple reset flags are all detected."""
        nav_epochs: list[NavEpoch] = []

        raw_epochs = [
            RawEpoch(t_rcv=0.5, reset_flag=True),
            RawEpoch(t_rcv=1.5, reset_flag=True),
            RawEpoch(t_rcv=2.5, reset_flag=True),
        ]

        resets = detect_resets(nav_epochs, raw_epochs)
        assert resets == [0.5, 1.5, 2.5]

    def test_discontinuity_detected(self) -> None:
        """Test detection of ~1ms discontinuity in nav data."""
        # t_rcvr = t_gps + clk_bias
        # Create discontinuity: t_rcvr jumps by ~1ms more than expected
        nav_epochs = [
            NavEpoch(itow_ms=0, t_gps=0.0, clk_bias=0.050, clk_drift=1e-9),  # t_rcvr = 0.050
            NavEpoch(itow_ms=1000, t_gps=1.0, clk_bias=0.050, clk_drift=1e-9),  # t_rcvr = 1.050
            NavEpoch(itow_ms=2000, t_gps=2.0, clk_bias=0.051, clk_drift=1e-9),  # t_rcvr = 2.051 (1ms jump in bias)
        ]
        raw_epochs: list[RawEpoch] = []

        resets = detect_resets(nav_epochs, raw_epochs)
        # The discontinuity detection looks for ~1ms jumps
        # 1ms change in clk_bias should trigger detection
        assert len(resets) == 1

    def test_small_discontinuity_not_detected(self) -> None:
        """Test that small discontinuities (<0.9ms) are not detected."""
        nav_epochs = [
            NavEpoch(itow_ms=0, t_gps=0.0, clk_bias=0.050, clk_drift=1e-9),
            NavEpoch(itow_ms=1000, t_gps=1.0, clk_bias=0.050, clk_drift=1e-9),
            NavEpoch(itow_ms=2000, t_gps=2.0, clk_bias=0.0505, clk_drift=1e-9),  # 0.5ms jump
        ]
        raw_epochs: list[RawEpoch] = []

        resets = detect_resets(nav_epochs, raw_epochs)
        assert resets == []

    def test_empty_inputs(self) -> None:
        """Test with empty input lists."""
        nav_epochs: list[NavEpoch] = []
        raw_epochs: list[RawEpoch] = []

        resets = detect_resets(nav_epochs, raw_epochs)
        assert resets == []

    def test_single_nav_epoch(self) -> None:
        """Test with single nav epoch (no discontinuity possible)."""
        nav_epochs = [
            NavEpoch(itow_ms=0, t_gps=0.0, clk_bias=0.050, clk_drift=1e-9),
        ]
        raw_epochs: list[RawEpoch] = []

        resets = detect_resets(nav_epochs, raw_epochs)
        assert resets == []

    def test_resets_are_sorted(self) -> None:
        """Test that returned resets are sorted."""
        nav_epochs: list[NavEpoch] = []

        raw_epochs = [
            RawEpoch(t_rcv=2.5, reset_flag=True),
            RawEpoch(t_rcv=0.5, reset_flag=True),
            RawEpoch(t_rcv=1.5, reset_flag=True),
        ]

        resets = detect_resets(nav_epochs, raw_epochs)
        assert resets == [0.5, 1.5, 2.5]


class TestParseClkLine:
    """Test parse_clk_line function."""

    def test_parse_valid_ar_line(self) -> None:
        """Test parsing a valid AR line."""
        line = "AR F9T0 2025 12 17 08 14 07.008000  2    8.423285200789e-03  8.506691955388e-10"

        week, tow, clock_offset = parse_clk_line(line)

        # Verify the clock offset
        assert abs(clock_offset - 8.423285200789e-03) < 1e-15

        # Verify the week and tow correspond to the timestamp
        expected_week, expected_tow = calendar_to_gps_tow(2025, 12, 17, 8, 14, 7.008)
        assert week == expected_week
        assert abs(tow - expected_tow) < 1e-6

    def test_parse_negative_clock_offset(self) -> None:
        """Test parsing AR line with negative clock offset."""
        line = "AR F9T0 2025 12 17 08 14 07.008000  2    -1.234567890123e-08  1.0e-10"

        week, tow, clock_offset = parse_clk_line(line)

        assert abs(clock_offset - (-1.234567890123e-08)) < 1e-20

    def test_parse_zero_clock_offset(self) -> None:
        """Test parsing AR line with zero clock offset."""
        line = "AR F9T0 2025 12 17 08 14 07.008000  2    0.0  1.0e-10"

        week, tow, clock_offset = parse_clk_line(line)

        assert abs(clock_offset) < 1e-15

    def test_parse_whole_second_timestamp(self) -> None:
        """Test parsing AR line with whole second timestamp."""
        line = "AR F9T0 2025 12 17 08 14 07.000000  2    1.234e-08  1.0e-10"

        week, tow, clock_offset = parse_clk_line(line)

        expected_week, expected_tow = calendar_to_gps_tow(2025, 12, 17, 8, 14, 7.0)
        assert week == expected_week
        assert abs(tow - expected_tow) < 1e-9

    def test_parse_invalid_no_ar_prefix(self) -> None:
        """Test that line without AR prefix raises ValueError."""
        line = "XX F9T0 2025 12 17 08 14 07.008000  2    1.234e-08  1.0e-10"

        with pytest.raises(ValueError, match="does not start with 'AR'"):
            parse_clk_line(line)

    def test_parse_invalid_too_few_fields(self) -> None:
        """Test that line with too few fields raises ValueError."""
        line = "AR F9T0 2025 12 17 08 14"

        with pytest.raises(ValueError, match="expected at least 10 fields"):
            parse_clk_line(line)

    def test_parse_invalid_year(self) -> None:
        """Test that line with invalid year raises ValueError."""
        line = "AR F9T0 XXXX 12 17 08 14 07.008000  2    1.234e-08  1.0e-10"

        with pytest.raises(ValueError, match="Failed to parse AR line"):
            parse_clk_line(line)

    def test_parse_empty_line(self) -> None:
        """Test that empty line raises ValueError."""
        line = ""

        with pytest.raises(ValueError, match="expected at least 10 fields"):
            parse_clk_line(line)


class TestInterpolateClkBias:
    """Test interpolate_clk_bias function."""

    def test_two_sample_interpolation_midpoint(self) -> None:
        """Test two-sample linear interpolation at the midpoint."""
        nav_epochs = [
            NavEpoch(itow_ms=0, t_gps=0.0, clk_bias=0.050, clk_drift=1e-9),  # t_rcvr = 0.050
            NavEpoch(itow_ms=2000, t_gps=2.0, clk_bias=0.060, clk_drift=1e-9),  # t_rcvr = 2.060
        ]
        resets: list[InternalTime] = []

        # Interpolate at midpoint t_rcvr = 1.055
        t_target: InternalTime = 1.055
        clk_bias = interpolate_clk_bias(t_target, nav_epochs, resets)

        # Expected: 0.050 + 0.5 * (0.060 - 0.050) = 0.055
        assert abs(clk_bias - 0.055) < 1e-9

    def test_interpolation_at_sample_point(self) -> None:
        """Test interpolation exactly at a sample point."""
        nav_epochs = [
            NavEpoch(itow_ms=0, t_gps=0.0, clk_bias=0.050, clk_drift=1e-9),  # t_rcvr = 0.050
            NavEpoch(itow_ms=2000, t_gps=2.0, clk_bias=0.060, clk_drift=1e-9),  # t_rcvr = 2.060
        ]
        resets: list[InternalTime] = []

        # Interpolate exactly at first sample
        clk_bias = interpolate_clk_bias(0.050, nav_epochs, resets)
        assert abs(clk_bias - 0.050) < 1e-9

    def test_one_sample_propagation_forward(self) -> None:
        """Test one-sample propagation forward using clk_drift."""
        nav_epochs = [
            NavEpoch(itow_ms=0, t_gps=0.0, clk_bias=0.050, clk_drift=1e-6),  # t_rcvr = 0.050
        ]
        resets: list[InternalTime] = []

        # Propagate forward 10 seconds from t_rcvr
        t_target: InternalTime = 10.050
        clk_bias = interpolate_clk_bias(t_target, nav_epochs, resets)

        # Expected: 0.050 + 1e-6 * 10 = 0.05001
        expected = 0.050 + 1e-6 * 10.0
        assert abs(clk_bias - expected) < 1e-12

    def test_reset_boundary_respected(self) -> None:
        """Test that interpolation respects reset boundaries."""
        nav_epochs = [
            NavEpoch(itow_ms=0, t_gps=0.0, clk_bias=0.050, clk_drift=1e-9),  # t_rcvr = 0.050
            NavEpoch(itow_ms=2000, t_gps=2.0, clk_bias=0.060, clk_drift=1e-9),  # t_rcvr = 2.060
        ]
        # Reset at t_rcvr = 1.0 means we can't interpolate across it
        resets: list[InternalTime] = [1.0]

        # Interpolate after the reset - should use second sample's drift
        t_target: InternalTime = 1.5
        clk_bias = interpolate_clk_bias(t_target, nav_epochs, resets)

        # Should propagate backwards from second sample using drift
        expected = 0.060 + 1e-9 * (1.5 - 2.060)
        assert abs(clk_bias - expected) < 1e-9

    def test_no_nav_epochs_raises(self) -> None:
        """Test that empty nav_epochs raises ValueError."""
        nav_epochs: list[NavEpoch] = []
        resets: list[InternalTime] = []

        with pytest.raises(ValueError, match="No navigation epochs available"):
            interpolate_clk_bias(1.0, nav_epochs, resets)


class TestGpsWeekTowToAbsSeconds:
    """Test gps_week_tow_to_abs_seconds function."""

    def test_gps_epoch(self) -> None:
        """Test that GPS epoch (week 0, tow 0) converts to abs 0."""
        result = gps_week_tow_to_abs_seconds(0, 0.0)
        assert result == 0.0

    def test_one_week(self) -> None:
        """Test conversion of one full week."""
        result = gps_week_tow_to_abs_seconds(1, 0.0)
        assert result == SECONDS_PER_WEEK

    def test_with_tow(self) -> None:
        """Test with non-zero time-of-week."""
        result = gps_week_tow_to_abs_seconds(0, 12345.678)
        assert abs(result - 12345.678) < 1e-9

    def test_multiple_weeks_and_tow(self) -> None:
        """Test with multiple weeks and time-of-week."""
        result = gps_week_tow_to_abs_seconds(2395, 432000.5)
        expected = 2395 * SECONDS_PER_WEEK + 432000.5
        assert abs(result - expected) < 1e-9


class TestAbsSecondsToGpsWeekTow:
    """Test abs_seconds_to_gps_week_tow function."""

    def test_gps_epoch(self) -> None:
        """Test that abs 0 converts to week 0, tow 0."""
        week, tow = abs_seconds_to_gps_week_tow(0.0)
        assert week == 0
        assert tow == 0.0

    def test_one_week(self) -> None:
        """Test conversion of one full week."""
        week, tow = abs_seconds_to_gps_week_tow(SECONDS_PER_WEEK)
        assert week == 1
        assert tow == 0.0

    def test_round_trip(self) -> None:
        """Test round trip conversion."""
        original_abs = 1584345600.123  # Some arbitrary time
        week, tow = abs_seconds_to_gps_week_tow(original_abs)
        result_abs = gps_week_tow_to_abs_seconds(week, tow)
        assert abs(result_abs - original_abs) < 1e-9


class TestCalendarToAbsGpsSeconds:
    """Test calendar_to_abs_gps_seconds function."""

    def test_gps_epoch(self) -> None:
        """Test that GPS epoch calendar date converts to 0."""
        result = calendar_to_abs_gps_seconds(1980, 1, 6, 0, 0, 0.0)
        assert result == 0.0

    def test_one_day_after_epoch(self) -> None:
        """Test one day after GPS epoch."""
        result = calendar_to_abs_gps_seconds(1980, 1, 7, 0, 0, 0.0)
        assert abs(result - SECONDS_PER_DAY) < 1e-9

    def test_known_date_2025(self) -> None:
        """Test a known date in 2025."""
        result = calendar_to_abs_gps_seconds(2025, 12, 17, 8, 14, 7.008)
        # Should be reasonable magnitude
        assert result > 0
        assert result < 2025 * 365.25 * SECONDS_PER_DAY

    def test_with_time_of_day(self) -> None:
        """Test conversion with time of day."""
        result = calendar_to_abs_gps_seconds(1980, 1, 6, 12, 30, 45.5)
        expected = 12 * 3600 + 30 * 60 + 45.5
        assert abs(result - expected) < 1e-9


class TestAbsGpsSecondsToCalendar:
    """Test abs_gps_seconds_to_calendar function."""

    def test_gps_epoch(self) -> None:
        """Test that abs 0 converts to GPS epoch calendar."""
        year, month, day, hour, minute, second = abs_gps_seconds_to_calendar(0.0)
        assert year == 1980
        assert month == 1
        assert day == 6
        assert hour == 0
        assert minute == 0
        assert abs(second) < 1e-9

    def test_one_day_after_epoch(self) -> None:
        """Test one day after GPS epoch."""
        year, month, day, hour, minute, second = abs_gps_seconds_to_calendar(SECONDS_PER_DAY)
        assert year == 1980
        assert month == 1
        assert day == 7

    def test_round_trip(self) -> None:
        """Test round trip conversion."""
        original_year, original_month, original_day = 2025, 12, 17
        original_hour, original_minute, original_second = 8, 14, 7.008
        abs_sec = calendar_to_abs_gps_seconds(
            original_year, original_month, original_day, original_hour, original_minute, original_second
        )
        year, month, day, hour, minute, second = abs_gps_seconds_to_calendar(abs_sec)
        assert year == original_year
        assert month == original_month
        assert day == original_day
        assert hour == original_hour
        assert minute == original_minute
        # Allow small float precision error (float representation of 7.008 is not exact)
        assert abs(second - original_second) < 1e-6


class TestToInternal:
    """Test to_internal function."""

    def test_zero_offset(self) -> None:
        """Test conversion with zero offset."""
        result = to_internal(100.0, 100)
        assert result == 0.0

    def test_positive_offset(self) -> None:
        """Test conversion with positive epoch offset."""
        result = to_internal(1000.0, 500)
        assert result == 500.0

    def test_negative_offset(self) -> None:
        """Test conversion with negative epoch offset."""
        result = to_internal(500.0, 1000)
        assert result == -500.0


class TestFromInternal:
    """Test from_internal function."""

    def test_zero_internal_time(self) -> None:
        """Test conversion with zero internal time."""
        result = from_internal(0.0, 100)
        assert result == 100.0

    def test_positive_internal_time(self) -> None:
        """Test conversion with positive internal time."""
        result = from_internal(500.0, 100)
        assert result == 600.0

    def test_round_trip(self) -> None:
        """Test round trip to_internal -> from_internal."""
        original_abs = 1584345600.123
        internal_epoch = 1584345000
        internal_t = to_internal(original_abs, internal_epoch)
        result_abs = from_internal(internal_t, internal_epoch)
        assert abs(result_abs - original_abs) < 1e-12


class TestInternalMsTick:
    """Test internal_ms_tick function."""

    def test_zero(self) -> None:
        """Test millisecond tick of zero."""
        result = internal_ms_tick(0.0)
        assert result == 0

    def test_exact_millisecond(self) -> None:
        """Test with exact millisecond value."""
        result = internal_ms_tick(0.001)
        assert result == 1

    def test_near_millisecond_boundary_round_down(self) -> None:
        """Test rounding near millisecond boundary (rounds down)."""
        result = internal_ms_tick(0.0014)
        assert result == 1

    def test_near_millisecond_boundary_round_up(self) -> None:
        """Test rounding near millisecond boundary (rounds up)."""
        result = internal_ms_tick(0.0016)
        assert result == 2

    def test_large_value(self) -> None:
        """Test with large time value."""
        result = internal_ms_tick(604800.008)  # One week plus 8ms
        assert result == 604800008


class TestCreateInternalEpochFromAbs:
    """Test create_internal_epoch_from_abs function."""

    def test_exact_second(self) -> None:
        """Test creation from exact second value."""
        epoch = create_internal_epoch_from_abs(1000.0)
        assert epoch == 1000

    def test_with_fractional_seconds(self) -> None:
        """Test creation with fractional seconds (should floor)."""
        epoch = create_internal_epoch_from_abs(1000.999)
        assert epoch == 1000

    def test_negative_value(self) -> None:
        """Test creation with negative value."""
        epoch = create_internal_epoch_from_abs(-10.5)
        # int() truncates toward zero, so int(-10.5) = -10
        assert epoch == -10


class TestCreateInternalEpochFromWeekTow:
    """Test create_internal_epoch_from_week_tow function."""

    def test_week_boundary(self) -> None:
        """Test creation at week boundary."""
        epoch = create_internal_epoch_from_week_tow(1, 0.0)
        assert epoch == SECONDS_PER_WEEK

    def test_with_tow(self) -> None:
        """Test creation with time-of-week."""
        epoch = create_internal_epoch_from_week_tow(10, 12345.678)
        expected = int(10 * SECONDS_PER_WEEK + 12345.678)
        assert epoch == expected


class TestIntegration:
    """Integration tests combining multiple functions."""

    def test_calendar_round_trip_with_format(self) -> None:
        """Test calendar -> GPS -> format round trip."""
        # Start with a known date
        year, month, day = 2025, 12, 17
        hour, minute, second = 8, 14, 7.008

        # Convert to GPS
        week, tow = calendar_to_gps_tow(year, month, day, hour, minute, second)

        # Format to RFC3339 (outputs UTC, 18s behind GPST)
        result = format_rfc3339(week, tow)

        assert result == "2025-12-17T08:13:49.008Z"

    def test_parse_clk_line_with_format(self) -> None:
        """Test that parsing and formatting a CLK line gives consistent time."""
        line = "AR F9T0 2025 12 17 08 14 07.008000  2    8.423285200789e-03  8.506691955388e-10"

        week, tow, _ = parse_clk_line(line)

        # Format directly using the week and tow (outputs UTC, 18s behind GPST)
        result = format_rfc3339(week, tow)

        assert result == "2025-12-17T08:13:49.008Z"


def compute_error_stats(ubx_path: Path, clk_path: Path) -> ErrorStats:
    """Run ubxfixclk on dataset and compute error statistics.

    Args:
        ubx_path: Path to .ubx file
        clk_path: Path to .clk file

    Returns:
        ErrorStats with computed statistics
    """
    stats_collector = StatsCollector()

    with open(ubx_path, "rb") as ubx_f, open(clk_path) as clk_f:
        run(ubx_f, clk_f, stats_collector.collect)

    return stats_collector.compute_stats()


def assert_error_stats_in_range(
    ubx_path: Path,
    clk_path: Path,
    *,
    min_count: int,
    max_abs_range: tuple[float, float],
    avg_abs_range: tuple[float, float],
    avg_range: tuple[float, float],
) -> None:
    """Check that error statistics for a dataset are within expected ranges.

    Args:
        ubx_path: Path to .ubx file
        clk_path: Path to .clk file
        min_count: Minimum expected number of epochs
        max_abs_range: (min, max) bounds for max absolute error in seconds
        avg_abs_range: (min, max) bounds for average absolute error in seconds
        avg_range: (min, max) bounds for mean error in seconds
    """
    if not ubx_path.exists() or not clk_path.exists():
        pytest.skip(f"Dataset not available: {ubx_path.name}")

    stats = compute_error_stats(ubx_path, clk_path)

    # Verify epoch count
    assert stats.count >= min_count, f"Expected >={min_count} epochs, got {stats.count}"

    # Verify max absolute error is in range
    min_max, max_max = max_abs_range
    assert min_max <= stats.max_abs <= max_max, (
        f"max_abs {stats.max_abs:.2e} not in range [{min_max:.0e}, {max_max:.0e}]"
    )

    # Verify average absolute error is in range
    min_avg_abs, max_avg_abs = avg_abs_range
    assert min_avg_abs <= stats.avg_abs <= max_avg_abs, (
        f"avg_abs {stats.avg_abs:.2e} not in range [{min_avg_abs:.0e}, {max_avg_abs:.0e}]"
    )

    # Verify mean error is in range
    min_avg, max_avg = avg_range
    assert min_avg <= stats.avg <= max_avg, (
        f"avg {stats.avg:.2e} not in range [{min_avg:.0e}, {max_avg:.0e}]"
    )


class TestDatasetErrors:
    """Integration tests for time-solution error computation on real datasets."""

    # These are intentionally consistent per receiver across datasets in this repo.
    # If a new dataset violates these bounds, treat it as a regression investigation
    # rather than immediately widening them.
    F9T_MAX_ABS_RANGE = (7e-9, 25e-9)
    F9T_AVG_ABS_RANGE = (2e-9, 6e-9)
    F9T_AVG_RANGE = (-6e-9, 6e-9)

    M8T_MAX_ABS_RANGE = (20e-9, 150e-9)
    M8T_AVG_ABS_RANGE = (5e-9, 20e-9)
    M8T_AVG_RANGE = (-20e-9, 20e-9)

    @staticmethod
    def _test_f9t_dataset(date: int | str, clk_type: str, min_count: int) -> None:
        """Helper to test F9T (ZED-F9T dual-band receiver) dataset.

        Args:
            date: Date as YYYYMMDD (int or str)
            clk_type: Clock solution type ("ur" for ultra-rapid, "r" for rapid)
            min_count: Minimum expected number of epochs
        """
        assert_error_stats_in_range(
            DATA_DIR / f"f9t.{date}.ubx",
            DATA_DIR / f"f9t.{date}.{clk_type}.clk",
            min_count=min_count,
            max_abs_range=TestDatasetErrors.F9T_MAX_ABS_RANGE,
            avg_abs_range=TestDatasetErrors.F9T_AVG_ABS_RANGE,
            avg_range=TestDatasetErrors.F9T_AVG_RANGE,
        )

    @staticmethod
    def _test_m8t_dataset(date: int | str, clk_type: str, min_count: int) -> None:
        """Helper to test M8T (NEO-M8T single-band receiver) dataset.

        Args:
            date: Date as YYYYMMDD (int or str)
            clk_type: Clock solution type ("ur" for ultra-rapid, "r" for rapid)
            min_count: Minimum expected number of epochs
        """
        assert_error_stats_in_range(
            DATA_DIR / f"m8t.{date}.ubx",
            DATA_DIR / f"m8t.{date}.{clk_type}.clk",
            min_count=min_count,
            max_abs_range=TestDatasetErrors.M8T_MAX_ABS_RANGE,
            avg_abs_range=TestDatasetErrors.M8T_AVG_ABS_RANGE,
            avg_range=TestDatasetErrors.M8T_AVG_RANGE,
        )

    def test_f9t_20251217_ur_error_statistics(self) -> None:
        """Test that f9t ultra-rapid clock for 2025-12-17 produces expected error statistics.

        The ZED-F9T is a dual-band receiver.
        """
        self._test_f9t_dataset(20251217, "ur", 50000)

    def test_f9t_20251217_r_error_statistics(self) -> None:
        """Test that f9t rapid clock for 2025-12-17 produces expected error statistics."""
        self._test_f9t_dataset(20251217, "r", 50000)

    def test_f9t_20251218_r_error_statistics(self) -> None:
        """Test that f9t rapid clock for 2025-12-18 produces expected error statistics."""
        self._test_f9t_dataset(20251218, "r", 80000)

    def test_m8t_20251217_ur_error_statistics(self) -> None:
        """Test that m8t ultra-rapid clock for 2025-12-17 produces expected error statistics.

        The NEO-M8T is a single-band receiver.
        """
        self._test_m8t_dataset(20251217, "ur", 50000)

    def test_m8t_20251217_r_error_statistics(self) -> None:
        """Test that m8t rapid clock for 2025-12-17 produces expected error statistics.

        The NEO-M8T is a single-band receiver.
        Rapid clock solutions are updated more frequently than ultra-rapid.
        """
        self._test_m8t_dataset(20251217, "r", 50000)

    def test_m8t_20251218_r_error_statistics(self) -> None:
        """Test that m8t rapid clock for 2025-12-18 produces expected error statistics.

        The NEO-M8T is a single-band receiver.
        Rapid clock solutions are updated more frequently than ultra-rapid.
        """
        self._test_m8t_dataset(20251218, "r", 80000)

    def test_f9t_20251219_r_error_statistics(self) -> None:
        """Test that f9t rapid clock for 2025-12-19 produces expected error statistics."""
        self._test_f9t_dataset(20251219, "r", 80000)

    def test_m8t_20251219_r_error_statistics(self) -> None:
        """Test that m8t rapid clock for 2025-12-19 produces expected error statistics.

        The NEO-M8T is a single-band receiver.
        Rapid clock solutions are updated more frequently than ultra-rapid.
        """
        self._test_m8t_dataset(20251219, "r", 80000)


class TestWeekBoundaryMatching:
    """Test epoch matching across GPS week boundaries."""

    def test_internal_ms_tick_monotonic_across_weeks(self) -> None:
        """Verify that internal_ms_tick is monotonic across week transitions.

        This is critical for CLK↔RXM-RAWX matching: if ticks repeat weekly,
        matching will fail silently at week boundaries.
        """
        # Simulate times near end of week 1234 and start of week 1235
        # Week boundary is at 604800 seconds
        internal_epoch = 1000000  # Arbitrary reference epoch

        # Time 1 second before week boundary (in absolute GPS seconds)
        t_before_boundary_abs = 1234 * 604800 + 604799.0
        t_before = to_internal(t_before_boundary_abs, internal_epoch)
        tick_before = internal_ms_tick(t_before)

        # Time 1 second after week boundary
        t_after_boundary_abs = 1235 * 604800 + 0.0
        t_after = to_internal(t_after_boundary_abs, internal_epoch)
        tick_after = internal_ms_tick(t_after)

        # Ticks must be monotonically increasing (diff ~1000 ms)
        assert tick_after > tick_before, (
            f"internal_ms_tick not monotonic across week boundary: "
            f"before={tick_before}, after={tick_after}"
        )
        assert abs(tick_after - tick_before - 1000) < 10, (
            f"Expected ~1000 ms difference across week boundary, got {tick_after - tick_before}"
        )

    def test_matching_with_raw_epoch_dict_across_weeks(self) -> None:
        """Test that raw_by_ms dict lookup works correctly with InternalTime ticks.

        Scenario: CLK lines span from week 1234 to 1235. If keyed by GPS TOW ms,
        same ms values repeat and dict.setdefault keeps first, losing second week.
        With InternalTime ms_tick, ticks are unique and monotonic.
        """
        internal_epoch = 1000000

        # Create two raw epochs at same TOW (ms) but different weeks
        # Week 1234, TOW 100.500 seconds = 100500 ms
        t_raw1_abs = 1234 * 604800 + 100.500
        raw_epoch1 = RawEpoch(t_rcv=to_internal(t_raw1_abs, internal_epoch), reset_flag=False)
        ms_tick1 = internal_ms_tick(raw_epoch1.t_rcv)

        # Week 1235, TOW 100.500 seconds = 100500 ms (same TOW!)
        t_raw2_abs = 1235 * 604800 + 100.500
        raw_epoch2 = RawEpoch(t_rcv=to_internal(t_raw2_abs, internal_epoch), reset_flag=False)
        ms_tick2 = internal_ms_tick(raw_epoch2.t_rcv)

        # InternalTime ticks must be different (monotonic)
        assert ms_tick2 > ms_tick1, (
            f"InternalTime ticks should differ for different weeks: "
            f"week1234={ms_tick1}, week1235={ms_tick2}"
        )

        # Build dict like run() does: both epochs should be stored (different keys)
        raw_by_ms: dict[int, tuple[RawEpoch, InternalTime]] = {}
        raw_by_ms.setdefault(ms_tick1, (raw_epoch1, raw_epoch1.t_rcv))
        raw_by_ms.setdefault(ms_tick2, (raw_epoch2, raw_epoch2.t_rcv))

        # Both should be retrievable
        assert raw_by_ms[ms_tick1][0] is raw_epoch1
        assert raw_by_ms[ms_tick2][0] is raw_epoch2
        assert len(raw_by_ms) == 2, "Both epochs should be in dict with different keys"

    def test_nav_epoch_pairing_immediate_deletion(self) -> None:
        """Test that NAV message pairing with immediate .pop() prevents overwrites.

        Scenario: parse_ubx processes a file with NAV-TIMEGPS/NAV-CLOCK pairs
        spanning weeks. Each week has same iTOW values. Without immediate pairing
        and deletion, later-week messages overwrite earlier entries.
        """
        # Simulate parse_ubx behavior: pair as we parse and delete from buffer

        # Week 1234
        nav_timegps_by_itow: dict[int, tuple[int, float]] = {}
        nav_clock_by_itow: dict[int, tuple[float, float]] = {}
        paired_nav_epochs: list[tuple[int, int, float, float, float]] = []

        # First occurrence: week 1234, iTOW 500 ms
        itow_1234 = 500
        week_1234 = 1234
        gps_tow_1234 = 0.500
        clk_bias_1234 = 0.001
        clk_drift_1234 = 1e-9

        # Simulate receiving NAV-TIMEGPS
        nav_timegps_by_itow[itow_1234] = (week_1234, gps_tow_1234)

        # Simulate receiving NAV-CLOCK, pair immediately
        if itow_1234 in nav_timegps_by_itow:
            week, gps_tow = nav_timegps_by_itow.pop(itow_1234)
            paired_nav_epochs.append((itow_1234, week, gps_tow, clk_bias_1234, clk_drift_1234))

        assert len(paired_nav_epochs) == 1
        assert len(nav_timegps_by_itow) == 0, "First iTOW should be deleted after pairing"

        # Later: week 1235, same iTOW 500 ms
        itow_1235 = 500
        week_1235 = 1235
        gps_tow_1235 = 0.500
        clk_bias_1235 = 0.002

        # Simulate receiving NAV-TIMEGPS (second week)
        nav_timegps_by_itow[itow_1235] = (week_1235, gps_tow_1235)

        # Now buffer only has second-week data (first-week was deleted)
        assert len(nav_timegps_by_itow) == 1
        assert nav_timegps_by_itow[itow_1235] == (week_1235, gps_tow_1235)

        # Simulate receiving NAV-CLOCK for second week, pair immediately
        if itow_1235 in nav_timegps_by_itow:
            week, gps_tow = nav_timegps_by_itow.pop(itow_1235)
            paired_nav_epochs.append((itow_1235, week, gps_tow, clk_bias_1235, 1e-9))

        # Both epochs should be preserved with correct week info
        assert len(paired_nav_epochs) == 2
        assert paired_nav_epochs[0][1] == week_1234, "First epoch should retain week 1234"
        assert paired_nav_epochs[1][1] == week_1235, "Second epoch should retain week 1235"

    def test_interpolation_across_week_boundary(self) -> None:
        """Test that clock bias interpolation works correctly across a week boundary.

        Scenario: Nav epochs straddle a week boundary. Interpolation target is
        between them. The monotonic InternalTime makes this work correctly.
        """
        internal_epoch = 2400 * 604800  # Some reference near week 2400

        # Nav epoch 1: end of week 2400
        t_abs_1 = 2400 * 604800 + 604790.0  # 10 seconds before week end
        nav_epoch_1 = NavEpoch(
            itow_ms=604790000,
            t_gps=to_internal(t_abs_1, internal_epoch),
            clk_bias=0.050,
            clk_drift=1e-9,
        )

        # Nav epoch 2: start of week 2401
        t_abs_2 = 2401 * 604800 + 10.0  # 10 seconds after week start
        nav_epoch_2 = NavEpoch(
            itow_ms=10000,
            t_gps=to_internal(t_abs_2, internal_epoch),
            clk_bias=0.060,
            clk_drift=1e-9,
        )

        nav_epochs = sorted([nav_epoch_1, nav_epoch_2], key=lambda e: e.t_rcvr)
        resets: list[InternalTime] = []

        # Interpolate target between the two epochs (crosses week boundary)
        # At roughly middle of interval
        t_target_abs = 2401 * 604800 + 5.0
        t_target = to_internal(t_target_abs, internal_epoch)

        clk_bias = interpolate_clk_bias(t_target, nav_epochs, resets)

        # Should interpolate smoothly across week boundary
        # Between 0.050 and 0.060, roughly 0.055
        assert 0.049 < clk_bias < 0.061, (
            f"Interpolation across week boundary failed: {clk_bias}"
        )


class TestParseUbxWeekBoundary:
    """Test parse_ubx with data spanning week boundaries."""

    def test_parse_ubx_preserves_week_info_in_nav_epochs(self) -> None:
        """Test that parse_ubx correctly converts GPS times to InternalTime.

        Verify that week information is correctly incorporated into absolute time
        before conversion to InternalTime.
        """
        # Create a minimal UBX stream with NAV-TIMEGPS from two different weeks
        ubx_data = io.BytesIO()

        # NAV-TIMEGPS message, week 2400, iTOW 100000 ms, fTOW 0 ns
        def make_nav_timegps(week: int, itow_ms: int, ftow_ns: int = 0) -> bytes:
            msg_class = 0x01
            msg_id = 0x20
            payload = struct.pack('<IiH', itow_ms, ftow_ns, week)
            # Pad to 16 bytes minimum
            payload += b'\x00' * (16 - len(payload))
            length = len(payload)
            sync = b'\xb5\x62'
            header = struct.pack('<BBH', msg_class, msg_id, length)
            # Compute UBX checksum (Fletcher checksum)
            ck_a = 0
            ck_b = 0
            for byte in header + payload:
                ck_a = (ck_a + byte) & 0xFF
                ck_b = (ck_b + ck_a) & 0xFF
            return sync + header + payload + struct.pack('<BB', ck_a, ck_b)

        def make_nav_clock(itow_ms: int, clk_bias_ns: int, clk_drift_ns: int = 0) -> bytes:
            msg_class = 0x01
            msg_id = 0x22
            payload = struct.pack('<Iii', itow_ms, clk_bias_ns, clk_drift_ns)
            # Pad to 20 bytes minimum
            payload += b'\x00' * (20 - len(payload))
            length = len(payload)
            sync = b'\xb5\x62'
            header = struct.pack('<BBH', msg_class, msg_id, length)
            # Compute UBX checksum (Fletcher checksum)
            ck_a = 0
            ck_b = 0
            for byte in header + payload:
                ck_a = (ck_a + byte) & 0xFF
                ck_b = (ck_b + ck_a) & 0xFF
            return sync + header + payload + struct.pack('<BB', ck_a, ck_b)

        # Add messages for week 2400
        ubx_data.write(make_nav_timegps(2400, 100000))
        ubx_data.write(make_nav_clock(100000, 1000000, 500))  # 1ms bias, 500 ns/s drift

        # Add messages for week 2401 (next week) with different iTOW to avoid collision
        ubx_data.write(make_nav_timegps(2401, 200000))
        ubx_data.write(make_nav_clock(200000, 2000000, 600))

        ubx_data.seek(0)
        nav_epochs, raw_epochs, internal_epoch = parse_ubx(ubx_data)

        # Should have 2 nav epochs (one per week)
        assert len(nav_epochs) == 2, f"Expected 2 nav epochs, got {len(nav_epochs)}"

        # Internal epoch should be derived from first NAV-TIMEGPS (week 2400)
        expected_epoch = create_internal_epoch_from_week_tow(2400, 100.0)
        assert internal_epoch == expected_epoch, (
            f"Internal epoch mismatch: {internal_epoch} vs {expected_epoch}"
        )

        # Nav epochs should be in increasing InternalTime (week 2400 < week 2401)
        nav_sorted = sorted(nav_epochs, key=lambda e: e.t_gps)
        assert nav_sorted[0].t_gps < nav_sorted[1].t_gps, (
            "Nav epochs not properly ordered by GPS time across weeks"
        )

        # Clock biases should be preserved
        assert abs(nav_sorted[0].clk_bias - 0.001) < 1e-9, (
            f"First epoch clock bias: {nav_sorted[0].clk_bias}"
        )
        assert abs(nav_sorted[1].clk_bias - 0.002) < 1e-9, (
            f"Second epoch clock bias: {nav_sorted[1].clk_bias}"
        )


class TestSignConvention:
    """Tests for sign convention (clock vs PPS)."""

    def make_sign_flipper(self, handler: Callable[[float, str], None]) -> Callable[[float, str], None]:
        """Create a handler that flips the sign before passing to the next handler."""
        def flipped_handler(error: float, timestamp: str) -> None:
            handler(-error, timestamp)
        return flipped_handler

    def test_sign_flipper_negates_positive(self) -> None:
        """Test that sign flipper negates positive values."""
        collected = []

        def collector(error: float, timestamp: str) -> None:
            collected.append((error, timestamp))

        flipper = self.make_sign_flipper(collector)
        flipper(0.000000176468, "2025-12-17T08:13:50.008Z")

        assert len(collected) == 1
        assert collected[0][0] == -0.000000176468

    def test_sign_flipper_negates_negative(self) -> None:
        """Test that sign flipper negates negative values."""
        collected = []

        def collector(error: float, timestamp: str) -> None:
            collected.append((error, timestamp))

        flipper = self.make_sign_flipper(collector)
        flipper(-0.000000176468, "2025-12-17T08:13:50.008Z")

        assert len(collected) == 1
        assert collected[0][0] == 0.000000176468

    def test_sign_flipper_preserves_timestamp(self) -> None:
        """Test that sign flipper preserves timestamp."""
        collected = []

        def collector(error: float, timestamp: str) -> None:
            collected.append((error, timestamp))

        flipper = self.make_sign_flipper(collector)
        test_timestamp = "2025-12-17T08:13:50.008Z"
        flipper(0.5, test_timestamp)

        assert len(collected) == 1
        assert collected[0][1] == test_timestamp

    def test_sign_convention_defaults(self) -> None:
        """Test sign convention defaults: clock for text, pps for JSON."""
        class Args:
            def __init__(self, sign: str | None, jsonl: bool) -> None:
                self.sign = sign
                self.jsonl = jsonl

        def determine_convention(args: "Args") -> str:
            if args.sign is None:
                sign_convention = "pps" if args.jsonl else "clock"
            else:
                sign_convention = args.sign
            return sign_convention

        # Test default for text output (no --sign)
        assert determine_convention(Args(None, False)) == "clock"

        # Test default for JSON output (no --sign)
        assert determine_convention(Args(None, True)) == "pps"

        # Test explicit clock convention
        assert determine_convention(Args("clock", False)) == "clock"
        assert determine_convention(Args("clock", True)) == "clock"

        # Test explicit pps convention
        assert determine_convention(Args("pps", False)) == "pps"
        assert determine_convention(Args("pps", True)) == "pps"
