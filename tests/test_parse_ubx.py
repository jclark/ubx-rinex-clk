"""Unit tests for parse_ubx function."""

import io
import struct

from fixobstime import parse_ubx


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
