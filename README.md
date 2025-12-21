# ubxfixclk

`ubxfixclk` allows you to estimate the accuracy of the PPS output of a UBX GPS receiver.
It requires a UBX receiver that can output RAW measurements.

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

## Usage

This is a command-line program. Run it from a terminal:

```bash
python3 ubxfixclk.py data.ubx data.clk > data.txt
python3 ubxfixclk.py -j data.ubx data.clk > data.jsonl
```

## Output format

For each entry in the .clk file, the output has one line with two fields:
- RFC3339 timestamp
- the time-solution error in seconds, 12 decimal places, giving the difference between the GPS receiver's real-time estimate of GPS time and the PPP service's estimate of GPS time corresponding to the measurement epoch in the RINEX observation file.

The default format is plain text:

```
2025-12-17T08:13:50.008Z  0.000000176468
```

With `-j/--jsonl`, the format is JSON Lines, with each line being JSON:

```json
{"tRead":"2025-12-17T08:13:49.008Z","interval":"0.000000175500", chan: "A->B"}
```

You can use the --chan option to change the `"chan"` value.

