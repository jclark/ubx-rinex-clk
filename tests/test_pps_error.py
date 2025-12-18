"""
Unit tests for pps_error.py

Tests cover:
- parse_clk function
- Epoch time conversion to GPS week/tow
- Handling of various .clk file formats
- Data gaps and edge cases
- interpolate_t_R_at_pps function
- interpolate_ppp_offset function
"""

import io

import pytest

from fixobstime import NavEpoch
from pps_error import (
    ClkEpoch,
    compute_pps_errors,
    interpolate_ppp_offset,
    interpolate_t_R_at_pps,
    parse_clk,
)


class TestParseClk:
    """Test parse_clk function."""

    def test_parse_basic_clk_file(self):
        """Test parsing a basic .clk file with header and data."""
        clk_data = """\
     3.00           CLOCK DATA          GR                  RINEX VERSION / TYPE
SPARK 5.14.0        CSRS-PPP            20251218 040434 UTC PGM / RUN BY / DATE
   GPS                                                      TIME SYSTEM ID
     1    AR                                                # / TYPES OF DATA
EMR  Natural Resources Canada                               ANALYSIS CENTER
G SPARK             igs20_2388_nrcan.atx                    SYS / PCVS APPLIED
R SPARK             igs20_2388_nrcan.atx                    SYS / PCVS APPLIED
   1      IGb20                                             # OF SOLN STA / TRF
F9T0                     -1144697961  6090335424  1504171305SOLN STA NAME / NUM
                                                            END OF HEADER
AR F9T0 2025 12 17 08 14 07.008000  2    8.423285200789e-03  8.506691955388e-10
AR F9T0 2025 12 17 08 14 08.008000  2    8.423542168538e-03  8.466892878378e-10
AR F9T0 2025 12 17 08 14 09.008000  2    8.423799218339e-03  8.476472938128e-10
"""
        stream = io.StringIO(clk_data)
        epochs = parse_clk(stream)

        assert len(epochs) == 3

        # Check first epoch
        assert epochs[0].week > 2000  # GPS week for 2025 should be > 2000
        assert isinstance(epochs[0].t_R, float)
        assert abs(epochs[0].delta_ppp - 8.423285200789e-03) < 1e-12
        assert abs(epochs[0].sigma - 8.506691955388e-10) < 1e-20

        # Check second epoch
        assert abs(epochs[1].delta_ppp - 8.423542168538e-03) < 1e-12

        # Check third epoch
        assert abs(epochs[2].delta_ppp - 8.423799218339e-03) < 1e-12

    def test_parse_negative_clock_offset(self):
        """Test parsing .clk file with negative clock offsets (M8T case)."""
        clk_data = """\
     3.00           CLOCK DATA          GR                  RINEX VERSION / TYPE
                                                            END OF HEADER
AR M8T0 2025 12 17 08 11 47.999000  2   -5.632779588654e-04  3.341122498495e-07
AR M8T0 2025 12 17 08 11 48.999000  2   -5.634019260877e-04  2.308710453134e-07
"""
        stream = io.StringIO(clk_data)
        epochs = parse_clk(stream)

        assert len(epochs) == 2
        assert epochs[0].delta_ppp < 0
        assert abs(epochs[0].delta_ppp - (-5.632779588654e-04)) < 1e-15
        assert abs(epochs[1].delta_ppp - (-5.634019260877e-04)) < 1e-15

    def test_parse_sorted_by_time(self):
        """Test that epochs are sorted by time."""
        clk_data = """\
     3.00           CLOCK DATA          GR                  RINEX VERSION / TYPE
                                                            END OF HEADER
AR F9T0 2025 12 17 08 14 09.008000  2    8.423799218339e-03  8.476472938128e-10
AR F9T0 2025 12 17 08 14 07.008000  2    8.423285200789e-03  8.506691955388e-10
AR F9T0 2025 12 17 08 14 08.008000  2    8.423542168538e-03  8.466892878378e-10
"""
        stream = io.StringIO(clk_data)
        epochs = parse_clk(stream)

        assert len(epochs) == 3
        # Verify sorted order
        assert epochs[0].t_R < epochs[1].t_R
        assert epochs[1].t_R < epochs[2].t_R

    def test_parse_epoch_time_conversion(self):
        """Test correct conversion of epoch times to GPS week/tow."""
        clk_data = """\
     3.00           CLOCK DATA          GR                  RINEX VERSION / TYPE
                                                            END OF HEADER
AR F9T0 2025 12 17 08 14 07.008000  2    8.423285200789e-03  8.506691955388e-10
"""
        stream = io.StringIO(clk_data)
        epochs = parse_clk(stream)

        assert len(epochs) == 1
        epoch = epochs[0]

        # 2025-12-17 is a Wednesday
        # GPS week starts on Sunday, so we need to account for 3 days offset
        # Calculate expected TOW for Wednesday 08:14:07.008000
        # 3 days (Sun-Wed) + 8:14:07.008
        expected_tow = 3 * 86400 + 8 * 3600 + 14 * 60 + 7.008000
        assert abs(epoch.t_R - expected_tow) < 1e-6

        # GPS week for 2025-12-17 should be around 2396-2397
        # Let's just verify it's reasonable
        assert 2390 < epoch.week < 2400

    def test_parse_empty_file(self):
        """Test parsing empty .clk file."""
        clk_data = """\
     3.00           CLOCK DATA          GR                  RINEX VERSION / TYPE
                                                            END OF HEADER
"""
        stream = io.StringIO(clk_data)
        epochs = parse_clk(stream)

        assert len(epochs) == 0

    def test_parse_skip_malformed_lines(self):
        """Test that malformed lines are skipped."""
        clk_data = """\
     3.00           CLOCK DATA          GR                  RINEX VERSION / TYPE
                                                            END OF HEADER
AR F9T0 2025 12 17 08 14 07.008000  2    8.423285200789e-03  8.506691955388e-10
This is a malformed line
AR F9T0 2025 12 17 08 14 08.008000  2    8.423542168538e-03  8.466892878378e-10
AR F9T0 MALFORMED DATE TIME 2 1.0 1.0
AR F9T0 2025 12 17 08 14 09.008000  2    8.423799218339e-03  8.476472938128e-10
"""
        stream = io.StringIO(clk_data)
        epochs = parse_clk(stream)

        # Should skip malformed lines and parse the 3 good ones
        assert len(epochs) == 3

    def test_parse_data_gap(self):
        """Test parsing file with data gaps."""
        clk_data = """\
     3.00           CLOCK DATA          GR                  RINEX VERSION / TYPE
                                                            END OF HEADER
AR F9T0 2025 12 17 08 14 07.008000  2    8.423285200789e-03  8.506691955388e-10
AR F9T0 2025 12 17 08 14 08.008000  2    8.423542168538e-03  8.466892878378e-10
AR F9T0 2025 12 17 08 15 30.008000  2    9.123799218339e-03  8.476472938128e-10
"""
        stream = io.StringIO(clk_data)
        epochs = parse_clk(stream)

        assert len(epochs) == 3
        # Check that gap is preserved in the data
        time_diff_1_2 = epochs[1].t_R - epochs[0].t_R
        time_diff_2_3 = epochs[2].t_R - epochs[1].t_R

        assert abs(time_diff_1_2 - 1.0) < 1e-6  # 1 second
        assert abs(time_diff_2_3 - 82.0) < 1e-6  # Large gap: 1m22s

    def test_parse_fractional_seconds(self):
        """Test parsing epoch times with high-precision fractional seconds."""
        clk_data = """\
     3.00           CLOCK DATA          GR                  RINEX VERSION / TYPE
                                                            END OF HEADER
AR F9T0 2025 12 17 08 14 07.008000  2    8.423285200789e-03  8.506691955388e-10
AR F9T0 2025 12 17 08 14 07.999000  2    8.423542168538e-03  8.466892878378e-10
AR M8T0 2025 12 17 08 14 07.999999  2   -5.632779588654e-04  3.341122498495e-07
"""
        stream = io.StringIO(clk_data)
        epochs = parse_clk(stream)

        assert len(epochs) == 3

        # Check that fractional seconds are preserved
        # All on 2025-12-17 Wednesday, need to add 3 days offset
        base_tow = 3 * 86400 + 8 * 3600 + 14 * 60 + 7.0
        expected_tow_1 = base_tow + 0.008000
        expected_tow_2 = base_tow + 0.999000
        expected_tow_3 = base_tow + 0.999999

        assert abs(epochs[0].t_R - expected_tow_1) < 1e-6
        assert abs(epochs[1].t_R - expected_tow_2) < 1e-6
        assert abs(epochs[2].t_R - expected_tow_3) < 1e-6

    def test_parse_station_name_preserved(self):
        """Test that different station names are handled correctly."""
        clk_data = """\
     3.00           CLOCK DATA          GR                  RINEX VERSION / TYPE
                                                            END OF HEADER
AR F9T0 2025 12 17 08 14 07.008000  2    8.423285200789e-03  8.506691955388e-10
AR M8T0 2025 12 17 08 14 08.008000  2   -5.632779588654e-04  3.341122498495e-07
AR XYZQ 2025 12 17 08 14 09.008000  2    1.234567890123e-05  1.111111111111e-11
"""
        stream = io.StringIO(clk_data)
        epochs = parse_clk(stream)

        # All three epochs should be parsed regardless of station name
        assert len(epochs) == 3

    def test_parse_missing_sigma(self):
        """Test parsing line without sigma value."""
        clk_data = """\
     3.00           CLOCK DATA          GR                  RINEX VERSION / TYPE
                                                            END OF HEADER
AR F9T0 2025 12 17 08 14 07.008000  2    8.423285200789e-03
"""
        stream = io.StringIO(clk_data)
        epochs = parse_clk(stream)

        assert len(epochs) == 1
        assert epochs[0].sigma == 0.0

    def test_parse_week_consistency(self):
        """Test that all epochs from same day have same GPS week."""
        clk_data = """\
     3.00           CLOCK DATA          GR                  RINEX VERSION / TYPE
                                                            END OF HEADER
AR F9T0 2025 12 17 08 14 07.008000  2    8.423285200789e-03  8.506691955388e-10
AR F9T0 2025 12 17 12 30 00.000000  2    8.500000000000e-03  8.000000000000e-10
AR F9T0 2025 12 17 23 59 59.999999  2    8.600000000000e-03  9.000000000000e-10
"""
        stream = io.StringIO(clk_data)
        epochs = parse_clk(stream)

        assert len(epochs) == 3
        # All should have same GPS week
        assert epochs[0].week == epochs[1].week
        assert epochs[1].week == epochs[2].week

    def test_parse_week_rollover(self):
        """Test parsing across GPS week boundary (Saturday->Sunday)."""
        # Saturday 2025-12-20 23:59:59 and Sunday 2025-12-21 00:00:00
        clk_data = """\
     3.00           CLOCK DATA          GR                  RINEX VERSION / TYPE
                                                            END OF HEADER
AR F9T0 2025 12 20 23 59 59.999000  2    8.423285200789e-03  8.506691955388e-10
AR F9T0 2025 12 21 00 00 00.000000  2    8.423542168538e-03  8.466892878378e-10
"""
        stream = io.StringIO(clk_data)
        epochs = parse_clk(stream)

        assert len(epochs) == 2
        # Second epoch should be in next GPS week
        assert epochs[1].week == epochs[0].week + 1
        # Second epoch TOW should be near zero
        assert epochs[1].t_R < 1.0

    def test_parse_actual_file_sample(self):
        """Test with actual file content sample."""
        # Use actual content from f9t.20251217.ur.clk
        clk_data = """\
     3.00           CLOCK DATA          GR                  RINEX VERSION / TYPE
SPARK 5.14.0        CSRS-PPP            20251218 040434 UTC PGM / RUN BY / DATE
   GPS                                                      TIME SYSTEM ID
     1    AR                                                # / TYPES OF DATA
EMR  Natural Resources Canada                               ANALYSIS CENTER
G SPARK             igs20_2388_nrcan.atx                    SYS / PCVS APPLIED
R SPARK             igs20_2388_nrcan.atx                    SYS / PCVS APPLIED
   1      IGb20                                             # OF SOLN STA / TRF
F9T0                     -1144697961  6090335424  1504171305SOLN STA NAME / NUM
                                                            END OF HEADER
AR F9T0 2025 12 17 08 14 07.008000  2    8.423285200789e-03  8.506691955388e-10
AR F9T0 2025 12 17 08 14 08.008000  2    8.423542168538e-03  8.466892878378e-10
AR F9T0 2025 12 17 08 14 09.008000  2    8.423799218339e-03  8.476472938128e-10
AR F9T0 2025 12 17 08 14 10.008000  2    8.424056030669e-03  8.484858730376e-10
AR F9T0 2025 12 17 08 14 11.008000  2    8.424312799455e-03  8.491899577500e-10
"""
        stream = io.StringIO(clk_data)
        epochs = parse_clk(stream)

        assert len(epochs) == 5

        # Verify sequential 1-second spacing
        for i in range(len(epochs) - 1):
            time_diff = epochs[i + 1].t_R - epochs[i].t_R
            assert abs(time_diff - 1.0) < 1e-6

        # Verify clock offset increases monotonically (for F9T)
        for i in range(len(epochs) - 1):
            assert epochs[i + 1].delta_ppp > epochs[i].delta_ppp


class TestInterpolateTRAtPps:
    """Test interpolate_t_R_at_pps function."""

    def test_normal_interpolation(self):
        """Test normal interpolation between two nav samples."""
        # Create nav epochs with known gpsTow and clkBias values
        # At gpsTow=100, clkBias=0.001, so t_R=100.001
        # At gpsTow=101, clkBias=0.002, so t_R=101.002
        nav_epochs = [
            NavEpoch(iTOW_ms=100000, gpsTow=100.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=100.0),
            NavEpoch(iTOW_ms=101000, gpsTow=101.0, clkBias=0.002, clkDrift=0.0, prev_rcvTow=101.0),
        ]
        reset_tR = []

        # Interpolate at gpsTow=100.5 (midpoint)
        # Expected t_R = 100.001 + (101.002 - 100.001) * 0.5 = 100.001 + 0.5005 = 100.5015
        t_R = interpolate_t_R_at_pps(100.5, nav_epochs, reset_tR)
        assert abs(t_R - 100.5015) < 1e-9

    def test_interpolation_at_quarter_point(self):
        """Test interpolation at a non-midpoint location."""
        nav_epochs = [
            NavEpoch(iTOW_ms=100000, gpsTow=100.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=100.0),
            NavEpoch(iTOW_ms=101000, gpsTow=101.0, clkBias=0.002, clkDrift=0.0, prev_rcvTow=101.0),
        ]
        reset_tR = []

        # Interpolate at gpsTow=100.25 (quarter point)
        # Expected t_R = 100.001 + (101.002 - 100.001) * 0.25 = 100.001 + 0.25025 = 100.25125
        t_R = interpolate_t_R_at_pps(100.25, nav_epochs, reset_tR)
        assert abs(t_R - 100.25125) < 1e-9

    def test_interpolation_at_exact_epoch(self):
        """Test interpolation when gpsTow_target exactly matches an epoch."""
        nav_epochs = [
            NavEpoch(iTOW_ms=100000, gpsTow=100.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=100.0),
            NavEpoch(iTOW_ms=101000, gpsTow=101.0, clkBias=0.002, clkDrift=0.0, prev_rcvTow=101.0),
        ]
        reset_tR = []

        # Interpolate at gpsTow=100.0 (exact match)
        # Expected t_R = 100.001 (t_R of first epoch)
        t_R = interpolate_t_R_at_pps(100.0, nav_epochs, reset_tR)
        assert abs(t_R - 100.001) < 1e-9

    def test_reject_when_spanning_reset(self):
        """Test that interpolation is rejected when bracketing t_R values span a reset."""
        # t_R values: 100.001 and 101.002
        nav_epochs = [
            NavEpoch(iTOW_ms=100000, gpsTow=100.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=100.0),
            NavEpoch(iTOW_ms=101000, gpsTow=101.0, clkBias=0.002, clkDrift=0.0, prev_rcvTow=101.0),
        ]
        # Reset at t_R=100.5 (between 100.001 and 101.002)
        reset_tR = [100.5]

        # Should raise ValueError when trying to interpolate
        with pytest.raises(ValueError, match="span a reset"):
            interpolate_t_R_at_pps(100.5, nav_epochs, reset_tR)

    def test_reject_when_outside_data_range_below(self):
        """Test that interpolation is rejected when gpsTow is below nav data range."""
        nav_epochs = [
            NavEpoch(iTOW_ms=100000, gpsTow=100.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=100.0),
            NavEpoch(iTOW_ms=101000, gpsTow=101.0, clkBias=0.002, clkDrift=0.0, prev_rcvTow=101.0),
        ]
        reset_tR = []

        # Should raise ValueError when gpsTow is below range
        with pytest.raises(ValueError, match="outside nav data range"):
            interpolate_t_R_at_pps(99.0, nav_epochs, reset_tR)

    def test_reject_when_outside_data_range_above(self):
        """Test that interpolation is rejected when gpsTow is above nav data range."""
        nav_epochs = [
            NavEpoch(iTOW_ms=100000, gpsTow=100.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=100.0),
            NavEpoch(iTOW_ms=101000, gpsTow=101.0, clkBias=0.002, clkDrift=0.0, prev_rcvTow=101.0),
        ]
        reset_tR = []

        # Should raise ValueError when gpsTow is above range
        with pytest.raises(ValueError, match="outside nav data range"):
            interpolate_t_R_at_pps(102.0, nav_epochs, reset_tR)

    def test_multiple_nav_epochs(self):
        """Test interpolation with multiple nav epochs."""
        nav_epochs = [
            NavEpoch(iTOW_ms=100000, gpsTow=100.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=100.0),
            NavEpoch(iTOW_ms=101000, gpsTow=101.0, clkBias=0.002, clkDrift=0.0, prev_rcvTow=101.0),
            NavEpoch(iTOW_ms=102000, gpsTow=102.0, clkBias=0.003, clkDrift=0.0, prev_rcvTow=102.0),
            NavEpoch(iTOW_ms=103000, gpsTow=103.0, clkBias=0.004, clkDrift=0.0, prev_rcvTow=103.0),
        ]
        reset_tR = []

        # Interpolate at gpsTow=101.5 (between second and third epochs)
        # t_R at 101.0 = 101.002, t_R at 102.0 = 102.003
        # Expected t_R = 101.002 + (102.003 - 101.002) * 0.5 = 101.002 + 0.5005 = 101.5025
        t_R = interpolate_t_R_at_pps(101.5, nav_epochs, reset_tR)
        assert abs(t_R - 101.5025) < 1e-9

    def test_reset_at_boundary_not_spanning(self):
        """Test that reset exactly at bracketing endpoints is not considered spanning."""
        nav_epochs = [
            NavEpoch(iTOW_ms=100000, gpsTow=100.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=100.0),
            NavEpoch(iTOW_ms=101000, gpsTow=101.0, clkBias=0.002, clkDrift=0.0, prev_rcvTow=101.0),
        ]
        # Reset exactly at t_R=100.001 (first endpoint) - should not span
        reset_tR = [100.001]

        # Should succeed because reset is at boundary, not strictly between
        t_R = interpolate_t_R_at_pps(100.5, nav_epochs, reset_tR)
        assert abs(t_R - 100.5015) < 1e-9

    def test_multiple_resets_one_spanning(self):
        """Test with multiple resets, one of which spans the bracket."""
        nav_epochs = [
            NavEpoch(iTOW_ms=100000, gpsTow=100.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=100.0),
            NavEpoch(iTOW_ms=101000, gpsTow=101.0, clkBias=0.002, clkDrift=0.0, prev_rcvTow=101.0),
        ]
        # Multiple resets: one outside, one spanning, one at boundary
        reset_tR = [99.0, 100.5, 102.0]

        # Should raise ValueError because 100.5 spans the bracket
        with pytest.raises(ValueError, match="span a reset"):
            interpolate_t_R_at_pps(100.5, nav_epochs, reset_tR)


class TestInterpolatePppOffset:
    """Test interpolate_ppp_offset function."""

    def test_normal_interpolation(self):
        """Test normal interpolation between two samples."""
        # Create clk epochs with known t_R and delta_ppp values
        clk_epochs = [
            ClkEpoch(t_R=100.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=101.0, week=2396, delta_ppp=0.009, sigma=1e-9),
        ]
        reset_tR = []

        # Interpolate at t_R=100.5 (midpoint)
        # Expected delta_ppp = 0.008 + (0.009 - 0.008) * 0.5 = 0.0085
        delta_ppp = interpolate_ppp_offset(100.5, clk_epochs, reset_tR)
        assert abs(delta_ppp - 0.0085) < 1e-9

    def test_interpolation_at_quarter_point(self):
        """Test interpolation at a non-midpoint location."""
        clk_epochs = [
            ClkEpoch(t_R=100.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=101.0, week=2396, delta_ppp=0.009, sigma=1e-9),
        ]
        reset_tR = []

        # Interpolate at t_R=100.25 (quarter point)
        # Expected delta_ppp = 0.008 + (0.009 - 0.008) * 0.25 = 0.00825
        delta_ppp = interpolate_ppp_offset(100.25, clk_epochs, reset_tR)
        assert abs(delta_ppp - 0.00825) < 1e-9

    def test_interpolation_at_exact_epoch(self):
        """Test interpolation when t_R exactly matches an epoch."""
        clk_epochs = [
            ClkEpoch(t_R=100.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=101.0, week=2396, delta_ppp=0.009, sigma=1e-9),
        ]
        reset_tR = []

        # Interpolate at t_R=100.0 (exact match)
        delta_ppp = interpolate_ppp_offset(100.0, clk_epochs, reset_tR)
        assert abs(delta_ppp - 0.008) < 1e-12

        # Interpolate at t_R=101.0 (exact match at second epoch)
        delta_ppp = interpolate_ppp_offset(101.0, clk_epochs, reset_tR)
        assert abs(delta_ppp - 0.009) < 1e-12

    def test_reject_when_outside_data_range_below(self):
        """Test that interpolation is rejected when t_R is below data range."""
        clk_epochs = [
            ClkEpoch(t_R=100.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=101.0, week=2396, delta_ppp=0.009, sigma=1e-9),
        ]
        reset_tR = []

        # Should raise ValueError when t_R is below range
        with pytest.raises(ValueError, match="outside .clk data range"):
            interpolate_ppp_offset(99.0, clk_epochs, reset_tR)

    def test_reject_when_outside_data_range_above(self):
        """Test that interpolation is rejected when t_R is above data range."""
        clk_epochs = [
            ClkEpoch(t_R=100.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=101.0, week=2396, delta_ppp=0.009, sigma=1e-9),
        ]
        reset_tR = []

        # Should raise ValueError when t_R is above range
        with pytest.raises(ValueError, match="outside .clk data range"):
            interpolate_ppp_offset(102.0, clk_epochs, reset_tR)

    def test_reject_when_reset_between_epochs(self):
        """Test that interpolation is rejected when a reset lies between bracketing epochs."""
        clk_epochs = [
            ClkEpoch(t_R=100.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=101.0, week=2396, delta_ppp=0.009, sigma=1e-9),
        ]
        # Reset at t_R=100.5 (strictly between 100.0 and 101.0)
        reset_tR = [100.5]

        # Should raise ValueError when trying to interpolate
        with pytest.raises(ValueError, match="lies between bracketing .clk epochs"):
            interpolate_ppp_offset(100.5, clk_epochs, reset_tR)

    def test_reset_at_boundary_not_between(self):
        """Test that reset exactly at bracketing endpoints is not considered between."""
        clk_epochs = [
            ClkEpoch(t_R=100.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=101.0, week=2396, delta_ppp=0.009, sigma=1e-9),
        ]
        # Reset exactly at t_R=100.0 (first endpoint) - should not be "between"
        reset_tR = [100.0]

        # Should succeed because reset is at boundary, not strictly between
        delta_ppp = interpolate_ppp_offset(100.5, clk_epochs, reset_tR)
        assert abs(delta_ppp - 0.0085) < 1e-9

    def test_multiple_clk_epochs(self):
        """Test interpolation with multiple clk epochs."""
        clk_epochs = [
            ClkEpoch(t_R=100.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=101.0, week=2396, delta_ppp=0.009, sigma=1e-9),
            ClkEpoch(t_R=102.0, week=2396, delta_ppp=0.010, sigma=1e-9),
            ClkEpoch(t_R=103.0, week=2396, delta_ppp=0.011, sigma=1e-9),
        ]
        reset_tR = []

        # Interpolate at t_R=101.5 (between second and third epochs)
        # Expected delta_ppp = 0.009 + (0.010 - 0.009) * 0.5 = 0.0095
        delta_ppp = interpolate_ppp_offset(101.5, clk_epochs, reset_tR)
        assert abs(delta_ppp - 0.0095) < 1e-9

    def test_negative_delta_ppp(self):
        """Test interpolation with negative delta_ppp values (M8T case)."""
        clk_epochs = [
            ClkEpoch(t_R=100.0, week=2396, delta_ppp=-0.0005, sigma=1e-9),
            ClkEpoch(t_R=101.0, week=2396, delta_ppp=-0.0006, sigma=1e-9),
        ]
        reset_tR = []

        # Interpolate at t_R=100.5 (midpoint)
        # Expected delta_ppp = -0.0005 + (-0.0006 - (-0.0005)) * 0.5 = -0.00055
        delta_ppp = interpolate_ppp_offset(100.5, clk_epochs, reset_tR)
        assert abs(delta_ppp - (-0.00055)) < 1e-9

    def test_multiple_resets_one_between(self):
        """Test with multiple resets, one of which is between the bracket."""
        clk_epochs = [
            ClkEpoch(t_R=100.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=101.0, week=2396, delta_ppp=0.009, sigma=1e-9),
        ]
        # Multiple resets: one outside, one between, one at boundary
        reset_tR = [99.0, 100.5, 102.0]

        # Should raise ValueError because 100.5 is between the bracket
        with pytest.raises(ValueError, match="lies between bracketing .clk epochs"):
            interpolate_ppp_offset(100.5, clk_epochs, reset_tR)

    def test_interpolation_with_data_gap(self):
        """Test interpolation when there's a gap in the data (but not spanning the target)."""
        clk_epochs = [
            ClkEpoch(t_R=100.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=101.0, week=2396, delta_ppp=0.009, sigma=1e-9),
            # Large gap here
            ClkEpoch(t_R=200.0, week=2396, delta_ppp=0.010, sigma=1e-9),
            ClkEpoch(t_R=201.0, week=2396, delta_ppp=0.011, sigma=1e-9),
        ]
        reset_tR = []

        # Interpolate at t_R=100.5 (in first segment, before the gap)
        delta_ppp = interpolate_ppp_offset(100.5, clk_epochs, reset_tR)
        assert abs(delta_ppp - 0.0085) < 1e-9

        # Interpolate at t_R=200.5 (in second segment, after the gap)
        delta_ppp = interpolate_ppp_offset(200.5, clk_epochs, reset_tR)
        assert abs(delta_ppp - 0.0105) < 1e-9

        # t_R in the gap will find bracketing epochs (101.0 and 200.0)
        # and linearly interpolate across the gap
        # This is mathematically valid but may not be desired in practice
        # Expected delta_ppp = 0.009 + (0.010 - 0.009) * (150.0 - 101.0) / (200.0 - 101.0)
        #                    = 0.009 + 0.001 * 49.0 / 99.0
        #                    = 0.009 + 0.000494949...
        delta_ppp = interpolate_ppp_offset(150.0, clk_epochs, reset_tR)
        expected = 0.009 + 0.001 * (150.0 - 101.0) / (200.0 - 101.0)
        assert abs(delta_ppp - expected) < 1e-9


class TestComputePpsErrors:
    """Test compute_pps_errors function."""

    def test_basic_computation(self):
        """Test basic PPS error computation with synthetic data."""
        # Create synthetic nav epochs
        # t_R = gpsTow + clkBias
        nav_epochs = [
            NavEpoch(iTOW_ms=99500, gpsTow=99.5, clkBias=0.0005, clkDrift=0.0, prev_rcvTow=99.5),
            # t_R = 99.5005
            NavEpoch(iTOW_ms=100500, gpsTow=100.5, clkBias=0.0015, clkDrift=0.0, prev_rcvTow=100.5),
            # t_R = 100.5015
            NavEpoch(iTOW_ms=101500, gpsTow=101.5, clkBias=0.0025, clkDrift=0.0, prev_rcvTow=101.5),
            # t_R = 101.5025
            NavEpoch(iTOW_ms=102500, gpsTow=102.5, clkBias=0.0035, clkDrift=0.0, prev_rcvTow=102.5),
            # t_R = 102.5035
        ]

        # Create synthetic clk epochs with known δ_PPP
        # δ_PPP = 0.008 for all epochs (constant offset)
        clk_epochs = [
            ClkEpoch(t_R=99.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=100.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=101.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=102.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=103.0, week=2396, delta_ppp=0.008, sigma=1e-9),
        ]

        reset_tR = []

        errors = compute_pps_errors(nav_epochs, clk_epochs, reset_tR)

        # We expect PPS epochs at N=100, 101, 102
        assert len(errors) == 3

        # At N=100:
        # - Interpolate t_R at gpsTow=100.0
        # - Between (gpsTow=99.5, t_R=99.5005) and (gpsTow=100.5, t_R=100.5015)
        # - t_R(100) = 99.5005 + (100.5015 - 99.5005) * (100.0 - 99.5) / (100.5 - 99.5)
        # - t_R(100) = 99.5005 + 1.001 * 0.5 = 100.001
        # - δ_PPP at t_R=100.001 is 0.008 (constant)
        # - error = 100.001 - 0.008 - 100 = -0.007
        expected_error_100 = 100.001 - 0.008 - 100.0
        assert abs(errors[0] - expected_error_100) < 1e-9

        # At N=101:
        # - Between (gpsTow=100.5, t_R=100.5015) and (gpsTow=101.5, t_R=101.5025)
        # - t_R(101) = 100.5015 + (101.5025 - 100.5015) * 0.5 = 101.002
        # - error = 101.002 - 0.008 - 101 = -0.006
        expected_error_101 = 101.002 - 0.008 - 101.0
        assert abs(errors[1] - expected_error_101) < 1e-9

        # At N=102:
        # - Between (gpsTow=101.5, t_R=101.5025) and (gpsTow=102.5, t_R=102.5035)
        # - t_R(102) = 101.5025 + (102.5035 - 101.5025) * 0.5 = 102.003
        # - error = 102.003 - 0.008 - 102 = -0.005
        expected_error_102 = 102.003 - 0.008 - 102.0
        assert abs(errors[2] - expected_error_102) < 1e-9

    def test_error_formula_verification(self):
        """Test that error = t_R(PPS) - δ_PPP - N."""
        # Simplified test with exact values
        # Nav epochs need to bracket the target integer seconds
        nav_epochs = [
            NavEpoch(iTOW_ms=98500, gpsTow=98.5, clkBias=0.001, clkDrift=0.0, prev_rcvTow=98.5),
            # t_R = 98.501
            NavEpoch(iTOW_ms=99500, gpsTow=99.5, clkBias=0.001, clkDrift=0.0, prev_rcvTow=99.5),
            # t_R = 99.501
            NavEpoch(iTOW_ms=100500, gpsTow=100.5, clkBias=0.001, clkDrift=0.0, prev_rcvTow=100.5),
            # t_R = 100.501
        ]

        clk_epochs = [
            ClkEpoch(t_R=98.0, week=2396, delta_ppp=0.005, sigma=1e-9),
            ClkEpoch(t_R=100.0, week=2396, delta_ppp=0.005, sigma=1e-9),
            ClkEpoch(t_R=101.0, week=2396, delta_ppp=0.005, sigma=1e-9),
        ]

        reset_tR = []

        errors = compute_pps_errors(nav_epochs, clk_epochs, reset_tR)

        # Should have errors at N=99, 100 (bracketed by nav epochs)
        assert len(errors) == 2

        # At N=99:
        # t_R(99) = 98.501 + (99.501 - 98.501) * (99.0 - 98.5) / (99.5 - 98.5)
        #         = 98.501 + 1.0 * 0.5 = 99.001
        # δ_PPP(99.001) ≈ 0.005 (constant across the range)
        # error = 99.001 - 0.005 - 99 = -0.004
        assert abs(errors[0] - (-0.004)) < 1e-9

        # At N=100:
        # t_R(100) = 99.501 + (100.501 - 99.501) * (100.0 - 99.5) / (100.5 - 99.5)
        #          = 99.501 + 1.0 * 0.5 = 100.001
        # δ_PPP(100.001) ≈ 0.005
        # error = 100.001 - 0.005 - 100 = -0.004
        assert abs(errors[1] - (-0.004)) < 1e-9

    def test_skip_pps_near_reset(self):
        """Test that PPS epochs near resets are skipped."""
        nav_epochs = [
            NavEpoch(iTOW_ms=99000, gpsTow=99.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=99.0),
            NavEpoch(iTOW_ms=100000, gpsTow=100.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=100.0),
            # Reset happens around here (at t_R=100.5)
            NavEpoch(iTOW_ms=101000, gpsTow=101.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=101.0),
            NavEpoch(iTOW_ms=102000, gpsTow=102.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=102.0),
        ]

        clk_epochs = [
            ClkEpoch(t_R=99.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=100.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=101.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=102.0, week=2396, delta_ppp=0.008, sigma=1e-9),
        ]

        # Reset at t_R=100.5
        reset_tR = [100.5]

        errors = compute_pps_errors(nav_epochs, clk_epochs, reset_tR)

        # N=100 should be skipped because interpolating t_R at gpsTow=100
        # requires bracketing epochs that span the reset at t_R=100.5
        # N=101 should also be affected
        # Only epochs far from the reset should be included
        assert len(errors) < 3  # Some epochs skipped due to reset

    def test_empty_nav_epochs(self):
        """Test handling of empty nav epochs."""
        nav_epochs = []
        clk_epochs = [
            ClkEpoch(t_R=100.0, week=2396, delta_ppp=0.008, sigma=1e-9),
        ]
        reset_tR = []

        errors = compute_pps_errors(nav_epochs, clk_epochs, reset_tR)
        assert len(errors) == 0

    def test_empty_clk_epochs(self):
        """Test handling of empty clk epochs."""
        nav_epochs = [
            NavEpoch(iTOW_ms=100000, gpsTow=100.0, clkBias=0.001, clkDrift=0.0, prev_rcvTow=100.0),
        ]
        clk_epochs = []
        reset_tR = []

        errors = compute_pps_errors(nav_epochs, clk_epochs, reset_tR)
        assert len(errors) == 0

    def test_data_range_boundaries(self):
        """Test handling of data range boundaries."""
        # Nav data from 100.5 to 102.5
        nav_epochs = [
            NavEpoch(iTOW_ms=100500, gpsTow=100.5, clkBias=0.001, clkDrift=0.0, prev_rcvTow=100.5),
            NavEpoch(iTOW_ms=101500, gpsTow=101.5, clkBias=0.002, clkDrift=0.0, prev_rcvTow=101.5),
            NavEpoch(iTOW_ms=102500, gpsTow=102.5, clkBias=0.003, clkDrift=0.0, prev_rcvTow=102.5),
        ]

        # CLK data from 100.0 to 103.0
        clk_epochs = [
            ClkEpoch(t_R=100.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=101.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=102.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=103.0, week=2396, delta_ppp=0.008, sigma=1e-9),
        ]

        reset_tR = []

        errors = compute_pps_errors(nav_epochs, clk_epochs, reset_tR)

        # N_start = ceil(100.5) = 101
        # N_end = floor(102.5) = 102
        # Should have errors at N=101, 102
        assert len(errors) == 2

    def test_clk_data_limited_range(self):
        """Test when clk data has more limited range than nav data."""
        # Nav data from 99.5 to 103.5
        nav_epochs = [
            NavEpoch(iTOW_ms=99500, gpsTow=99.5, clkBias=0.001, clkDrift=0.0, prev_rcvTow=99.5),
            NavEpoch(iTOW_ms=100500, gpsTow=100.5, clkBias=0.001, clkDrift=0.0, prev_rcvTow=100.5),
            NavEpoch(iTOW_ms=101500, gpsTow=101.5, clkBias=0.001, clkDrift=0.0, prev_rcvTow=101.5),
            NavEpoch(iTOW_ms=102500, gpsTow=102.5, clkBias=0.001, clkDrift=0.0, prev_rcvTow=102.5),
            NavEpoch(iTOW_ms=103500, gpsTow=103.5, clkBias=0.001, clkDrift=0.0, prev_rcvTow=103.5),
        ]

        # CLK data only from 101.0 to 103.5 (limited range)
        clk_epochs = [
            ClkEpoch(t_R=101.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=102.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=103.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=104.0, week=2396, delta_ppp=0.008, sigma=1e-9),
        ]

        reset_tR = []

        errors = compute_pps_errors(nav_epochs, clk_epochs, reset_tR)

        # N_start = ceil(99.5) = 100
        # N_end = floor(103.5) = 103
        # But only N=101, 102, 103 have t_R(PPS) within clk range
        # N=100: t_R(PPS) ≈ 100.001, outside [101.0, 104.0] - skipped
        # N=101: t_R(PPS) ≈ 101.001, within [101.0, 104.0] - included
        # N=102: t_R(PPS) ≈ 102.001, within [101.0, 104.0] - included
        # N=103: t_R(PPS) ≈ 103.001, within [101.0, 104.0] - included
        assert len(errors) == 3

    def test_negative_delta_ppp(self):
        """Test PPS error computation with negative δ_PPP (M8T case)."""
        nav_epochs = [
            NavEpoch(iTOW_ms=99500, gpsTow=99.5, clkBias=-0.0005, clkDrift=0.0, prev_rcvTow=99.5),
            NavEpoch(iTOW_ms=100500, gpsTow=100.5, clkBias=-0.0005, clkDrift=0.0, prev_rcvTow=100.5),
        ]

        # Negative δ_PPP means receiver is behind true GPS time
        clk_epochs = [
            ClkEpoch(t_R=99.0, week=2396, delta_ppp=-0.0006, sigma=1e-9),
            ClkEpoch(t_R=101.0, week=2396, delta_ppp=-0.0006, sigma=1e-9),
        ]

        reset_tR = []

        errors = compute_pps_errors(nav_epochs, clk_epochs, reset_tR)

        # Should have error at N=100
        assert len(errors) == 1

        # At N=100:
        # t_R(100) = 99.4995 + (100.4995 - 99.4995) * 0.5 = 99.9995
        # δ_PPP(99.9995) = -0.0006
        # error = 99.9995 - (-0.0006) - 100 = 99.9995 + 0.0006 - 100 = 0.0001
        expected_error = 99.9995 + 0.0006 - 100.0
        assert abs(errors[0] - expected_error) < 1e-9

    def test_varying_delta_ppp(self):
        """Test with varying δ_PPP values (clock drift)."""
        nav_epochs = [
            NavEpoch(iTOW_ms=99500, gpsTow=99.5, clkBias=0.001, clkDrift=0.0, prev_rcvTow=99.5),
            NavEpoch(iTOW_ms=100500, gpsTow=100.5, clkBias=0.001, clkDrift=0.0, prev_rcvTow=100.5),
            NavEpoch(iTOW_ms=101500, gpsTow=101.5, clkBias=0.001, clkDrift=0.0, prev_rcvTow=101.5),
        ]

        # δ_PPP increases over time (clock drifting)
        clk_epochs = [
            ClkEpoch(t_R=99.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=100.0, week=2396, delta_ppp=0.009, sigma=1e-9),
            ClkEpoch(t_R=101.0, week=2396, delta_ppp=0.010, sigma=1e-9),
            ClkEpoch(t_R=102.0, week=2396, delta_ppp=0.011, sigma=1e-9),
        ]

        reset_tR = []

        errors = compute_pps_errors(nav_epochs, clk_epochs, reset_tR)

        # Should have errors at N=100, 101
        assert len(errors) == 2

        # At N=100:
        # t_R(100) = 99.501 + (100.501 - 99.501) * 0.5 = 100.001
        # δ_PPP at t_R=100.001: interpolate between (100.0, 0.009) and (101.0, 0.010)
        # δ_PPP = 0.009 + (0.010 - 0.009) * 0.001 = 0.009001
        # error = 100.001 - 0.009001 - 100 = -0.008
        t_R_100 = 100.001
        delta_ppp_100 = 0.009 + (0.010 - 0.009) * 0.001
        expected_error_100 = t_R_100 - delta_ppp_100 - 100.0
        assert abs(errors[0] - expected_error_100) < 1e-9

        # At N=101:
        # t_R(101) = 100.501 + (101.501 - 100.501) * 0.5 = 101.001
        # δ_PPP at t_R=101.001: interpolate between (101.0, 0.010) and (102.0, 0.011)
        # δ_PPP = 0.010 + (0.011 - 0.010) * 0.001 = 0.010001
        # error = 101.001 - 0.010001 - 101 = -0.009
        t_R_101 = 101.001
        delta_ppp_101 = 0.010 + (0.011 - 0.010) * 0.001
        expected_error_101 = t_R_101 - delta_ppp_101 - 101.0
        assert abs(errors[1] - expected_error_101) < 1e-9

    def test_realistic_f9t_scenario(self):
        """Test with realistic F9T-like parameters."""
        # F9T: clkBias stays small (< 1 ms), δ_PPP ≈ +8.4 ms
        # For realistic scenario, clkBias and δ_PPP should be aligned
        # t_R = gpsTow + clkBias, and measurement epochs are at t_R = N + 0.008
        # So if clkBias ≈ 0.008, then gpsTow ≈ N
        nav_epochs = [
            NavEpoch(iTOW_ms=99500, gpsTow=99.5, clkBias=0.008, clkDrift=0.0, prev_rcvTow=99.5),
            # t_R = 99.508
            NavEpoch(iTOW_ms=100500, gpsTow=100.5, clkBias=0.008, clkDrift=0.0, prev_rcvTow=100.5),
            # t_R = 100.508
            NavEpoch(iTOW_ms=101500, gpsTow=101.5, clkBias=0.008, clkDrift=0.0, prev_rcvTow=101.5),
            # t_R = 101.508
        ]

        # F9T measurement epochs at N+0.008, δ_PPP ≈ +8.4 ms
        clk_epochs = [
            ClkEpoch(t_R=99.008, week=2396, delta_ppp=0.00842, sigma=1e-9),
            ClkEpoch(t_R=100.008, week=2396, delta_ppp=0.00843, sigma=1e-9),
            ClkEpoch(t_R=101.008, week=2396, delta_ppp=0.00844, sigma=1e-9),
            ClkEpoch(t_R=102.008, week=2396, delta_ppp=0.00845, sigma=1e-9),
        ]

        reset_tR = []

        errors = compute_pps_errors(nav_epochs, clk_epochs, reset_tR)

        # Should have errors at N=100, 101
        assert len(errors) == 2

        # At N=100: t_R(PPS) ≈ 100.008, δ_PPP ≈ 0.00843
        # error = 100.008 - 0.00843 - 100 ≈ -0.00043 (430 microseconds)
        # This is the PPS timing error - the difference between when PPS fires
        # and true GPS time. For F9T timing receivers, this should be small
        # but not necessarily nanosecond-level due to the interpolation.
        for error in errors:
            assert abs(error) < 1e-3  # Less than 1 millisecond

    def test_single_pps_epoch(self):
        """Test with data that produces only a single PPS epoch."""
        # Nav data from 100.2 to 100.8 (only N=100 is a candidate, but not bracketed)
        # Actually need bracketing, so let's use 99.8 to 100.2
        nav_epochs = [
            NavEpoch(iTOW_ms=99800, gpsTow=99.8, clkBias=0.001, clkDrift=0.0, prev_rcvTow=99.8),
            NavEpoch(iTOW_ms=100200, gpsTow=100.2, clkBias=0.001, clkDrift=0.0, prev_rcvTow=100.2),
        ]

        clk_epochs = [
            ClkEpoch(t_R=99.5, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=100.5, week=2396, delta_ppp=0.008, sigma=1e-9),
        ]

        reset_tR = []

        errors = compute_pps_errors(nav_epochs, clk_epochs, reset_tR)

        # N_start = ceil(99.8) = 100
        # N_end = floor(100.2) = 100
        # Should have error at N=100
        assert len(errors) == 1

    def test_no_pps_epochs_in_range(self):
        """Test when there are no integer seconds in the nav data range."""
        # Nav data from 100.1 to 100.9 (no integer seconds bracketed)
        nav_epochs = [
            NavEpoch(iTOW_ms=100100, gpsTow=100.1, clkBias=0.001, clkDrift=0.0, prev_rcvTow=100.1),
            NavEpoch(iTOW_ms=100900, gpsTow=100.9, clkBias=0.001, clkDrift=0.0, prev_rcvTow=100.9),
        ]

        clk_epochs = [
            ClkEpoch(t_R=100.0, week=2396, delta_ppp=0.008, sigma=1e-9),
            ClkEpoch(t_R=101.0, week=2396, delta_ppp=0.008, sigma=1e-9),
        ]

        reset_tR = []

        errors = compute_pps_errors(nav_epochs, clk_epochs, reset_tR)

        # N_start = ceil(100.1) = 101
        # N_end = floor(100.9) = 100
        # Since N_start > N_end, no PPS epochs
        assert len(errors) == 0
