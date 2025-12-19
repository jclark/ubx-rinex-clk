"""
Unit tests for fixobstime.py

Tests cover:
- GPS time conversion functions
- RINEX epoch line parsing and formatting
- Clock bias interpolation with reset handling
- fix_obs_times function with synthetic data
"""

import pytest

from fixobstime import (
    NavEpoch,
    calendar_to_gps_tow,
    fix_obs_times,
    format_rinex_epoch_line,
    gps_tow_to_calendar,
    interpolate_clk_bias,
    parse_rinex_epoch_line,
)


class TestGPSTimeConversion:
    """Test GPS time conversion functions."""

    def test_calendar_to_gps_tow_basic(self) -> None:
        """Test basic calendar to GPS TOW conversion."""
        # GPS epoch itself: 1980-01-06 00:00:00 -> week 0, tow 0
        week, tow = calendar_to_gps_tow(1980, 1, 6, 0, 0, 0.0)
        assert week == 0
        assert tow == 0.0

    def test_calendar_to_gps_tow_with_time(self) -> None:
        """Test calendar to GPS TOW with specific time."""
        # 1980-01-06 12:34:56.789
        week, tow = calendar_to_gps_tow(1980, 1, 6, 12, 34, 56.789)
        assert week == 0
        expected_tow = 12 * 3600 + 34 * 60 + 56.789
        assert abs(tow - expected_tow) < 1e-6

    def test_calendar_to_gps_tow_one_week(self) -> None:
        """Test calendar to GPS TOW after one week."""
        # 1980-01-13 00:00:00 -> week 1, tow 0
        week, tow = calendar_to_gps_tow(1980, 1, 13, 0, 0, 0.0)
        assert week == 1
        assert abs(tow) < 1e-6

    def test_calendar_to_gps_tow_recent_date(self) -> None:
        """Test with a recent date (from the sample .obs file)."""
        # 2025-12-17 08:11:24.999
        week, tow = calendar_to_gps_tow(2025, 12, 17, 8, 11, 24.999)
        # GPS week for 2025-12-17 is around 2396
        assert week > 2000  # Sanity check
        assert 0 <= tow < 604800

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
        """Test round-trip conversion consistency."""
        # Start with a known date/time
        orig_year, orig_month, orig_day = 2025, 12, 17
        orig_hour, orig_minute, orig_second = 8, 11, 24.999

        # Convert to GPS TOW
        week, tow = calendar_to_gps_tow(orig_year, orig_month, orig_day,
                                        orig_hour, orig_minute, orig_second)

        # Convert back to calendar
        year, month, day, hour, minute, second = gps_tow_to_calendar(tow, week)

        # Check they match
        assert year == orig_year
        assert month == orig_month
        assert day == orig_day
        assert hour == orig_hour
        assert minute == orig_minute
        assert abs(second - orig_second) < 1e-6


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
        # But wait - the reset is between prev (1.0) and meas (1.7), so prev is not ok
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


class TestFixObsTimes:
    """Test fix_obs_times function with synthetic data."""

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

    def test_fix_obs_times_no_nav_epochs(self) -> None:
        """Test that no nav epochs results in a warning and no changes."""
        nav_epochs: list[NavEpoch] = []
        reset_tR: list[float] = []

        lines = [
            "> 2025 12 17 08 11 24.9990000  0 15\n",
        ]
        original_lines = lines.copy()

        fix_obs_times(nav_epochs, reset_tR, lines)

        # Lines should be unchanged
        assert lines == original_lines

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
