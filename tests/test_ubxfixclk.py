"""Unit tests for ubxfixclk GPS time utilities."""

from dataclasses import dataclass
from pathlib import Path

try:
    import pytest
except ImportError:
    pytest = None  # type: ignore

import io
import struct

from ubxfixclk import (
    SECONDS_PER_DAY,
    SECONDS_PER_WEEK,
    NavEpoch,
    RawEpoch,
    calendar_to_gps_tow,
    days_in_month,
    detect_resets,
    format_rfc3339,
    gps_tow_to_calendar,
    interpolate_clk_bias,
    nearest_millisecond_seconds,
    parse_clk_line,
    parse_ubx,
    run,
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
        """Test formatting GPS epoch."""
        result = format_rfc3339(0, 0.0)
        assert result == "1980-01-06T00:00:00.000000Z"

    def test_with_fractional_seconds(self) -> None:
        """Test formatting with fractional seconds."""
        # GPS epoch + 12:34:56.008
        tow = 12 * 3600 + 34 * 60 + 56.008
        result = format_rfc3339(0, tow)
        assert result == "1980-01-06T12:34:56.008000Z"

    def test_microsecond_precision(self) -> None:
        """Test microsecond precision."""
        tow = 12 * 3600 + 34 * 60 + 56.123456
        result = format_rfc3339(0, tow)
        assert result == "1980-01-06T12:34:56.123456Z"

    def test_known_date(self) -> None:
        """Test formatting a known date."""
        # Get week and tow for 2025-12-17 08:14:07.008
        week, tow = calendar_to_gps_tow(2025, 12, 17, 8, 14, 7.008)
        result = format_rfc3339(week, tow)
        assert result == "2025-12-17T08:14:07.008000Z"

    def test_format_structure(self) -> None:
        """Test that output matches RFC3339 format."""
        week, tow = calendar_to_gps_tow(2025, 12, 17, 12, 34, 56.123456)
        result = format_rfc3339(week, tow)

        assert result.count('T') == 1
        assert result.endswith('Z')
        assert result.count(':') == 2
        assert result.count('-') == 2
        assert result.count('.') == 1
        assert len(result) == 27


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
        nav_epoch = NavEpoch(iTOW_ms=432000000, gpsTow=432000.5, clkBias=0.05, clkDrift=1e-9)
        assert nav_epoch.iTOW_ms == 432000000
        assert nav_epoch.gpsTow == 432000.5
        assert nav_epoch.clkBias == 0.05
        assert nav_epoch.clkDrift == 1e-9

    def test_t_R_property(self) -> None:
        """Test t_R property computes gpsTow + clkBias."""
        nav_epoch = NavEpoch(iTOW_ms=432000000, gpsTow=432000.0, clkBias=0.05, clkDrift=1e-9)
        assert abs(nav_epoch.t_R - 432000.05) < 1e-9


class TestRawEpoch:
    """Test RawEpoch dataclass."""

    def test_creation(self) -> None:
        """Test RawEpoch creation."""
        raw_epoch = RawEpoch(rcvTow=432001.5, week=2295, reset_flag=True)
        assert raw_epoch.rcvTow == 432001.5
        assert raw_epoch.week == 2295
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

    def test_nav_timegps_and_clock_matching(self) -> None:
        """Test that NAV-CLOCK and NAV-TIMEGPS are matched by iTOW."""
        week = 2295
        iTOW = 432000000  # milliseconds
        fTOW = 123456789  # nanoseconds
        clkB = 50000000  # 50 ms in nanoseconds
        clkD = 1000  # drift in ns/s

        # NAV-TIMEGPS (0x01, 0x20)
        payload_timegps = struct.pack('<IiH', iTOW, fTOW, week) + b'\x00' * 6
        msg_timegps = create_ubx_message(0x01, 0x20, payload_timegps)

        # NAV-CLOCK (0x01, 0x22)
        payload_clock = struct.pack('<Iii', iTOW, clkB, clkD) + b'\x00' * 8
        msg_clock = create_ubx_message(0x01, 0x22, payload_clock)

        ubx_file = io.BytesIO(msg_timegps + msg_clock)
        nav_epochs, raw_epochs = parse_ubx(ubx_file)

        assert len(nav_epochs) == 1
        nav_epoch = nav_epochs[0]

        expected_gpsTow = iTOW / 1000.0 + fTOW / 1e9
        expected_clk_bias = clkB / 1e9
        expected_clk_drift = clkD / 1e9

        assert nav_epoch.iTOW_ms == iTOW
        assert abs(nav_epoch.gpsTow - expected_gpsTow) < 1e-9
        assert abs(nav_epoch.clkBias - expected_clk_bias) < 1e-12
        assert abs(nav_epoch.clkDrift - expected_clk_drift) < 1e-12

    def test_nav_clock_without_matching_timegps(self) -> None:
        """Test that NAV-CLOCK without matching NAV-TIMEGPS is ignored."""
        week = 2295
        iTOW1 = 432000000
        fTOW1 = 0
        payload_timegps = struct.pack('<IiH', iTOW1, fTOW1, week) + b'\x00' * 6
        msg_timegps = create_ubx_message(0x01, 0x20, payload_timegps)

        iTOW2 = 433000000  # Different iTOW
        clkB = 50000000
        clkD = 1000
        payload_clock = struct.pack('<Iii', iTOW2, clkB, clkD) + b'\x00' * 8
        msg_clock = create_ubx_message(0x01, 0x22, payload_clock)

        ubx_file = io.BytesIO(msg_timegps + msg_clock)
        nav_epochs, raw_epochs = parse_ubx(ubx_file)

        # Should have no NavEpochs (no matching iTOW)
        assert len(nav_epochs) == 0

    def test_multiple_nav_epochs(self) -> None:
        """Test parsing multiple NAV-CLOCK and NAV-TIMEGPS pairs."""
        week = 2295
        messages = b''

        for i in range(3):
            iTOW = 432000000 + i * 1000  # 1 second apart
            fTOW = 0
            clkB = 50000000 + i * 1000000

            payload_timegps = struct.pack('<IiH', iTOW, fTOW, week) + b'\x00' * 6
            msg_timegps = create_ubx_message(0x01, 0x20, payload_timegps)

            payload_clock = struct.pack('<Iii', iTOW, clkB, 1000) + b'\x00' * 8
            msg_clock = create_ubx_message(0x01, 0x22, payload_clock)

            messages += msg_timegps + msg_clock

        ubx_file = io.BytesIO(messages)
        nav_epochs, raw_epochs = parse_ubx(ubx_file)

        assert len(nav_epochs) == 3

    def test_rxm_rawx_parsing(self) -> None:
        """Test RXM-RAWX message parsing."""
        week = 2295
        rcvTow = 432001.5
        recStat_no_reset = 0x00
        recStat_with_reset = 0x02

        # RXM-RAWX without reset
        payload_rawx1 = struct.pack('<dHbBB', rcvTow, week, 18, 0, recStat_no_reset) + b'\x00' * 100
        msg_rawx1 = create_ubx_message(0x02, 0x15, payload_rawx1)

        # RXM-RAWX with reset
        payload_rawx2 = struct.pack('<dHbBB', rcvTow + 1.0, week, 18, 0, recStat_with_reset) + b'\x00' * 100
        msg_rawx2 = create_ubx_message(0x02, 0x15, payload_rawx2)

        ubx_file = io.BytesIO(msg_rawx1 + msg_rawx2)
        nav_epochs, raw_epochs = parse_ubx(ubx_file)

        assert len(raw_epochs) == 2
        assert raw_epochs[0].reset_flag is False
        assert raw_epochs[1].reset_flag is True
        assert abs(raw_epochs[0].rcvTow - rcvTow) < 1e-9
        assert abs(raw_epochs[1].rcvTow - (rcvTow + 1.0)) < 1e-9

    def test_invalid_sync_bytes_skipped(self) -> None:
        """Test that invalid sync bytes are skipped."""
        garbage = b'\x00\x01\x02\x03\x04\x05'

        week = 2295
        iTOW = 432000000
        fTOW = 0
        clkB = 50000000
        clkD = 1000

        payload_timegps = struct.pack('<IiH', iTOW, fTOW, week) + b'\x00' * 6
        msg_timegps = create_ubx_message(0x01, 0x20, payload_timegps)

        payload_clock = struct.pack('<Iii', iTOW, clkB, clkD) + b'\x00' * 8
        msg_clock = create_ubx_message(0x01, 0x22, payload_clock)

        ubx_file = io.BytesIO(garbage + msg_timegps + msg_clock)
        nav_epochs, raw_epochs = parse_ubx(ubx_file)

        # Should still parse the valid message
        assert len(nav_epochs) == 1

    def test_invalid_checksum_skipped(self) -> None:
        """Test that messages with invalid checksums are skipped."""
        week = 2295
        iTOW = 432000000
        fTOW = 0
        payload_timegps = struct.pack('<IiH', iTOW, fTOW, week) + b'\x00' * 6

        # Manually construct message with bad checksum
        msg = b'\xb5\x62'
        header = struct.pack('<BBH', 0x01, 0x20, len(payload_timegps))
        msg += header + payload_timegps
        msg += b'\xFF\xFF'  # Bad checksum

        # Add a valid message after
        clkB = 50000000
        clkD = 1000
        payload_clock = struct.pack('<Iii', iTOW, clkB, clkD) + b'\x00' * 8
        valid_timegps = create_ubx_message(0x01, 0x20, payload_timegps)
        valid_clock = create_ubx_message(0x01, 0x22, payload_clock)

        ubx_file = io.BytesIO(msg + valid_timegps + valid_clock)
        nav_epochs, raw_epochs = parse_ubx(ubx_file)

        # Should parse only the valid messages
        assert len(nav_epochs) == 1

    def test_empty_file(self) -> None:
        """Test that empty file returns empty lists."""
        ubx_file = io.BytesIO(b'')
        nav_epochs, raw_epochs = parse_ubx(ubx_file)
        assert nav_epochs == []
        assert raw_epochs == []

    def test_negative_clock_bias(self) -> None:
        """Test parsing with negative clock bias."""
        week = 2295
        iTOW = 432000000
        fTOW = 0
        clkB = -25000000  # -25 ms
        clkD = -500

        payload_timegps = struct.pack('<IiH', iTOW, fTOW, week) + b'\x00' * 6
        msg_timegps = create_ubx_message(0x01, 0x20, payload_timegps)

        payload_clock = struct.pack('<Iii', iTOW, clkB, clkD) + b'\x00' * 8
        msg_clock = create_ubx_message(0x01, 0x22, payload_clock)

        ubx_file = io.BytesIO(msg_timegps + msg_clock)
        nav_epochs, raw_epochs = parse_ubx(ubx_file)

        assert len(nav_epochs) == 1
        assert nav_epochs[0].clkBias < 0
        assert abs(nav_epochs[0].clkBias - (clkB / 1e9)) < 1e-12


class TestDetectResets:
    """Test detect_resets function."""

    def test_no_resets_continuous_sequence(self) -> None:
        """Test that continuous sequence returns empty list."""
        nav_epochs = [
            NavEpoch(iTOW_ms=0, gpsTow=0.0, clkBias=0.050, clkDrift=1e-9),
            NavEpoch(iTOW_ms=1000, gpsTow=1.0, clkBias=0.050, clkDrift=1e-9),
            NavEpoch(iTOW_ms=2000, gpsTow=2.0, clkBias=0.050, clkDrift=1e-9),
        ]
        raw_epochs: list[RawEpoch] = []

        resets = detect_resets(nav_epochs, raw_epochs)
        assert resets == []

    def test_reset_flag_in_raw_epoch(self) -> None:
        """Test that reset flag in RawEpoch is detected."""
        nav_epochs = [
            NavEpoch(iTOW_ms=0, gpsTow=0.0, clkBias=0.050, clkDrift=1e-9),
            NavEpoch(iTOW_ms=1000, gpsTow=1.0, clkBias=0.050, clkDrift=1e-9),
        ]

        raw_epochs = [
            RawEpoch(rcvTow=0.5, week=2295, reset_flag=False),
            RawEpoch(rcvTow=1.5, week=2295, reset_flag=True),
        ]

        resets = detect_resets(nav_epochs, raw_epochs)
        assert resets == [1.5]

    def test_multiple_reset_flags(self) -> None:
        """Test that multiple reset flags are all detected."""
        nav_epochs: list[NavEpoch] = []

        raw_epochs = [
            RawEpoch(rcvTow=0.5, week=2295, reset_flag=True),
            RawEpoch(rcvTow=1.5, week=2295, reset_flag=True),
            RawEpoch(rcvTow=2.5, week=2295, reset_flag=True),
        ]

        resets = detect_resets(nav_epochs, raw_epochs)
        assert resets == [0.5, 1.5, 2.5]

    def test_discontinuity_detected(self) -> None:
        """Test detection of ~1ms discontinuity in nav data."""
        # t_R = gpsTow + clkBias
        # Create discontinuity: t_R jumps by ~1ms more than expected
        nav_epochs = [
            NavEpoch(iTOW_ms=0, gpsTow=0.0, clkBias=0.050, clkDrift=1e-9),  # t_R = 0.050
            NavEpoch(iTOW_ms=1000, gpsTow=1.0, clkBias=0.050, clkDrift=1e-9),  # t_R = 1.050
            NavEpoch(iTOW_ms=2000, gpsTow=2.0, clkBias=0.051, clkDrift=1e-9),  # t_R = 2.051 (1ms jump in bias)
        ]
        raw_epochs: list[RawEpoch] = []

        resets = detect_resets(nav_epochs, raw_epochs)
        # The discontinuity detection looks for ~1ms jumps
        # 1ms change in clkBias should trigger detection
        assert len(resets) == 1

    def test_small_discontinuity_not_detected(self) -> None:
        """Test that small discontinuities (<0.9ms) are not detected."""
        nav_epochs = [
            NavEpoch(iTOW_ms=0, gpsTow=0.0, clkBias=0.050, clkDrift=1e-9),
            NavEpoch(iTOW_ms=1000, gpsTow=1.0, clkBias=0.050, clkDrift=1e-9),
            NavEpoch(iTOW_ms=2000, gpsTow=2.0, clkBias=0.0505, clkDrift=1e-9),  # 0.5ms jump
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
            NavEpoch(iTOW_ms=0, gpsTow=0.0, clkBias=0.050, clkDrift=1e-9),
        ]
        raw_epochs: list[RawEpoch] = []

        resets = detect_resets(nav_epochs, raw_epochs)
        assert resets == []

    def test_resets_are_sorted(self) -> None:
        """Test that returned resets are sorted."""
        nav_epochs: list[NavEpoch] = []

        raw_epochs = [
            RawEpoch(rcvTow=2.5, week=2295, reset_flag=True),
            RawEpoch(rcvTow=0.5, week=2295, reset_flag=True),
            RawEpoch(rcvTow=1.5, week=2295, reset_flag=True),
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
            NavEpoch(iTOW_ms=0, gpsTow=0.0, clkBias=0.050, clkDrift=1e-9),  # t_R = 0.050
            NavEpoch(iTOW_ms=2000, gpsTow=2.0, clkBias=0.060, clkDrift=1e-9),  # t_R = 2.060
        ]
        resets: list[float] = []

        # Interpolate at midpoint t_R = 1.055
        t_target = 1.055
        clk_bias = interpolate_clk_bias(t_target, nav_epochs, resets)

        # Expected: 0.050 + 0.5 * (0.060 - 0.050) = 0.055
        assert abs(clk_bias - 0.055) < 1e-9

    def test_interpolation_at_sample_point(self) -> None:
        """Test interpolation exactly at a sample point."""
        nav_epochs = [
            NavEpoch(iTOW_ms=0, gpsTow=0.0, clkBias=0.050, clkDrift=1e-9),  # t_R = 0.050
            NavEpoch(iTOW_ms=2000, gpsTow=2.0, clkBias=0.060, clkDrift=1e-9),  # t_R = 2.060
        ]
        resets: list[float] = []

        # Interpolate exactly at first sample
        clk_bias = interpolate_clk_bias(0.050, nav_epochs, resets)
        assert abs(clk_bias - 0.050) < 1e-9

    def test_one_sample_propagation_forward(self) -> None:
        """Test one-sample propagation forward using clkDrift."""
        nav_epochs = [
            NavEpoch(iTOW_ms=0, gpsTow=0.0, clkBias=0.050, clkDrift=1e-6),  # t_R = 0.050
        ]
        resets: list[float] = []

        # Propagate forward 10 seconds from t_R
        t_target = 10.050
        clk_bias = interpolate_clk_bias(t_target, nav_epochs, resets)

        # Expected: 0.050 + 1e-6 * 10 = 0.05001
        expected = 0.050 + 1e-6 * 10.0
        assert abs(clk_bias - expected) < 1e-12

    def test_reset_boundary_respected(self) -> None:
        """Test that interpolation respects reset boundaries."""
        nav_epochs = [
            NavEpoch(iTOW_ms=0, gpsTow=0.0, clkBias=0.050, clkDrift=1e-9),  # t_R = 0.050
            NavEpoch(iTOW_ms=2000, gpsTow=2.0, clkBias=0.060, clkDrift=1e-9),  # t_R = 2.060
        ]
        # Reset at t_R = 1.0 means we can't interpolate across it
        resets = [1.0]

        # Interpolate after the reset - should use second sample's drift
        t_target = 1.5
        clk_bias = interpolate_clk_bias(t_target, nav_epochs, resets)

        # Should propagate backwards from second sample using drift
        expected = 0.060 + 1e-9 * (1.5 - 2.060)
        assert abs(clk_bias - expected) < 1e-9

    def test_no_nav_epochs_raises(self) -> None:
        """Test that empty nav_epochs raises ValueError."""
        nav_epochs: list[NavEpoch] = []
        resets: list[float] = []

        with pytest.raises(ValueError, match="No navigation epochs available"):
            interpolate_clk_bias(1.0, nav_epochs, resets)


class TestIntegration:
    """Integration tests combining multiple functions."""

    def test_calendar_round_trip_with_format(self) -> None:
        """Test calendar -> GPS -> format round trip."""
        # Start with a known date
        year, month, day = 2025, 12, 17
        hour, minute, second = 8, 14, 7.008

        # Convert to GPS
        week, tow = calendar_to_gps_tow(year, month, day, hour, minute, second)

        # Format to RFC3339
        result = format_rfc3339(week, tow)

        assert result == "2025-12-17T08:14:07.008000Z"

    def test_parse_clk_line_with_format(self) -> None:
        """Test that parsing and formatting a CLK line gives consistent time."""
        line = "AR F9T0 2025 12 17 08 14 07.008000  2    8.423285200789e-03  8.506691955388e-10"

        week, tow, _ = parse_clk_line(line)
        result = format_rfc3339(week, tow)

        assert result == "2025-12-17T08:14:07.008000Z"


@dataclass
class ErrorStats:
    """Statistics for PPS timing errors."""

    count: int
    max_abs: float
    avg_abs: float
    avg: float


def compute_error_stats(ubx_path: Path, clk_path: Path) -> ErrorStats:
    """Run ubxfixclk on dataset and compute error statistics.

    Args:
        ubx_path: Path to .ubx file
        clk_path: Path to .clk file

    Returns:
        ErrorStats with computed statistics
    """
    errors: list[float] = []

    def collect_error(error: float, _timestamp: str) -> None:
        errors.append(error)

    with open(ubx_path, "rb") as ubx_f, open(clk_path) as clk_f:
        run(ubx_f, clk_f, collect_error)

    if not errors:
        raise ValueError("No errors collected")

    abs_errors = [abs(e) for e in errors]
    return ErrorStats(
        count=len(errors),
        max_abs=max(abs_errors),
        avg_abs=sum(abs_errors) / len(errors),
        avg=sum(errors) / len(errors),
    )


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
        pytest.skip(f"Dataset not available: {ubx_path.name}")  # type: ignore[union-attr]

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
    """Integration tests for PPS error computation on real datasets."""

    def test_f9t_error_statistics(self) -> None:
        """Test that f9t dataset produces expected error statistics.

        The ZED-F9T is a dual-band receiver.
        """
        # Actual: max_abs ~8.8ns, avg_abs ~3.6ns, avg ~-3.6ns
        assert_error_stats_in_range(
            DATA_DIR / "f9t.20251217.ubx",
            DATA_DIR / "f9t.20251217.ur.clk",
            min_count=50000,
            max_abs_range=(7e-9, 11e-9),
            avg_abs_range=(2e-9, 5e-9),
            avg_range=(-5e-9, -2e-9),
        )

    def test_m8t_error_statistics(self) -> None:
        """Test that m8t dataset produces expected error statistics.

        The NEO-M8T is a single-band receiver.
        """
        # Actual: max_abs ~49ns, avg_abs ~14ns, avg ~-8ns
        assert_error_stats_in_range(
            DATA_DIR / "m8t.ubx",
            DATA_DIR / "m8t.20251217.ur.clk",
            min_count=50000,
            max_abs_range=(40e-9, 60e-9),
            avg_abs_range=(10e-9, 18e-9),
            avg_range=(-12e-9, -5e-9),
        )
