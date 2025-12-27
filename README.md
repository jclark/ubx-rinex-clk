
This repository provides a program `ubxfixclk.py`, which allows you to estimate the errors in the PPS output of a u-blox GPS receiver.
It requires a receiver that can output RAW measurements.

The most straightforward approach to measuring PPS errors is to connect the PPS output of the GPS receiver to a time interval counter such as a [TAPR TICC](https://tapr.org/product/tapr-ticc/) and compare the timestamps to a reference. The problem with this approach is that the reference needs to have better stability over the time periods that you are measuring than the GPS. Over short-time periods (tens of seconds), an OCXO can work well. Over medium time periods, a Rubidium reference works. But over longer time periods (multiple hours and days), a Rubidium reference is not stable enough, particularly if the Rubidium reference is in a thermally unstable environment, like an air-conditioned office. A GPSDO is potentially stable enough, but the problem is that it is steered by a GPS and so inherits the errors that you are trying to measure. GPS receivers do in fact have significant errors over longer time periods, particularly single band receivers. A Cesium reference is good enough, but new Cesium standards are extremely expensive.

The key idea here is to make use of a Precise Point Positioning service such as [CSRS-PPP](https://webapp.csrs-scrs.nrcan-rncan.gc.ca/geod/tools-outils/ppp.php).  The workflow is as follows:

1. Capture binary UBX packets from the u-blox receiver and save as `.ubx` file. The packets must include the following messages
   * UBX-RXM-RAWX
   * UBX-NAV-TIMEGPS
   * UBX-NAV-CLOCK
   * UBX-TIM-TP (not used currently, but useful in the future)
2. Convert the `.ubx` to a `.obs` file using rtklib's convbin program and compress it
3. Upload the `obs.gz` file to CSRS-PPP service
4. When the results are emailed back, extract the `.clk` file from the full_output.zip
5. Run `ubxfixclk.py` with the original `.ubx` file and the `.clk` file to produce the final output

See [ALGORITHM.md](ALGORITHM.md) for a description of how `ubxfixclk.py` works.

A few caveats:

- this is measuring errors in the time solution not in the PPS output; the PPS output adds its own errors, in particular the sawtooth or quantization error; u-blox timing receivers provide information about the quantization error in the UBX-TIM-TP message, and applications can use this to correct for the error
- the PPP measurement process has its own instabilities, but these are short-term rather than long-term; measurements I have done suggest that PPP is better than a Rubidium reference at about 15-20 minutes; these measurements won't be good for measurements over 30 seconds or so (use a local OCXO for that)
- I have tested this only with a ZED-F9T (the L1/L2 version) and a LEA-M8T (single-band) receivers
- the only PPP service I have tested this with is the CSRS-PPP service 

The data I have used to test this is in the `data` directory. The data files are quite big and so it relies on [Git LFS](https://git-lfs.com/).

It is also worth mentioning that this approach also provides traceability to UTC: IGS final products used in PPP provide traceability to IGS realization of GPS time, which is in turn traceable to UTC via published GPS-UTC(USNO) time differences.

This was developed with extensive help from AI coding assistants (Claude Code and Codex).

If you have problems, comments, questions, please [open an issue](https://github.com/jclark/ubx-rinex-clk/issues).

## Installation

`ubxfixclk` has no external dependencies and requires only Python 3.9 or later. Download the [`ubxfixclk.py`](ubxfixclk.py) script to use it.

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

The default channel identifier `A->B` can be changed with the `--chan` option:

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

## Using the repository

First [install Git LFS](https://github.com/git-lfs/git-lfs/wiki/Installation), then clone the repository:

```bash
git clone https://github.com/jclark/ubx-rinex-clk
cd ubx-rinex-clk
```

There are Makefiles that work on macOS or Linux. You can do:

```bash
make -C data ti
```

to generate the JSONL time interval files from the `.ubx` and `.clk` data.

To set up a development environment on macOS or Linux:

1. Create a virtual environment:
```bash
python3 -m venv .venv
```

2. Upgrade pip to ensure good dependency resolution:
```bash
.venv/bin/python3 -m pip install --upgrade pip
```

3. Install development dependencies:
```bash
make dev-deps
```

Then run development checks with `make lint`, `make typecheck`, `make test`, or `make check` (runs all three).

You can then do
