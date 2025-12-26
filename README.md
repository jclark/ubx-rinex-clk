# ubxfixclk

`ubxfixclk` allows you to estimate the accuracy of the PPS output of a UBX GPS receiver.
It requires a UBX receiver that can output RAW measurements.

See [ALGORITHM.md](ALGORITHM.md) for a description of how it works.

## Installation

`ubxfixclk` has no external dependencies and requires only Python 3.10 or later. Download the [`ubxfixclk.py`](ubxfixclk.py) script to use it.

## Workflow

1. Capture UBX packets from the UBX receiver and save as .ubx file. The packets must include the following messages
   * UBX-RXM-RAWX
   * UBX-NAV-TIMEGPS
   * UBX-NAV-CLOCK
   * UBX-TIM-TP (not used currently, but useful in the future)
2. Convert the .ubx to a .obs file using rtklib's convbin program and compress it
3. Upload the obs.gz file to CSRS-PPP service.
4. When the results are emailed back, extract the .clk file from the full_output.zip
5. Run ubxfixclk with the original .ubx file and the .clk file to produce the final output.

## How it works

## Usage

Run the program from a terminal:

```bash
python3 ubxfixclk.py data.ubx data.clk > data.txt
```

For each entry in the .clk file, the output has one line with two fields: an RFC3339 timestamp and the time solution error in seconds (12 decimal places). The time solution error is the difference between the GPS receiver's real-time estimate of GPS time and the PPP service's estimate of GPS time corresponding to the measurement epoch in the RINEX observation file.

Example output:

```
2025-12-17T08:13:50.008Z  0.000000176468
```

## Options

With the `-j` or `--jsonl` flag, the output will be in JSON Lines format.

```bash
python3 ubxfixclk.py -j data.ubx data.clk > data.jsonl
```

This format is designed to be semantically (but not syntactically) compatible with what a TAPR TICC would output in interval mode, when the reference is connected to channel A,
and the DUT is connected to channel B. In this mode, the TICC measures the intervals B - A. Each line of output is JSON with three fields:

- `interval`: timing measurement (in seconds, 12 decimal places)
- `chan`: channel identifier (default "A->B")
- `tRead`: a RFC3339 timestamp specifying when the measurement was made (corresponds to when a logging program would have read the output of the TICC)

Example output:

```json
{"tRead":"2025-12-17T08:13:49.008Z","interval":"0.000000175500","chan":"A->B"}
```

The default channel identifer `A->B` can be changed with the `--chan` option:

```bash
python3 ubxfixclk.py -j --chan="REF->DUT" data.ubx data.clk > data.jsonl
```

JSONL output by default uses an opposite sign convention from text output:
* With text output, the measurement is the receiver's *clock error*.
* With JSONL output, the measurement is the *PPS timing error*.

Both represent DUT − reference, but they differ in sign because clock error and PPS timing error have opposite sign relationships. When the receiver's internal clock is ahead of true time, the clock error is positive, but the PPS edge fires early in true time, resulting in a negative PPS timing error. When the clock is behind, the clock error is negative but the PPS timing error is positive.

You can use the `--sign` option to flip this:

```bash
python3 ubxfixclk.py --sign=pps data.ubx data.clk > data.txt
python3 ubxfixclk.py -j --sign=clock data.ubx data.clk > data.jsonl
```

