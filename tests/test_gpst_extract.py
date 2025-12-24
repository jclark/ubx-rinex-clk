import struct
import subprocess
import sys
from pathlib import Path

UBX_SYNC = b"\xb5\x62"


def ubx_msg(msg_class: int, msg_id: int, payload: bytes) -> bytes:
    header = struct.pack("<BBH", msg_class, msg_id, len(payload))
    ck_a = 0
    ck_b = 0
    for b in header + payload:
        ck_a = (ck_a + b) & 0xFF
        ck_b = (ck_b + ck_a) & 0xFF
    return UBX_SYNC + header + payload + bytes([ck_a, ck_b])


def rawx(rcv_tow_s: float, week: int) -> bytes:
    payload = struct.pack("<dH", rcv_tow_s, week) + b"\x00" * 4  # >= 12 bytes
    return ubx_msg(0x02, 0x15, payload)


def nav_timegps(itow_ms: int, ftow_ns: int, week: int) -> bytes:
    payload = struct.pack("<IiH", itow_ms, ftow_ns, week) + b"\x00" * 6
    return ubx_msg(0x01, 0x20, payload)


def nav_clock(itow_ms: int) -> bytes:
    payload = struct.pack("<Iii", itow_ms, 0, 0) + b"\x00" * 8
    return ubx_msg(0x01, 0x22, payload)


def test_extract_does_not_duplicate_next_group_nav(tmp_path: Path) -> None:
    """Ensure the extractor doesn't duplicate next-group NAV messages.

    The extractor should append the next group's pre-RXM-RAWX messages only once,
    for the final group of the requested day.
    """
    week = 2000

    group_a = nav_timegps(1000, 0, week) + nav_clock(1000) + rawx(86399.0, week)
    group_b_pre = nav_timegps(2000, 0, week) + nav_clock(2000)
    group_b = group_b_pre + rawx(86401.0, week)

    inp = tmp_path / "in.ubx"
    inp.write_bytes(group_a + group_b)

    # Probe a small range of dates to find the one corresponding to group_a.
    # This avoids hardcoding a GPS-week-to-calendar conversion in the test.
    extracted = None
    for date in ["20180504", "20180505", "20180506", "20180507", "20180508", "20180509", "20180510"]:
        res = subprocess.run(
            [sys.executable, "gpst-extract.py", date, str(inp)],
            cwd=Path(__file__).resolve().parents[1],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if res.returncode != 0 or not res.stdout:
            continue
        if group_a in res.stdout:
            extracted = res.stdout
            break

    assert extracted is not None, "probe failed to find the date for group_a"
    assert extracted.count(group_b_pre) == 1


def test_extract_skips_duplicate_zero_tow(tmp_path: Path) -> None:
    """Ensure the extractor skips ALL rcv_tow=0.0 when there are duplicates.

    The M8T receiver outputs multiple RXM-RAWX at rcv_tow=0 during GPS week
    rollover. The extractor should skip all of them.
    """
    week = 2398  # Week starting 2025-12-21 (Sunday)

    # Four RXM-RAWX at rcv_tow=0.0, simulating M8T bug
    group_dup1 = rawx(0.0, week)
    group_dup2 = rawx(0.0, week)
    group_dup3 = rawx(0.0, week)
    group_dup4 = rawx(0.0, week)
    group_next = rawx(1.0, week)

    inp = tmp_path / "in.ubx"
    inp.write_bytes(group_dup1 + group_dup2 + group_dup3 + group_dup4 + group_next)

    res = subprocess.run(
        [sys.executable, "gpst-extract.py", "20251221", str(inp)],
        cwd=Path(__file__).resolve().parents[1],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    )

    extracted = res.stdout

    # Should contain NO RXM-RAWX at rcv_tow=0 (all duplicates skipped)
    rawx_zero = rawx(0.0, week)
    assert extracted.count(rawx_zero) == 0, f"Expected 0 RXM-RAWX at tow=0, got {extracted.count(rawx_zero)}"

    # Should contain the RXM-RAWX at rcv_tow=1
    rawx_one = rawx(1.0, week)
    assert rawx_one in extracted


def test_extract_keeps_single_zero_tow(tmp_path: Path) -> None:
    """Ensure the extractor keeps a single rcv_tow=0.0 observation.

    Valid receivers may output a single observation at rcv_tow=0.0.
    The extractor should keep it.
    """
    week = 2398  # Week starting 2025-12-21 (Sunday)

    # Single RXM-RAWX at rcv_tow=0.0 (valid case)
    group_zero = rawx(0.0, week)
    group_next = rawx(1.0, week)

    inp = tmp_path / "in.ubx"
    inp.write_bytes(group_zero + group_next)

    res = subprocess.run(
        [sys.executable, "gpst-extract.py", "20251221", str(inp)],
        cwd=Path(__file__).resolve().parents[1],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    )

    extracted = res.stdout

    # Should contain the single RXM-RAWX at rcv_tow=0
    rawx_zero = rawx(0.0, week)
    assert extracted.count(rawx_zero) == 1, f"Expected 1 RXM-RAWX at tow=0, got {extracted.count(rawx_zero)}"

    # Should also contain the RXM-RAWX at rcv_tow=1
    rawx_one = rawx(1.0, week)
    assert rawx_one in extracted

