#!/usr/bin/env python3
"""Extract UBX messages for a specific GPS Time date.

Usage: gpst-extract.py YYYYMMDD input.ubx > output.ubx

Each group of messages ends with an RXM-RAWX.
Outputs all groups whose RXM-RAWX falls on the target date.
For the final RXM-RAWX on the target date, also output all messages
after it up to (but not including) the next RXM-RAWX.
"""
import sys
import struct
from datetime import datetime, timedelta

UBX_SYNC = b'\xb5\x62'


def parse_ubx_messages(data: bytes):
    """Yield (class_id, msg_id, payload, full_msg) for each UBX message."""
    i = 0
    while i < len(data) - 5:
        if data[i:i+2] != UBX_SYNC:
            i += 1
            continue

        class_id = data[i+2]
        msg_id = data[i+3]
        length = struct.unpack('<H', data[i+4:i+6])[0]

        msg_end = i + 6 + length + 2
        if msg_end > len(data):
            break

        payload = data[i+6:i+6+length]
        full_msg = data[i:msg_end]

        yield (class_id, msg_id, payload, full_msg)
        i = msg_end


def get_rxm_rawx_gps_date(payload: bytes) -> str | None:
    """Extract GPS date (YYYYMMDD) from RXM-RAWX payload."""
    if len(payload) < 12:
        return None
    try:
        rcv_tow = struct.unpack('<d', payload[0:8])[0]
        week = struct.unpack('<H', payload[8:10])[0]
        gps_epoch = datetime(1980, 1, 6, 0, 0, 0)
        gps_time = gps_epoch + timedelta(weeks=week, seconds=rcv_tow)
        return gps_time.strftime('%Y%m%d')
    except Exception:
        return None


def main():
    if len(sys.argv) != 3:
        print(f"Usage: {sys.argv[0]} YYYYMMDD input.ubx", file=sys.stderr)
        sys.exit(1)

    target_date = sys.argv[1]
    input_file = sys.argv[2]

    try:
        datetime.strptime(target_date, '%Y%m%d')
    except ValueError:
        print(f"Error: Invalid date format: {target_date}", file=sys.stderr)
        sys.exit(1)

    with open(input_file, 'rb') as f:
        data = f.read()

    # Build groups: each group ends with an RXM-RAWX
    # Group = (gps_date, [messages including final RXM-RAWX])
    groups = []
    current_msgs = []

    for class_id, msg_id, payload, full_msg in parse_ubx_messages(data):
        is_rxm_rawx = (class_id == 0x02 and msg_id == 0x15)
        current_msgs.append(full_msg)

        if is_rxm_rawx:
            gps_date = get_rxm_rawx_gps_date(payload)
            groups.append((gps_date, current_msgs))
            current_msgs = []

    # Output groups on target date.
    #
    # Important: Only append the *trailing* messages from the group after the
    # final RXM-RAWX of the day. Appending next-group messages for every group
    # causes duplicated NAV messages in the extracted .ubx.
    stdout = sys.stdout.buffer
    selected_indices = [i for i, (gps_date, _msgs) in enumerate(groups) if gps_date == target_date]
    for i in selected_indices:
        for msg in groups[i][1]:
            stdout.write(msg)

    # Append messages after the final RXM-RAWX up to the next RXM-RAWX (exclusive).
    if selected_indices:
        last_i = selected_indices[-1]
        if last_i + 1 < len(groups):
            next_msgs = groups[last_i + 1][1]
            for msg in next_msgs[:-1]:
                stdout.write(msg)


if __name__ == '__main__':
    main()
