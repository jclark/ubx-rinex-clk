"""Unit tests for detect_resets function."""


from fixobstime import NavEpoch, RawEpoch, detect_resets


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
