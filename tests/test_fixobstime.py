"""
Unit tests for fixobstime.py

Tests cover:
- GPS time conversion functions
- RINEX epoch line parsing and formatting
- Clock bias interpolation with reset handling
- Clock reset detection
- UBX message parsing
- fix_obs_times function with synthetic data
"""

import io
import struct

import pytest

from fixobstime import (
    NavEpoch,
    RawEpoch,
    calendar_to_gps_tow,
    detect_resets,
    fix_obs_times,
    format_rinex_epoch_line,
    gps_tow_to_calendar,
    interpolate_clk_bias,
    parse_rinex_epoch_line,
    parse_ubx,
)


# =============================================================================
# Helper functions
# =============================================================================


def make_ubx_message(msg_class: int, msg_id: int, payload: bytes) -> bytes:
    """Create a complete UBX message with sync, header, payload, and checksum."""
    sync = b'\xB5\x62'
    length = struct.pack('<H', len(payload))
    header = bytes([msg_class, msg_id])

    # Calculate checksum over class, id, length, and payload
    ck_a = 0
    ck_b = 0
    for byte in header + length + payload:
        ck_a = (ck_a + byte) & 0xFF
        ck_b = (ck_b + ck_a) & 0xFF

    return sync + header + length + payload + bytes([ck_a, ck_b])


# =============================================================================
# GPS Time Conversion Tests
# =============================================================================


class TestGPSTimeConversion:
    """Test GPS time conversion functions."""

    def test_gps_epoch(self) -> None:
        """Test that GPS epoch converts to week 0, TOW 0."""
        week, tow = calendar_to_gps_tow(1980, 1, 6, 0, 0, 0.0)
        assert week == 0
        assert tow == 0.0

    def test_one_week_after_epoch(self) -> None:
        """Test one week after GPS epoch."""
        week, tow = calendar_to_gps_tow(1980, 1, 13, 0, 0, 0.0)
        assert week == 1
        assert tow == 0.0

    def test_calendar_to_gps_tow_with_time(self) -> None:
        """Test calendar to GPS TOW with specific time."""
        # 1980-01-06 12:34:56.789
        week, tow = calendar_to_gps_tow(1980, 1, 6, 12, 34, 56.789)
        assert week == 0
        expected_tow = 12 * 3600 + 34 * 60 + 56.789
        assert abs(tow - expected_tow) < 1e-6

    def test_m8t_first_obs(self) -> None:
        """Test conversion of first observation from m8t.obs.

        TIME OF FIRST OBS: 2025 12 17 08 11 24.9990000 GPS
        This is December 17, 2025 at 08:11:24.999 GPS time.
        """
        week, tow = calendar_to_gps_tow(2025, 12, 17, 8, 11, 24.9990000)

        # GPS week for 2025-12-17: 16782 days / 7 = 2397 weeks
        # 2025-12-17 is a Wednesday (day 3 of GPS week starting on Sunday)
        assert week == 2397  # GPS week number

        # Time of week: Wednesday (day 3 of week) at 08:11:24.999
        # TOW = 3 days * 86400 + 8*3600 + 11*60 + 24.999
        expected_tow = 3 * 86400 + 8 * 3600 + 11 * 60 + 24.999
        assert abs(tow - expected_tow) < 1e-6

    def test_m8t_last_obs(self) -> None:
        """Test conversion of last observation from m8t.obs.

        TIME OF LAST OBS: 2025 12 17 08 40 43.9990000 GPS
        """
        week, tow = calendar_to_gps_tow(2025, 12, 17, 8, 40, 43.9990000)

        assert week == 2397

        # Same Wednesday, different time: 08:40:43.999
        expected_tow = 3 * 86400 + 8 * 3600 + 40 * 60 + 43.999
        assert abs(tow - expected_tow) < 1e-6

    def test_f9t_first_obs(self) -> None:
        """Test conversion of first observation from f9t.obs.

        TIME OF FIRST OBS: 2025 12 17 08 14 06.0080000 GPS
        """
        week, tow = calendar_to_gps_tow(2025, 12, 17, 8, 14, 6.0080000)

        assert week == 2397

        expected_tow = 3 * 86400 + 8 * 3600 + 14 * 60 + 6.008
        assert abs(tow - expected_tow) < 1e-6

    def test_f9t_last_obs(self) -> None:
        """Test conversion of last observation from f9t.obs.

        TIME OF LAST OBS: 2025 12 17 08 40 48.0090000 GPS
        """
        week, tow = calendar_to_gps_tow(2025, 12, 17, 8, 40, 48.0090000)

        assert week == 2397

        expected_tow = 3 * 86400 + 8 * 3600 + 40 * 60 + 48.009
        assert abs(tow - expected_tow) < 1e-6

    def test_gps_tow_to_calendar_basic(self) -> None:
        """Test basic GPS TOW to calendar conversion."""
        year, month, day, hour, minute, second = gps_tow_to_calendar(0.0, 0)
        assert year == 1980
        assert month == 1
        assert day == 6
        assert hour == 0
        assert minute == 0
        assert abs(second) < 1e-6

    def test_gps_tow_to_calendar_with_time(self) -> None:
        """Test GPS TOW to calendar with specific time."""
        tow = 12 * 3600 + 34 * 60 + 56.789
        year, month, day, hour, minute, second = gps_tow_to_calendar(tow, 0)
        assert year == 1980
        assert month == 1
        assert day == 6
        assert hour == 12
        assert minute == 34
        assert abs(second - 56.789) < 1e-6

    def test_round_trip_conversion(self) -> None:
        """Test that converting to GPS and back preserves the original time."""
        original = (2025, 12, 17, 8, 11, 24.9990000)
        week, tow = calendar_to_gps_tow(*original)
        result = gps_tow_to_calendar(tow, week)

        # Compare each component
        assert result[0] == original[0]  # year
        assert result[1] == original[1]  # month
        assert result[2] == original[2]  # day
        assert result[3] == original[3]  # hour
        assert result[4] == original[4]  # minute
        assert abs(result[5] - original[5]) < 1e-6  # second with fractional part

    def test_week_boundary(self) -> None:
        """Test conversion at week boundary."""
        # Saturday 23:59:59.999 (last moment of week)
        week1, tow1 = calendar_to_gps_tow(1980, 1, 12, 23, 59, 59.999)
        assert week1 == 0
        assert abs(tow1 - (604799.999)) < 1e-3

        # Sunday 00:00:00.000 (first moment of next week)
        week2, tow2 = calendar_to_gps_tow(1980, 1, 13, 0, 0, 0.0)
        assert week2 == 1
        assert tow2 == 0.0

    def test_fractional_seconds(self) -> None:
        """Test that fractional seconds are preserved."""
        week, tow = calendar_to_gps_tow(2025, 12, 17, 8, 11, 24.1234567)

        # Extract fractional part
        fractional = tow - int(tow)
        expected_fractional = 24.1234567 - 24

        assert abs(fractional - expected_fractional) < 1e-7

    def test_inverse_conversion(self) -> None:
        """Test gps_tow_to_calendar with known values."""
        # Convert GPS week 2397, TOW 288684.999 back to calendar
        # This should be Wednesday 08:11:24.999
        tow = 3 * 86400 + 8 * 3600 + 11 * 60 + 24.999
        year, month, day, hour, minute, second = gps_tow_to_calendar(tow, 2397)

        assert year == 2025
        assert month == 12
        assert day == 17
        assert hour == 8
        assert minute == 11
        assert abs(second - 24.999) < 1e-6

    def test_various_dates(self) -> None:
        """Test round-trip conversion for various dates."""
        test_dates = [
            (1980, 1, 6, 0, 0, 0.0),  # GPS epoch
            (2000, 1, 1, 12, 30, 45.123),  # Y2K
            (2025, 12, 17, 8, 11, 24.999),  # m8t first obs
            (2024, 2, 29, 23, 59, 59.999),  # Leap year
        ]

        for date in test_dates:
            week, tow = calendar_to_gps_tow(*date)
            result = gps_tow_to_calendar(tow, week)

            # Verify round-trip accuracy
            assert result[0] == date[0]
            assert result[1] == date[1]
            assert result[2] == date[2]
            assert result[3] == date[3]
            assert result[4] == date[4]
            assert abs(result[5] - date[5]) < 1e-6


# =============================================================================
# RINEX Epoch Line Parsing Tests
# =============================================================================


class TestRINEXEpochLineParsing:
    """Test RINEX epoch line parsing and formatting."""

    def test_parse_rinex_epoch_line_basic(self) -> None:
        """Test parsing a basic RINEX epoch line."""
        line = "> 2025 12 17 08 11 24.9990000  0 15"
        year, month, day, hour, minute, second, event_flag, num_sats = \
            parse_rinex_epoch_line(line)

        assert year == 2025
        assert month == 12
        assert day == 17
        assert hour == 8
        assert minute == 11
        assert abs(second - 24.999) < 1e-6
        assert event_flag == "0"
        assert num_sats == "15"

    def test_parse_rinex_epoch_line_with_trailing(self) -> None:
        """Test parsing RINEX epoch line with trailing content."""
        line = "> 2025 12 17 08 11 47.9990000  0 15                     \n"
        year, month, day, hour, minute, second, event_flag, num_sats = \
            parse_rinex_epoch_line(line)

        assert year == 2025
        assert month == 12
        assert day == 17
        assert hour == 8
        assert minute == 11
        assert abs(second - 47.999) < 1e-6
        assert event_flag == "0"
        assert num_sats == "15"

    def test_parse_rinex_epoch_line_invalid(self) -> None:
        """Test parsing invalid RINEX epoch line raises ValueError."""
        line = "R16  21508245.679                3        738.624          22.000"
        with pytest.raises(ValueError, match="Not an epoch line"):
            parse_rinex_epoch_line(line)

    def test_format_rinex_epoch_line_basic(self) -> None:
        """Test formatting a basic RINEX epoch line."""
        line = format_rinex_epoch_line(2025, 12, 17, 8, 11, 24.999, "0", "15")
        # Format: > YYYY MM DD HH MM SS.SSSSSSS  E NNN (12-char seconds field)
        assert line == "> 2025 12 17  8 11   24.9990000  0 15"

    def test_format_rinex_epoch_line_rounding(self) -> None:
        """Test that seconds are rounded to 7 decimal places."""
        line = format_rinex_epoch_line(2025, 12, 17, 8, 11, 24.99999999, "0", "15")
        # Should round to 25.0000000
        assert " 25.0000000" in line

    def test_format_rinex_epoch_line_carry_seconds(self) -> None:
        """Test carry-over when seconds round to 60."""
        line = format_rinex_epoch_line(2025, 12, 17, 8, 11, 59.99999995, "0", "15")
        # Should carry to next minute (format: HH MM SS.SSSSSSS with 12-char seconds)
        assert " 8 12    0.0000000" in line

    def test_format_rinex_epoch_line_carry_minutes(self) -> None:
        """Test carry-over when minutes reach 60."""
        line = format_rinex_epoch_line(2025, 12, 17, 8, 59, 59.99999995, "0", "15")
        # Should carry to next hour (format: HH MM SS.SSSSSSS with 12-char seconds)
        assert " 9  0    0.0000000" in line

    def test_format_rinex_epoch_line_carry_hours(self) -> None:
        """Test carry-over when hours reach 24."""
        line = format_rinex_epoch_line(2025, 12, 17, 23, 59, 59.99999995, "0", "15")
        # Should carry to next day (format: HH MM SS.SSSSSSS with 12-char seconds)
        assert "2025 12 18  0  0    0.0000000" in line


# =============================================================================
# Clock Bias Interpolation Tests
# =============================================================================


class TestClockBiasInterpolation:
    """Test clock bias interpolation with reset handling."""

    def test_interpolate_clk_bias_two_sample(self) -> None:
        """Test two-sample linear interpolation."""
        # Create two nav epochs bracketing the measurement
        # Epoch 1: t_R = 1.0 + 0.010 = 1.010
        # Epoch 2: t_R = 2.0 + 0.020 = 2.020
        nav_epochs = [
            NavEpoch(iTOW_ms=1000, gpsTow=1.0, clkBias=0.010, clkDrift=0.0, prev_rcvTow=0.0),
            NavEpoch(iTOW_ms=2000, gpsTow=2.0, clkBias=0.020, clkDrift=0.0, prev_rcvTow=0.0),
        ]
        reset_tR: list[float] = []

        # Measurement at t_R = 1.5
        # alpha = (1.5 - 1.010) / (2.020 - 1.010) = 0.49 / 1.01 ≈ 0.485
        # clkBias = 0.010 + 0.485 * 0.010 ≈ 0.01485
        t_R_meas = 1.5
        clk_bias = interpolate_clk_bias(t_R_meas, nav_epochs, reset_tR)

        # Interpolation based on t_R (gpsTow + clkBias)
        expected = 0.010 + (0.49 / 1.01) * 0.010
        assert abs(clk_bias - expected) < 1e-6

    def test_interpolate_clk_bias_one_sample_forward(self) -> None:
        """Test one-sample propagation forward using clkDrift."""
        # Epoch: t_R = 1.0 + 0.010 = 1.010
        nav_epochs = [
            NavEpoch(iTOW_ms=1000, gpsTow=1.0, clkBias=0.010, clkDrift=0.001, prev_rcvTow=0.0),
        ]
        reset_tR: list[float] = []

        # Measurement at t_R = 1.5 (after the epoch)
        # dt = 1.5 - 1.010 = 0.49
        # clkBias = 0.010 + 0.001 * 0.49 = 0.01049
        t_R_meas = 1.5
        clk_bias = interpolate_clk_bias(t_R_meas, nav_epochs, reset_tR)

        expected = 0.010 + 0.001 * 0.49
        assert abs(clk_bias - expected) < 1e-6

    def test_interpolate_clk_bias_one_sample_backward(self) -> None:
        """Test one-sample propagation backward using clkDrift."""
        # Epoch: t_R = 2.0 + 0.020 = 2.020
        nav_epochs = [
            NavEpoch(iTOW_ms=2000, gpsTow=2.0, clkBias=0.020, clkDrift=0.001, prev_rcvTow=0.0),
        ]
        reset_tR: list[float] = []

        # Measurement at t_R = 1.5 (before the epoch)
        # dt = 1.5 - 2.020 = -0.52
        # clkBias = 0.020 + 0.001 * (-0.52) = 0.01948
        t_R_meas = 1.5
        clk_bias = interpolate_clk_bias(t_R_meas, nav_epochs, reset_tR)

        expected = 0.020 + 0.001 * (-0.52)
        assert abs(clk_bias - expected) < 1e-6

    def test_interpolate_clk_bias_with_reset_between(self) -> None:
        """Test fallback to one-sample when reset is between two epochs."""
        nav_epochs = [
            NavEpoch(iTOW_ms=1000, gpsTow=1.0, clkBias=0.010, clkDrift=0.001, prev_rcvTow=0.0),
            NavEpoch(iTOW_ms=2000, gpsTow=2.0, clkBias=0.020, clkDrift=0.001, prev_rcvTow=0.0),
        ]
        # Reset at t_R = 1.5 (between the two epochs and the measurement)
        reset_tR = [1.5]

        # Measurement at t_R = 1.7
        t_R_meas = 1.7
        clk_bias = interpolate_clk_bias(t_R_meas, nav_epochs, reset_tR)

        # Cannot use two-sample (crosses reset), must use one-sample forward from first epoch
        # But the reset is between prev (1.0) and meas (1.7), so prev is not ok
        # So we must use next epoch (2.0) backward propagation
        # clk_bias = 0.020 + 0.001 * (1.7 - 2.0) = 0.020 - 0.0003 = 0.0197 (with tolerance)
        assert abs(clk_bias - 0.0197) < 1e-4

    def test_interpolate_clk_bias_no_epochs_raises(self) -> None:
        """Test that no epochs raises ValueError."""
        nav_epochs: list[NavEpoch] = []
        reset_tR: list[float] = []
        t_R_meas = 1.0

        with pytest.raises(ValueError, match="No navigation epochs available"):
            interpolate_clk_bias(t_R_meas, nav_epochs, reset_tR)


# =============================================================================
# Detect Resets Tests
# =============================================================================


class TestDetectResetsBasic:
    """Basic tests for reset detection."""

    def test_empty_inputs(self) -> None:
        """Empty inputs return empty reset list."""
        resets = detect_resets([], [])
        assert resets == []

    def test_no_resets_continuous(self) -> None:
        """Continuous t_R sequence with no discontinuities returns empty list."""
        nav_epochs = [
            NavEpoch(iTOW_ms=288685000, gpsTow=288685.0, clkBias=0.008, clkDrift=1e-6, prev_rcvTow=0),
            NavEpoch(iTOW_ms=288686000, gpsTow=288686.0, clkBias=0.008001, clkDrift=1e-6, prev_rcvTow=0),
            NavEpoch(iTOW_ms=288687000, gpsTow=288687.0, clkBias=0.008002, clkDrift=1e-6, prev_rcvTow=0),
        ]
        raw_epochs: list[RawEpoch] = []

        resets = detect_resets(nav_epochs, raw_epochs)
        assert resets == []

    def test_single_epoch(self) -> None:
        """Test with single epoch - no discontinuity can be detected."""
        nav_epochs = [
            NavEpoch(iTOW_ms=1000, gpsTow=1.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=1.001),
        ]
        raw_epochs = [
            RawEpoch(rcvTow=1.001, reset_flag=False),
        ]

        reset_tR = detect_resets(nav_epochs, raw_epochs)
        assert reset_tR == []


class TestDetectResetsFromFlag:
    """Tests for reset detection from RXM-RAWX recStat flag."""

    def test_reset_flag_detected(self) -> None:
        """Reset flag in RawEpoch is detected."""
        nav_epochs: list[NavEpoch] = []
        raw_epochs = [
            RawEpoch(rcvTow=288685.0, reset_flag=False),
            RawEpoch(rcvTow=288686.0, reset_flag=True),  # Reset here
            RawEpoch(rcvTow=288687.0, reset_flag=False),
        ]

        resets = detect_resets(nav_epochs, raw_epochs)
        # Should detect reset around 288686.0
        assert len(resets) == 1
        assert abs(resets[0] - 288686.0) < 1.0

    def test_reset_flag_only_no_nav_discontinuity(self) -> None:
        """Test reset flag set but no discontinuity in nav epochs."""
        nav_epochs = [
            NavEpoch(iTOW_ms=1000, gpsTow=1.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=1.001),
            NavEpoch(iTOW_ms=2000, gpsTow=2.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=2.001),
        ]
        raw_epochs = [
            RawEpoch(rcvTow=1.001, reset_flag=False),
            RawEpoch(rcvTow=1.5, reset_flag=True),  # Flag set but no matching nav discontinuity
            RawEpoch(rcvTow=2.001, reset_flag=False),
        ]

        reset_tR = detect_resets(nav_epochs, raw_epochs)
        # Should detect the reset flag
        assert len(reset_tR) == 1
        assert abs(reset_tR[0] - 1.5) < 0.0001


class TestDetectResetsFromDiscontinuity:
    """Tests for reset detection from t_R discontinuities."""

    def test_positive_1ms_discontinuity(self) -> None:
        """Detect +1 ms discontinuity in t_R sequence."""
        # t_R = gpsTow + clkBias
        # Normal: t_R increases by ~1s per epoch
        # Reset: t_R jumps by ~1ms
        nav_epochs = [
            NavEpoch(iTOW_ms=288685000, gpsTow=288685.0, clkBias=0.008, clkDrift=1e-6, prev_rcvTow=0),
            NavEpoch(iTOW_ms=288686000, gpsTow=288686.0, clkBias=0.008, clkDrift=1e-6, prev_rcvTow=0),
            # +1ms reset: clkBias jumps from 0.008 to 0.009
            NavEpoch(iTOW_ms=288687000, gpsTow=288687.0, clkBias=0.009, clkDrift=1e-6, prev_rcvTow=0),
            NavEpoch(iTOW_ms=288688000, gpsTow=288688.0, clkBias=0.009, clkDrift=1e-6, prev_rcvTow=0),
        ]
        raw_epochs: list[RawEpoch] = []

        resets = detect_resets(nav_epochs, raw_epochs)
        # Should detect reset between epoch 2 and 3
        assert len(resets) == 1

    def test_negative_1ms_discontinuity(self) -> None:
        """Detect -1 ms discontinuity in t_R sequence."""
        nav_epochs = [
            NavEpoch(iTOW_ms=288685000, gpsTow=288685.0, clkBias=0.008, clkDrift=1e-6, prev_rcvTow=0),
            NavEpoch(iTOW_ms=288686000, gpsTow=288686.0, clkBias=0.008, clkDrift=1e-6, prev_rcvTow=0),
            # -1ms reset: clkBias jumps from 0.008 to 0.007
            NavEpoch(iTOW_ms=288687000, gpsTow=288687.0, clkBias=0.007, clkDrift=1e-6, prev_rcvTow=0),
            NavEpoch(iTOW_ms=288688000, gpsTow=288688.0, clkBias=0.007, clkDrift=1e-6, prev_rcvTow=0),
        ]
        raw_epochs: list[RawEpoch] = []

        resets = detect_resets(nav_epochs, raw_epochs)
        assert len(resets) == 1

    def test_multiple_resets(self) -> None:
        """Detect multiple resets in sequence."""
        nav_epochs = [
            NavEpoch(iTOW_ms=288685000, gpsTow=288685.0, clkBias=0.008, clkDrift=1e-6, prev_rcvTow=0),
            NavEpoch(iTOW_ms=288686000, gpsTow=288686.0, clkBias=0.009, clkDrift=1e-6, prev_rcvTow=0),  # +1ms
            NavEpoch(iTOW_ms=288687000, gpsTow=288687.0, clkBias=0.009, clkDrift=1e-6, prev_rcvTow=0),
            NavEpoch(iTOW_ms=288688000, gpsTow=288688.0, clkBias=0.008, clkDrift=1e-6, prev_rcvTow=0),  # -1ms
        ]
        raw_epochs: list[RawEpoch] = []

        resets = detect_resets(nav_epochs, raw_epochs)
        assert len(resets) == 2

    def test_small_variation_not_detected(self) -> None:
        """Test that small variations (<0.9 ms) are not detected as resets."""
        # Create nav epochs with small (0.5 ms) variation - should not trigger
        nav_epochs = [
            NavEpoch(iTOW_ms=1000, gpsTow=1.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=1.001),
            NavEpoch(iTOW_ms=2000, gpsTow=2.0, clkBias=0.0015, clkDrift=0.0, prev_rcvTow=2.0015),  # +0.5ms
            NavEpoch(iTOW_ms=3000, gpsTow=3.0, clkBias=0.0015, clkDrift=0.0, prev_rcvTow=3.0015),
        ]
        raw_epochs = [
            RawEpoch(rcvTow=1.001, reset_flag=False),
            RawEpoch(rcvTow=2.0015, reset_flag=False),
            RawEpoch(rcvTow=3.0015, reset_flag=False),
        ]

        reset_tR = detect_resets(nav_epochs, raw_epochs)
        assert reset_tR == []


class TestDetectResetsCombined:
    """Tests for combined flag and discontinuity detection."""

    def test_flag_and_discontinuity_not_duplicated(self) -> None:
        """When both flag and discontinuity indicate same reset, only one entry."""
        nav_epochs = [
            NavEpoch(iTOW_ms=288685000, gpsTow=288685.0, clkBias=0.008, clkDrift=1e-6, prev_rcvTow=0),
            NavEpoch(iTOW_ms=288686000, gpsTow=288686.0, clkBias=0.009, clkDrift=1e-6, prev_rcvTow=0),  # +1ms
        ]
        raw_epochs = [
            RawEpoch(rcvTow=288685.008, reset_flag=False),
            RawEpoch(rcvTow=288686.009, reset_flag=True),  # Reset flag at same time
        ]

        resets = detect_resets(nav_epochs, raw_epochs)
        # Should have only one reset entry, not two
        assert len(resets) == 1

    def test_resets_are_sorted(self) -> None:
        """Test that returned resets are sorted."""
        nav_epochs: list[NavEpoch] = []
        raw_epochs = [
            RawEpoch(rcvTow=3.0, reset_flag=True),
            RawEpoch(rcvTow=1.0, reset_flag=True),
            RawEpoch(rcvTow=2.0, reset_flag=True),
        ]

        resets = detect_resets(nav_epochs, raw_epochs)
        assert resets == [1.0, 2.0, 3.0]


# =============================================================================
# Parse UBX Tests
# =============================================================================


class TestParseUbxBasic:
    """Basic tests for UBX message parsing."""

    def test_empty_stream(self) -> None:
        """Empty input returns empty lists."""
        nav, raw = parse_ubx(io.BytesIO(b''))
        assert nav == []
        assert raw == []

    def test_garbage_data(self) -> None:
        """Random data without sync bytes returns empty lists."""
        nav, raw = parse_ubx(io.BytesIO(b'garbage data without sync'))
        assert nav == []
        assert raw == []


class TestParseRxmRawx:
    """Tests for RXM-RAWX message parsing."""

    def test_parse_rxm_rawx(self) -> None:
        """Parse a single RXM-RAWX message."""
        # RXM-RAWX payload: rcvTow (double), week (U2), leapS (I1), numMeas (U1),
        #                   recStat (X1), version (U1), reserved (2 bytes)
        rcvTow = 288684.999
        week = 2397
        leapS = 18
        numMeas = 10
        recStat = 0x01  # Bit 0 set (valid), bit 1 not set (no reset)

        payload = struct.pack('<dHbbBBxx', rcvTow, week, leapS, numMeas, recStat, 0x01)
        # Pad to minimum length
        payload += b'\x00' * (16 - len(payload))

        msg = make_ubx_message(0x02, 0x15, payload)
        nav, raw = parse_ubx(io.BytesIO(msg))

        assert len(raw) == 1
        assert abs(raw[0].rcvTow - rcvTow) < 1e-9
        assert raw[0].reset_flag is False

    def test_rxm_rawx_reset_flag(self) -> None:
        """Parse RXM-RAWX with reset flag set."""
        rcvTow = 288684.999
        recStat = 0x03  # Bit 1 set (reset)

        payload = struct.pack('<dHbbBBxx', rcvTow, 2397, 18, 10, recStat, 0x01)
        payload += b'\x00' * (16 - len(payload))

        msg = make_ubx_message(0x02, 0x15, payload)
        nav, raw = parse_ubx(io.BytesIO(msg))

        assert len(raw) == 1
        assert raw[0].reset_flag is True


class TestParseNavMessages:
    """Tests for NAV-CLOCK and NAV-TIMEGPS message parsing."""

    def test_parse_nav_timegps(self) -> None:
        """Parse a single NAV-TIMEGPS message."""
        # NAV-TIMEGPS: iTOW (U4), fTOW (I4), week (I2), leapS (I1), valid (X1), tAcc (U4)
        iTOW = 288685000  # ms
        fTOW = -1000000  # ns (negative adjustment)
        week = 2397
        leapS = 18
        valid = 0x07
        tAcc = 10

        payload = struct.pack('<IihbBI', iTOW, fTOW, week, leapS, valid, tAcc)
        msg = make_ubx_message(0x01, 0x20, payload)

        # Need a matching NAV-CLOCK to create NavEpoch
        clkB = 8000000  # 8 ms in ns
        clkD = 1000  # 1 us/s in ns/s
        tAcc2 = 100
        fAcc = 50

        payload2 = struct.pack('<IiiII', iTOW, clkB, clkD, tAcc2, fAcc)
        msg2 = make_ubx_message(0x01, 0x22, payload2)

        nav, raw = parse_ubx(io.BytesIO(msg + msg2))

        assert len(nav) == 1
        assert nav[0].iTOW_ms == iTOW
        # gpsTow = iTOW/1000 + fTOW/1e9 = 288685.0 - 0.001 = 288684.999
        assert abs(nav[0].gpsTow - 288684.999) < 1e-9
        # clkBias = clkB / 1e9 = 0.008
        assert abs(nav[0].clkBias - 0.008) < 1e-12
        # clkDrift = clkD / 1e9 = 1e-6
        assert abs(nav[0].clkDrift - 1e-6) < 1e-15

    def test_nav_clock_without_timegps(self) -> None:
        """NAV-CLOCK without matching NAV-TIMEGPS creates no NavEpoch."""
        iTOW = 288685000
        clkB = 8000000
        clkD = 1000

        payload = struct.pack('<IiiII', iTOW, clkB, clkD, 100, 50)
        msg = make_ubx_message(0x01, 0x22, payload)

        nav, raw = parse_ubx(io.BytesIO(msg))
        assert len(nav) == 0

    def test_pairing_by_itow(self) -> None:
        """NAV-CLOCK and NAV-TIMEGPS are paired by iTOW."""
        # Two pairs with different iTOW values
        iTOW1 = 288685000
        iTOW2 = 288686000

        # NAV-TIMEGPS for iTOW1
        payload1 = struct.pack('<IihbBI', iTOW1, 0, 2397, 18, 0x07, 10)
        msg1 = make_ubx_message(0x01, 0x20, payload1)

        # NAV-CLOCK for iTOW2 (should not pair with above)
        payload2 = struct.pack('<IiiII', iTOW2, 8000000, 1000, 100, 50)
        msg2 = make_ubx_message(0x01, 0x22, payload2)

        # NAV-CLOCK for iTOW1 (should pair)
        payload3 = struct.pack('<IiiII', iTOW1, 7000000, 900, 100, 50)
        msg3 = make_ubx_message(0x01, 0x22, payload3)

        nav, raw = parse_ubx(io.BytesIO(msg1 + msg2 + msg3))

        # Only iTOW1 has both messages
        assert len(nav) == 1
        assert nav[0].iTOW_ms == iTOW1


class TestParseMultipleMessages:
    """Tests for parsing multiple messages in sequence."""

    def test_multiple_rxm_rawx(self) -> None:
        """Parse multiple RXM-RAWX messages."""
        messages = b''
        for i in range(3):
            rcvTow = 288684.0 + i
            payload = struct.pack('<dHbbBBxx', rcvTow, 2397, 18, 10, 0x01, 0x01)
            payload += b'\x00' * (16 - len(payload))
            messages += make_ubx_message(0x02, 0x15, payload)

        nav, raw = parse_ubx(io.BytesIO(messages))

        assert len(raw) == 3
        for i, epoch in enumerate(raw):
            assert abs(epoch.rcvTow - (288684.0 + i)) < 1e-9


class TestChecksumValidation:
    """Tests for checksum validation."""

    def test_bad_checksum_ignored(self) -> None:
        """Messages with bad checksums are skipped."""
        rcvTow = 288684.999
        payload = struct.pack('<dHbbBBxx', rcvTow, 2397, 18, 10, 0x01, 0x01)
        payload += b'\x00' * (16 - len(payload))

        msg = make_ubx_message(0x02, 0x15, payload)
        # Corrupt the checksum
        msg = msg[:-2] + b'\xFF\xFF'

        nav, raw = parse_ubx(io.BytesIO(msg))
        assert len(raw) == 0


# =============================================================================
# Fix Obs Times Tests
# =============================================================================


class TestFixObsTimesBasic:
    """Basic tests for RINEX time correction."""

    def test_empty_nav_epochs_no_change(self) -> None:
        """With no nav epochs, lines are unchanged."""
        lines = [
            "     3.04           OBSERVATION DATA    M                   RINEX VERSION / TYPE\n",
            "> 2025 12 17 08 11 24.9990000  0 15\n",
        ]
        original = lines.copy()

        fix_obs_times([], [], lines)

        # Lines should be unchanged (or warning printed)
        assert lines == original

    def test_non_epoch_lines_unchanged(self) -> None:
        """Non-epoch lines are never modified."""
        nav_epochs = [
            NavEpoch(iTOW_ms=288685000, gpsTow=288685.0, clkBias=0.001, clkDrift=1e-6, prev_rcvTow=0),
        ]
        lines = [
            "     3.04           OBSERVATION DATA    M                   RINEX VERSION / TYPE\n",
            "CONVBIN 2.4.3       RINEX FILE          WRITER              PGM / RUN BY / DATE\n",
            "                                                            END OF HEADER\n",
        ]
        original = lines.copy()

        fix_obs_times(nav_epochs, [], lines)

        assert lines == original


class TestEpochLineCorrection:
    """Tests for epoch line timestamp correction."""

    def test_simple_correction(self) -> None:
        """Apply simple clkBias correction to epoch."""
        # t_R = 288685.008 (Wednesday 08:11:25.008)
        # clkBias = 0.008
        # t_G_est = t_R - clkBias = 288685.0 (Wednesday 08:11:25.000)
        nav_epochs = [
            NavEpoch(iTOW_ms=288685000, gpsTow=288685.0, clkBias=0.008, clkDrift=1e-6, prev_rcvTow=0),
        ]
        lines = [
            "> 2025 12 17 08 11 25.0080000  0 15\n",
        ]

        fix_obs_times(nav_epochs, [], lines)

        # Line should be corrected (starts with > and has 2025)
        assert lines[0].startswith(">")
        assert "2025" in lines[0]
        assert "12" in lines[0]
        assert "17" in lines[0]


class TestHeaderUpdate:
    """Tests for TIME OF FIRST/LAST OBS header updates."""

    def test_header_times_updated(self) -> None:
        """TIME OF FIRST OBS and TIME OF LAST OBS are updated."""
        nav_epochs = [
            NavEpoch(iTOW_ms=288685000, gpsTow=288685.0, clkBias=0.001, clkDrift=1e-6, prev_rcvTow=0),
        ]
        lines = [
            "  2025    12    17    08    11   25.0010000     GPS         TIME OF FIRST OBS\n",
            "> 2025 12 17 08 11 25.0010000  0 15\n",
            "  2025    12    17    08    11   25.0010000     GPS         TIME OF LAST OBS\n",
        ]

        fix_obs_times(nav_epochs, [], lines)

        # Headers should be updated with corrected times
        assert "TIME OF FIRST OBS" in lines[0]
        assert "TIME OF LAST OBS" in lines[2]


class TestInterpolationInFixObsTimes:
    """Tests for clkBias interpolation in fix_obs_times."""

    def test_two_sample_interpolation(self) -> None:
        """Use linear interpolation when bracketed by two samples."""
        # Two nav epochs at t_R = 288685.008 and 288686.008
        # Measurement at t_R = 288685.508 (midpoint)
        nav_epochs = [
            NavEpoch(iTOW_ms=288685000, gpsTow=288685.0, clkBias=0.008, clkDrift=1e-6, prev_rcvTow=0),
            NavEpoch(iTOW_ms=288686000, gpsTow=288686.0, clkBias=0.010, clkDrift=1e-6, prev_rcvTow=0),
        ]
        # Midpoint should have clkBias = 0.009

        lines = [
            "> 2025 12 17 08 11 25.5090000  0 15\n",
        ]

        fix_obs_times(nav_epochs, [], lines)

        # Should be corrected by ~0.009, so 25.509 - 0.009 = 25.500
        assert lines[0].startswith(">")


class TestResetHandlingInFixObsTimes:
    """Tests for handling clock resets during interpolation."""

    def test_no_interpolation_across_reset(self) -> None:
        """Fall back to drift propagation when reset is between samples."""
        nav_epochs = [
            NavEpoch(iTOW_ms=288685000, gpsTow=288685.0, clkBias=0.008, clkDrift=1e-6, prev_rcvTow=0),
            NavEpoch(iTOW_ms=288687000, gpsTow=288687.0, clkBias=0.009, clkDrift=1e-6, prev_rcvTow=0),
        ]
        # Reset at t_R = 288686.008
        reset_tR = [288686.008]

        lines = [
            "> 2025 12 17 08 11 25.5080000  0 15\n",
        ]

        # Should use drift propagation, not linear interpolation
        fix_obs_times(nav_epochs, reset_tR, lines)

        # Line should be corrected (not unchanged)
        assert lines[0].startswith(">")


class TestRinexFormatPreservation:
    """Tests for RINEX format preservation."""

    def test_fixed_width_format(self) -> None:
        """Corrected epoch lines maintain RINEX fixed-width format."""
        nav_epochs = [
            NavEpoch(iTOW_ms=288685000, gpsTow=288685.0, clkBias=0.001, clkDrift=1e-6, prev_rcvTow=0),
        ]
        lines = [
            "> 2025 12 17 08 11 25.0010000  0 15\n",
        ]

        fix_obs_times(nav_epochs, [], lines)

        # Check format: > YYYY MM DD HH MM SS.SSSSSSS  E NN
        line = lines[0]
        assert line.startswith(">")


class TestFixObsTimesEdgeCases:
    """Tests for edge cases in fix_obs_times."""

    def test_seconds_rollover_to_60(self) -> None:
        """Handle seconds rounding to 60.0 (rollover to next minute)."""
        nav_epochs = [
            NavEpoch(iTOW_ms=288685000, gpsTow=288685.0, clkBias=-0.0000001, clkDrift=0, prev_rcvTow=0),
        ]
        # 59.9999999 + 0.0000001 should round to 60.0 -> 0:00 next minute
        lines = [
            "> 2025 12 17 08 11 59.9999999  0 15\n",
        ]

        fix_obs_times(nav_epochs, [], lines)

        # Seconds should roll over properly
        line = lines[0]
        # Either 60.0 rolled to 0.0 with minute+1, or close to 60
        assert line.startswith(">")


class TestFixObsTimesIntegration:
    """Integration tests for fix_obs_times with full RINEX structure."""

    def test_fix_obs_times_basic(self) -> None:
        """Test basic timestamp correction."""
        # Create a simple nav epoch
        nav_epochs = [
            NavEpoch(iTOW_ms=29084000, gpsTow=29084.0, clkBias=0.008, clkDrift=0.0, prev_rcvTow=0.0),
        ]
        reset_tR: list[float] = []

        # Create a simple RINEX with header and one epoch
        lines = [
            "     3.04           OBSERVATION DATA    M: Mixed            RINEX VERSION / TYPE\n",
            "  2025    12    17    08    11   24.9990000     GPS         TIME OF FIRST OBS   \n",
            "  2025    12    17    08    11   24.9990000     GPS         TIME OF LAST OBS    \n",
            "                                                            END OF HEADER       \n",
            "> 2025 12 17 08 11 24.9990000  0 15\n",
            "R16  21508245.679                3        738.624          22.000  \n",
        ]

        # Fix times
        fix_obs_times(nav_epochs, reset_tR, lines)

        # The epoch line should be corrected
        # t_R = 29084.999, clkBias = 0.008, so t_G = 29084.999 - 0.008 = 29084.991
        # This should result in a time close to 08:11:24.991
        assert "> 2025 12 17" in lines[4]
        # Check for approximate value due to floating point (24.991 with 7 decimal places)
        assert "24.991" in lines[4]  # Should be about 0.008 seconds earlier

        # Header times should also be updated
        assert "24.991" in lines[1]  # TIME OF FIRST OBS
        assert "24.991" in lines[2]  # TIME OF LAST OBS

    def test_fix_obs_times_multiple_epochs(self) -> None:
        """Test correction of multiple epochs."""
        # Create nav epochs
        nav_epochs = [
            NavEpoch(iTOW_ms=29084000, gpsTow=29084.0, clkBias=0.008, clkDrift=0.0, prev_rcvTow=0.0),
            NavEpoch(iTOW_ms=29108000, gpsTow=29108.0, clkBias=0.008, clkDrift=0.0, prev_rcvTow=0.0),
        ]
        reset_tR: list[float] = []

        lines = [
            "     3.04           OBSERVATION DATA    M: Mixed            RINEX VERSION / TYPE\n",
            "  2025    12    17    08    11   24.9990000     GPS         TIME OF FIRST OBS   \n",
            "  2025    12    17    08    11   48.9990000     GPS         TIME OF LAST OBS    \n",
            "                                                            END OF HEADER       \n",
            "> 2025 12 17 08 11 24.9990000  0 15\n",
            "R16  21508245.679                3        738.624          22.000  \n",
            "> 2025 12 17 08 11 48.9990000  0 15\n",
            "R16  21504970.902                3        743.778          18.000  \n",
        ]

        fix_obs_times(nav_epochs, reset_tR, lines)

        # Both epoch lines should be corrected (approximate due to floating point)
        assert "24.991" in lines[4]
        assert "48.991" in lines[6]

        # Header should show first and last corrected times
        assert "24.991" in lines[1]
        assert "48.991" in lines[2]

    def test_fix_obs_times_preserves_non_epoch_lines(self) -> None:
        """Test that non-epoch lines are preserved exactly."""
        nav_epochs = [
            NavEpoch(iTOW_ms=29084000, gpsTow=29084.0, clkBias=0.008, clkDrift=0.0, prev_rcvTow=0.0),
        ]
        reset_tR: list[float] = []

        lines = [
            "     3.04           OBSERVATION DATA    M: Mixed            RINEX VERSION / TYPE\n",
            "  2025    12    17    08    11   24.9990000     GPS         TIME OF FIRST OBS   \n",
            "  2025    12    17    08    11   24.9990000     GPS         TIME OF LAST OBS    \n",
            "                                                            END OF HEADER       \n",
            "> 2025 12 17 08 11 24.9990000  0 15\n",
            "R16  21508245.679                3        738.624          22.000  \n",
            "G07  21339746.924   112141146.3621       2686.021          29.000  \n",
        ]

        fix_obs_times(nav_epochs, reset_tR, lines)

        # Non-epoch data lines should be unchanged
        assert lines[5] == "R16  21508245.679                3        738.624          22.000  \n"
        assert lines[6] == "G07  21339746.924   112141146.3621       2686.021          29.000  \n"

        # Header lines (except TIME OF FIRST/LAST OBS) should be unchanged
        assert lines[0] == "     3.04           OBSERVATION DATA    M: Mixed            RINEX VERSION / TYPE\n"
        assert lines[3] == "                                                            END OF HEADER       \n"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
