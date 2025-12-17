#!/usr/bin/env python3
"""
Augment UBX JSONL logs with decoded timing fields.

For each message type, adds ONE human-readable field:
- RXM-RAWX: rcvTow (local receiver time of week as double, in seconds)
- NAV-TIMEGPS: gpsTow (GPS time of week in seconds)
- NAV-CLOCK: clkBias (clock bias in seconds as float)
"""

import json
import struct
import sys
from typing import Optional

# UBX header is 6 bytes: sync(2) + class(1) + id(1) + length(2)
UBX_HEADER_LEN = 6


def decode_rxm_rawx(payload: bytes) -> Optional[float]:
    """
    Decode RXM-RAWX payload, return rcvTow as double.
    """
    if len(payload) < 16:
        return None

    rcvTow, = struct.unpack('<d', payload[:8])
    return rcvTow


def decode_nav_timegps(payload: bytes) -> Optional[float]:
    """
    Decode NAV-TIMEGPS payload, return GPS time of week in seconds.
    Structure: iTOW(U4), fTOW(I4), week(I2), leapS(I1), valid(X1), tAcc(U4)
    """
    if len(payload) < 16:
        return None

    iTOW, fTOW, week, leapS, valid, tAcc = struct.unpack('<IihbBI', payload[:16])

    # Convert to seconds: iTOW in ms, fTOW in ns
    gpsTow = iTOW / 1000.0 + fTOW / 1e9
    return gpsTow


def decode_nav_clock(payload: bytes) -> Optional[float]:
    """
    Decode NAV-CLOCK payload, return clock bias in seconds.
    """
    if len(payload) < 20:
        return None

    iTOW, clkB, clkD, tAcc, fAcc = struct.unpack('<IiiII', payload)

    # clkB is in nanoseconds, convert to seconds
    return clkB / 1e9


def parse_ubx_packet(hex_data: str) -> tuple[int, int, bytes]:
    """
    Parse UBX packet and return (class, id, payload).
    """
    data = bytes.fromhex(hex_data)

    if len(data) < UBX_HEADER_LEN:
        return (0, 0, b'')

    # Check sync chars
    if data[0:2] != b'\xb5\x62':
        return (0, 0, b'')

    msg_class = data[2]
    msg_id = data[3]
    length = struct.unpack('<H', data[4:6])[0]

    payload = data[6:6+length]

    return (msg_class, msg_id, payload)


class Augmenter:
    def __init__(self):
        self.last_rcvTow = None
        self.last_gpsTow = None

    def augment_record(self, record: dict) -> dict:
        """
        Augment a JSONL record with decoded UBX fields.
        """
        if 'bin' not in record or 'msg' not in record:
            return record

        msg_class, msg_id, payload = parse_ubx_packet(record['bin'])

        if record['msg'] == 'RXM-RAWX':
            value = decode_rxm_rawx(payload)
            if value is not None:
                record = record.copy()
                record['rcvTow'] = value
                self.last_rcvTow = value
        elif record['msg'] == 'NAV-TIMEGPS':
            value = decode_nav_timegps(payload)
            if value is not None:
                record = record.copy()
                record['gpsTow'] = value
                self.last_gpsTow = value
        elif record['msg'] == 'NAV-0x22':  # NAV-CLOCK
            value = decode_nav_clock(payload)
            if value is not None:
                record = record.copy()
                record['clkBias'] = value
                # Add computed fields if we have preceding values
                if self.last_gpsTow is not None:
                    # gpsTow + clkBias = receiver local time at navigation epoch
                    rcvTimeAtNav = self.last_gpsTow + value
                    record['gpsTow+clkBias'] = rcvTimeAtNav
                    if self.last_rcvTow is not None:
                        # Difference should be integral ms (measurement tick offset)
                        record['diff'] = rcvTimeAtNav - self.last_rcvTow

        return record


def main():
    if len(sys.argv) < 2:
        print(f"Usage: {sys.argv[0]} input.jsonl [output.jsonl]", file=sys.stderr)
        print("If output is not specified, writes to stdout", file=sys.stderr)
        sys.exit(1)

    input_file = sys.argv[1]
    output_file = sys.argv[2] if len(sys.argv) > 2 else None

    out = open(output_file, 'w') if output_file else sys.stdout
    augmenter = Augmenter()

    try:
        with open(input_file, 'r') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue

                try:
                    record = json.loads(line)
                    augmented = augmenter.augment_record(record)
                    print(json.dumps(augmented), file=out)
                except json.JSONDecodeError:
                    # Pass through non-JSON lines unchanged
                    print(line, file=out)
    finally:
        if output_file:
            out.close()


if __name__ == '__main__':
    main()
