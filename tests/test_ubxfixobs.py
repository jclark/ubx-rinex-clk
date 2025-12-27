"""Unit tests for ubxfixobs RINEX observation file processing."""

import io
import re
from pathlib import Path

import pytest

from ubxfixclk import (
    InternalTime,
    NavEpoch,
    RawEpoch,
    calendar_to_gps_tow,
    create_internal_epoch_from_week_tow,
    week_tow_to_internal,
)
from ubxfixobs import (
    ensure_rcv_clock_offs_header,
    format_clock_offset,
    main,
    parse_epoch_line,
    process_obs_file,
    replace_epoch_clock_offset,
)

DATA_DIR = Path(__file__).parent.parent / "data"

# RINEX 3.x epoch line regex pattern
# Format: > YYYY MM DD HH MM SS.SSSSSSS  F NNN[      DDDDDDDDDDDDDDD]
# Where:
#   > = epoch marker
#   YYYY = 4-digit year
#   MM = 2-digit month (01-12)
#   DD = 2-digit day (01-31)
#   HH = 2-digit hour (00-23)
#   MM = 2-digit minute (00-59)
#   SS.SSSSSSS = seconds with 7 decimal places (00.0000000-59.9999999)
#   F = epoch flag (0-6)
#   NNN = number of satellites (right-justified, 3 chars)
#   Optional: 6 spaces + 15-char clock offset (F15.12)
RINEX_EPOCH_LINE_PATTERN = re.compile(
    r"^> "
    r"(?P<year>\d{4}) "
    r"(?P<month>[01]\d) "
    r"(?P<day>[0-3]\d) "
    r"(?P<hour>[0-2]\d) "
    r"(?P<minute>[0-5]\d) "
    r"(?P<second>[0-5]\d\.\d{7})"
    r"  "
    r"(?P<flag>[0-6])"
    r"(?P<num_sats>[ \d]{3})"
    r"(?:"
    r"      "  # 6 reserved spaces
    r"(?P<clock_offset>[ \-]\d\.\d{12})"
    r")?$"
)


def validate_rinex_epoch_line(line: str) -> bool:
    """Validate that a line matches RINEX epoch line format."""
    return RINEX_EPOCH_LINE_PATTERN.match(line.rstrip()) is not None


class TestParseEpochLine:
    """Test parse_epoch_line function."""

    def test_parse_basic_epoch_line(self) -> None:
        """Test parsing a basic RINEX epoch line."""
        line = "> 2025 12 17 08 14 06.0080000  0 36"
        year, month, day, hour, minute, second, flag, num_sats, rest = parse_epoch_line(
            line
        )
        assert year == 2025
        assert month == 12
        assert day == 17
        assert hour == 8
        assert minute == 14
        assert abs(second - 6.008) < 1e-7
        assert flag == 0
        assert num_sats == 36
        assert rest == ""

    def test_parse_epoch_line_with_spaces(self) -> None:
        """Test parsing epoch line with trailing spaces."""
        line = "> 2025 12 17 08 11 24.9990000  0 15                     "
        year, month, day, hour, minute, second, flag, num_sats, rest = parse_epoch_line(
            line
        )
        assert year == 2025
        assert month == 12
        assert day == 17
        assert hour == 8
        assert minute == 11
        assert abs(second - 24.999) < 1e-7
        assert flag == 0
        assert num_sats == 15

    def test_parse_epoch_line_single_digit_sats(self) -> None:
        """Test parsing epoch line with single-digit satellite count."""
        line = "> 2025 12 17 08 14 06.0080000  0  5"
        _, _, _, _, _, _, _, num_sats, _ = parse_epoch_line(line)
        assert num_sats == 5

    def test_parse_epoch_line_with_clock_offset(self) -> None:
        """Test parsing epoch line that has existing clock offset."""
        line = "> 2025 12 17 08 14 06.0080000  0 36       0.000123456789"
        year, month, day, hour, minute, second, flag, num_sats, rest = parse_epoch_line(
            line
        )
        assert year == 2025
        assert num_sats == 36
        # rest should contain the existing clock offset portion
        assert "0.000123456789" in rest

    def test_parse_epoch_line_power_failure_flag(self) -> None:
        """Test parsing epoch line with power failure flag."""
        line = "> 2025 12 17 08 14 06.0080000  1 36"
        _, _, _, _, _, _, flag, _, _ = parse_epoch_line(line)
        assert flag == 1

    def test_parse_epoch_line_invalid_no_marker(self) -> None:
        """Test that line without > marker raises ValueError."""
        line = "  2025 12 17 08 14 06.0080000  0 36"
        with pytest.raises(ValueError, match="does not start with"):
            parse_epoch_line(line)

    def test_parse_epoch_line_empty(self) -> None:
        """Test that empty line raises ValueError."""
        with pytest.raises(ValueError, match="does not start with"):
            parse_epoch_line("")

    def test_parse_epoch_line_too_short(self) -> None:
        """Test that truncated line raises ValueError."""
        line = "> 2025 12"
        with pytest.raises(ValueError, match="Failed to parse"):
            parse_epoch_line(line)


class TestReplaceEpochClockOffset:
    """Test replace_epoch_clock_offset function."""

    def test_add_clock_offset_to_line_without_offset(self) -> None:
        """Test adding clock offset to line that doesn't have one."""
        original = "> 2025 12 17 08 14 06.0080000  0 36"
        result = replace_epoch_clock_offset(original, 0.000123456789)
        assert result == "> 2025 12 17 08 14 06.0080000  0 36       0.000123456789"
        assert validate_rinex_epoch_line(result)

    def test_replace_existing_clock_offset(self) -> None:
        """Test replacing existing clock offset."""
        original = "> 2025 12 17 08 14 06.0080000  0 36       0.000999999999"
        result = replace_epoch_clock_offset(original, 0.000050000000)
        assert "0.000050000000" in result
        assert "0.000999999999" not in result
        assert validate_rinex_epoch_line(result)

    def test_negative_clock_offset(self) -> None:
        """Test adding negative clock offset."""
        original = "> 2025 12 17 08 14 06.0080000  0 36"
        result = replace_epoch_clock_offset(original, -0.000050000000)
        assert "-0.000050000000" in result
        assert validate_rinex_epoch_line(result)

    def test_preserves_original_header(self) -> None:
        """Test that original header portion is preserved exactly."""
        original = "> 2025 12 17 08 11 24.9990000  0 15"
        result = replace_epoch_clock_offset(original, 0.000050000000)
        assert result.startswith("> 2025 12 17 08 11 24.9990000  0 15")

    def test_handles_trailing_newline(self) -> None:
        """Test that trailing newline is handled correctly."""
        original = "> 2025 12 17 08 14 06.0080000  0 36\n"
        result = replace_epoch_clock_offset(original, 0.000050000000)
        assert not result.endswith("\n")
        assert validate_rinex_epoch_line(result)


class TestFormatClockOffset:
    """Test format_clock_offset function."""

    def test_positive_offset(self) -> None:
        """Test formatting positive clock offset."""
        result = format_clock_offset(0.000123456789)
        assert result == "       0.000123456789"
        assert len(result) == 21  # 6 spaces + 15 chars

    def test_negative_offset(self) -> None:
        """Test formatting negative clock offset."""
        result = format_clock_offset(-0.000050000000)
        assert "-0.000050000000" in result

    def test_zero_offset(self) -> None:
        """Test formatting zero clock offset."""
        result = format_clock_offset(0.0)
        assert "0.000000000000" in result


class TestRinexEpochLineValidation:
    """Test RINEX epoch line regex validation."""

    def test_valid_line_without_offset(self) -> None:
        """Test valid epoch line without clock offset."""
        line = "> 2025 12 17 08 14 06.0080000  0 36"
        assert validate_rinex_epoch_line(line)

    def test_valid_line_with_offset(self) -> None:
        """Test valid epoch line with clock offset."""
        line = "> 2025 12 17 08 14 06.0080000  0 36       0.000123456789"
        assert validate_rinex_epoch_line(line)

    def test_valid_line_with_negative_offset(self) -> None:
        """Test valid epoch line with negative clock offset."""
        line = "> 2025 12 17 08 14 06.0080000  0 36      -0.000050000000"
        assert validate_rinex_epoch_line(line)

    def test_invalid_missing_marker(self) -> None:
        """Test invalid line without > marker."""
        line = "  2025 12 17 08 14 06.0080000  0 36"
        assert not validate_rinex_epoch_line(line)

    def test_invalid_wrong_seconds_format(self) -> None:
        """Test invalid line with wrong seconds format."""
        line = "> 2025 12 17 08 14  6.0080000  0 36"  # Missing leading zero
        assert not validate_rinex_epoch_line(line)


class TestEnsureRcvClockOffsHeader:
    """Test ensure_rcv_clock_offs_header function."""

    def test_insert_header_when_missing(self) -> None:
        """Test that RCV CLOCK OFFS APPL header is inserted when missing."""
        lines = [
            "     3.04           OBSERVATION DATA    M: Mixed            RINEX VERSION / TYPE\n",
            "                                                            END OF HEADER\n",
        ]
        result = ensure_rcv_clock_offs_header(lines)
        assert any("RCV CLOCK OFFS APPL" in line for line in result)
        assert result[-1].strip().endswith("END OF HEADER")

    def test_header_value_is_zero(self) -> None:
        """Test that inserted header has value 0."""
        lines = [
            "     3.04           OBSERVATION DATA    M: Mixed            RINEX VERSION / TYPE\n",
            "                                                            END OF HEADER\n",
        ]
        result = ensure_rcv_clock_offs_header(lines)
        header_line = [line for line in result if "RCV CLOCK OFFS APPL" in line][0]
        assert header_line.startswith("     0")

    def test_update_existing_header_value_1_to_0(self) -> None:
        """Test that existing header with value 1 is updated to 0."""
        lines = [
            "     3.04           OBSERVATION DATA    M: Mixed            RINEX VERSION / TYPE\n",
            "     1                                                      RCV CLOCK OFFS APPL\n",
            "                                                            END OF HEADER\n",
        ]
        result = ensure_rcv_clock_offs_header(lines)
        header_line = [line for line in result if "RCV CLOCK OFFS APPL" in line][0]
        assert header_line.startswith("     0")


class TestProcessObsFile:
    """Test process_obs_file function."""

    def test_process_minimal_obs_file(self) -> None:
        """Test processing a minimal observation file."""
        # Use a timestamp that matches the nav epoch
        week, tow = calendar_to_gps_tow(2025, 12, 17, 8, 14, 6.0)
        internal_epoch = create_internal_epoch_from_week_tow(week, tow - 1.0)

        obs_lines = [
            "     3.04           OBSERVATION DATA    M: Mixed            RINEX VERSION / TYPE\n",
            "                                                            END OF HEADER\n",
            "> 2025 12 17 08 14 06.0000000  0  1\n",
            "G01  21345926.273   112173696.7621       2102.686          45.000\n",
        ]

        nav_epochs = [
            NavEpoch(
                itow_ms=int(tow * 1000),
                t_gps=week_tow_to_internal(week, tow, internal_epoch),
                clk_bias=0.000050,
                clk_drift=1e-9,
            ),
        ]
        raw_epochs: list[RawEpoch] = []
        reset_t_internal: list[InternalTime] = []

        output = io.StringIO()
        epochs_processed, epochs_failed = process_obs_file(
            obs_lines, nav_epochs, raw_epochs, internal_epoch, reset_t_internal, output
        )

        result = output.getvalue()
        assert "RCV CLOCK OFFS APPL" in result
        assert epochs_processed == 1
        assert epochs_failed == 0

        # Validate output epoch line format
        epoch_lines = [line for line in result.split("\n") if line.startswith(">")]
        for line in epoch_lines:
            assert validate_rinex_epoch_line(line), f"Invalid RINEX line: {line}"

    def test_process_preserves_satellite_data(self) -> None:
        """Test that satellite observation data is preserved unchanged."""
        week, tow = calendar_to_gps_tow(2025, 12, 17, 8, 14, 6.0)
        internal_epoch = create_internal_epoch_from_week_tow(week, tow - 1.0)

        obs_lines = [
            "     3.04           OBSERVATION DATA    M: Mixed            RINEX VERSION / TYPE\n",
            "                                                            END OF HEADER\n",
            "> 2025 12 17 08 14 06.0000000  0  2\n",
            "G01  21345926.273   112173696.7621       2102.686          45.000\n",
            "G02  21017865.128   110449642.8153       -289.416          27.000\n",
        ]

        nav_epochs = [
            NavEpoch(
                itow_ms=int(tow * 1000),
                t_gps=week_tow_to_internal(week, tow, internal_epoch),
                clk_bias=0.000050,
                clk_drift=1e-9,
            ),
        ]
        raw_epochs: list[RawEpoch] = []
        reset_t_internal: list[InternalTime] = []

        output = io.StringIO()
        process_obs_file(
            obs_lines, nav_epochs, raw_epochs, internal_epoch, reset_t_internal, output
        )

        result = output.getvalue()
        assert "G01  21345926.273" in result
        assert "G02  21017865.128" in result

    def test_interpolation_failure_preserves_original_line(self) -> None:
        """Test that interpolation failure preserves original epoch line."""
        # Create nav epoch with a reset that blocks interpolation
        week, tow = calendar_to_gps_tow(2025, 12, 17, 8, 14, 6.0)
        internal_epoch = create_internal_epoch_from_week_tow(week, tow - 10.0)

        nav_epochs = [
            NavEpoch(
                itow_ms=int((tow - 5.0) * 1000),
                t_gps=week_tow_to_internal(week, tow - 5.0, internal_epoch),
                clk_bias=0.000050,
                clk_drift=1e-9,
            ),
        ]

        # Reset between nav epoch and observation blocks interpolation
        reset_t = week_tow_to_internal(week, tow - 2.0, internal_epoch) + 0.00005
        reset_t_internal: list[InternalTime] = [reset_t]

        original_epoch_line = "> 2025 12 17 08 14 06.0000000  0  1\n"
        obs_lines = [
            "     3.04           OBSERVATION DATA    M: Mixed            RINEX VERSION / TYPE\n",
            "                                                            END OF HEADER\n",
            original_epoch_line,
            "G01  21345926.273   112173696.7621       2102.686          45.000\n",
        ]

        raw_epochs: list[RawEpoch] = []

        output = io.StringIO()
        epochs_processed, epochs_failed = process_obs_file(
            obs_lines, nav_epochs, raw_epochs, internal_epoch, reset_t_internal, output
        )

        result = output.getvalue()
        assert epochs_failed == 1
        assert epochs_processed == 0
        # Original line should be preserved (without clock offset added)
        assert original_epoch_line in result


class TestClockOffsetValues:
    """Test that clock offset values are correctly interpolated."""

    def test_clock_offset_matches_nav_bias(self) -> None:
        """Test that interpolated clock offset matches nav epoch bias."""
        week, tow = calendar_to_gps_tow(2025, 12, 17, 8, 14, 6.0)
        internal_epoch = create_internal_epoch_from_week_tow(week, tow)
        expected_bias = 0.000050123456

        nav_epochs = [
            NavEpoch(
                itow_ms=int(tow * 1000),
                t_gps=week_tow_to_internal(week, tow, internal_epoch),
                clk_bias=expected_bias,
                clk_drift=0.0,
            ),
        ]

        obs_lines = [
            "     3.04           OBSERVATION DATA    M: Mixed            RINEX VERSION / TYPE\n",
            "                                                            END OF HEADER\n",
            "> 2025 12 17 08 14 06.0000000  0  1\n",
            "G01  21345926.273   112173696.7621       2102.686          45.000\n",
        ]

        raw_epochs: list[RawEpoch] = []
        reset_t_internal: list[InternalTime] = []

        output = io.StringIO()
        process_obs_file(
            obs_lines, nav_epochs, raw_epochs, internal_epoch, reset_t_internal, output
        )

        result = output.getvalue()
        epoch_line = [line for line in result.split("\n") if line.startswith(">")][0]

        # Extract clock offset from the line
        match = RINEX_EPOCH_LINE_PATTERN.match(epoch_line)
        assert match is not None
        clock_offset = float(match.group("clock_offset"))
        assert abs(clock_offset - expected_bias) < 1e-12


class TestMainFunction:
    """Test the main() entry point."""

    def test_main_missing_ubx_file(self, tmp_path: Path) -> None:
        """Test main with missing UBX file."""
        obs_file = tmp_path / "test.obs"
        obs_file.write_text(
            "     3.04           OBSERVATION DATA    M: Mixed            RINEX VERSION / TYPE\n"
            "                                                            END OF HEADER\n"
        )

        exit_code = main([str(tmp_path / "nonexistent.ubx"), str(obs_file)])
        assert exit_code == 1

    def test_main_missing_obs_file(self, tmp_path: Path) -> None:
        """Test main with missing observation file."""
        ubx_path = DATA_DIR / "m8t.20251217.ubx"
        if not ubx_path.exists():
            pytest.skip("Test data not available")

        exit_code = main([str(ubx_path), str(tmp_path / "nonexistent.obs")])
        assert exit_code == 1
