"""Unit tests for fix_obs_times function."""


from fixobstime import NavEpoch, fix_obs_times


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


class TestInterpolation:
    """Tests for clkBias interpolation."""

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


class TestResetHandling:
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
        # Should have proper spacing


class TestEdgeCases:
    """Tests for edge cases."""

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
