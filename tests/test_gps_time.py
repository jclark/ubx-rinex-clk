"""
Unit tests for fixobstime GPS time conversion functions.
"""

try:
    import pytest
except ImportError:
    pytest = None  # type: ignore

from fixobstime import NavEpoch, RawEpoch, calendar_to_gps_tow, detect_resets, gps_tow_to_calendar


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


class TestDetectResets:
    """Test clock reset detection."""

    def test_no_resets_continuous_sequence(self) -> None:
        """Test with continuous t_R sequence - should return empty list."""
        # Create nav epochs with continuous t_R (1 second apart)
        nav_epochs = [
            NavEpoch(iTOW_ms=1000, gpsTow=1.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=1.001),
            NavEpoch(iTOW_ms=2000, gpsTow=2.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=2.001),
            NavEpoch(iTOW_ms=3000, gpsTow=3.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=3.001),
            NavEpoch(iTOW_ms=4000, gpsTow=4.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=4.001),
        ]
        raw_epochs = [
            RawEpoch(rcvTow=1.001, reset_flag=False),
            RawEpoch(rcvTow=2.001, reset_flag=False),
            RawEpoch(rcvTow=3.001, reset_flag=False),
            RawEpoch(rcvTow=4.001, reset_flag=False),
        ]

        reset_tR = detect_resets(nav_epochs, raw_epochs)
        assert reset_tR == []

    def test_reset_flag_set(self) -> None:
        """Test when RXM-RAWX reset flag is set."""
        nav_epochs = [
            NavEpoch(iTOW_ms=1000, gpsTow=1.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=1.001),
            NavEpoch(iTOW_ms=2000, gpsTow=2.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=2.001),
        ]
        raw_epochs = [
            RawEpoch(rcvTow=1.001, reset_flag=False),
            RawEpoch(rcvTow=2.001, reset_flag=True),  # Reset flag set
        ]

        reset_tR = detect_resets(nav_epochs, raw_epochs)
        assert len(reset_tR) == 1
        assert abs(reset_tR[0] - 2.001) < 0.0001

    def test_discontinuity_detected(self) -> None:
        """Test when ~1 ms discontinuity is detected in t_R."""
        # Create nav epochs with a 1 ms jump at the second epoch
        nav_epochs = [
            NavEpoch(iTOW_ms=1000, gpsTow=1.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=1.001),
            NavEpoch(iTOW_ms=2000, gpsTow=2.0, clkBias=0.002, clkDrift=0.0, prev_rcvTow=2.002),  # +1ms jump
            NavEpoch(iTOW_ms=3000, gpsTow=3.0, clkBias=0.002, clkDrift=0.0, prev_rcvTow=3.002),
        ]
        raw_epochs = [
            RawEpoch(rcvTow=1.001, reset_flag=False),
            RawEpoch(rcvTow=2.002, reset_flag=False),  # No flag, but discontinuity
            RawEpoch(rcvTow=3.002, reset_flag=False),
        ]

        reset_tR = detect_resets(nav_epochs, raw_epochs)
        assert len(reset_tR) == 1
        # Reset should be at the t_R of the second epoch (2.002)
        assert abs(reset_tR[0] - 2.002) < 0.0001

    def test_negative_discontinuity(self) -> None:
        """Test when ~-1 ms discontinuity is detected in t_R."""
        # Create nav epochs with a -1 ms jump
        nav_epochs = [
            NavEpoch(iTOW_ms=1000, gpsTow=1.0, clkBias=0.002, clkDrift=0.0, prev_rcvTow=1.002),
            NavEpoch(iTOW_ms=2000, gpsTow=2.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=2.001),  # -1ms jump
            NavEpoch(iTOW_ms=3000, gpsTow=3.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=3.001),
        ]
        raw_epochs = [
            RawEpoch(rcvTow=1.002, reset_flag=False),
            RawEpoch(rcvTow=2.001, reset_flag=False),
            RawEpoch(rcvTow=3.001, reset_flag=False),
        ]

        reset_tR = detect_resets(nav_epochs, raw_epochs)
        assert len(reset_tR) == 1
        assert abs(reset_tR[0] - 2.001) < 0.0001

    def test_both_flag_and_discontinuity(self) -> None:
        """Test when both reset flag and discontinuity occur at same time - should be single entry."""
        nav_epochs = [
            NavEpoch(iTOW_ms=1000, gpsTow=1.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=1.001),
            NavEpoch(iTOW_ms=2000, gpsTow=2.0, clkBias=0.002, clkDrift=0.0, prev_rcvTow=2.002),  # +1ms jump
        ]
        raw_epochs = [
            RawEpoch(rcvTow=1.001, reset_flag=False),
            RawEpoch(rcvTow=2.002, reset_flag=True),  # Both flag and discontinuity
        ]

        reset_tR = detect_resets(nav_epochs, raw_epochs)
        # Should only have one entry, not duplicated
        assert len(reset_tR) == 1
        assert abs(reset_tR[0] - 2.002) < 0.0001

    def test_multiple_resets(self) -> None:
        """Test with multiple resets in sequence."""
        nav_epochs = [
            NavEpoch(iTOW_ms=1000, gpsTow=1.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=1.001),
            NavEpoch(iTOW_ms=2000, gpsTow=2.0, clkBias=0.002, clkDrift=0.0, prev_rcvTow=2.002),  # +1ms
            NavEpoch(iTOW_ms=3000, gpsTow=3.0, clkBias=0.002, clkDrift=0.0, prev_rcvTow=3.002),
            NavEpoch(iTOW_ms=4000, gpsTow=4.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=4.001),  # -1ms
            NavEpoch(iTOW_ms=5000, gpsTow=5.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=5.001),
        ]
        raw_epochs = [
            RawEpoch(rcvTow=1.001, reset_flag=False),
            RawEpoch(rcvTow=2.002, reset_flag=False),
            RawEpoch(rcvTow=3.002, reset_flag=False),
            RawEpoch(rcvTow=4.001, reset_flag=False),
            RawEpoch(rcvTow=5.001, reset_flag=False),
        ]

        reset_tR = detect_resets(nav_epochs, raw_epochs)
        assert len(reset_tR) == 2
        # Should be sorted
        assert abs(reset_tR[0] - 2.002) < 0.0001
        assert abs(reset_tR[1] - 4.001) < 0.0001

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

    def test_empty_lists(self) -> None:
        """Test with empty input lists."""
        reset_tR = detect_resets([], [])
        assert reset_tR == []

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
