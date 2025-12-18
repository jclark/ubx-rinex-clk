# Makefile to extract RXM-RAWX packets from JSONL logs and create RINEX files
#
# Usage:
#   make m8t.obs      - Create RINEX observation file from M8T
#   make f9t.obs      - Create RINEX observation file from F9T
#   make m8t.ubx      - Create UBX file from M8T receiver logs
#   make f9t.ubx      - Create UBX file from F9T receiver logs
#   make m8t-aug.jsonl - Create augmented JSONL from M8T
#   make f9t-aug.jsonl - Create augmented JSONL from F9T
#   make all          - Create all files

OBS_FILES=m8t.obs f9t.obs
UBX_FILES=m8t.ubx f9t.ubx

all: obs ubx

obs: $(OBS_FILES)

ubx: $(UBX_FILES)

# Extract relevant UBX packets (RXM-RAWX, NAV-CLOCK, NAV-TIMEGPS) and convert to binary
# NAV-CLOCK may appear as "NAV-CLOCK" or "NAV-0x22" depending on decoder
m8t.ubx: m8t.jsonl
	jq -r 'select(.msg == "RXM-RAWX" or .msg == "NAV-CLOCK" or .msg == "NAV-0x22" or .msg == "NAV-TIMEGPS") | .bin' $< | xxd -r -p > $@

f9t.ubx: f9t.jsonl
	jq -r 'select(.msg == "RXM-RAWX" or .msg == "NAV-CLOCK" or .msg == "NAV-0x22" or .msg == "NAV-TIMEGPS") | .bin' $< | xxd -r -p > $@

# Convert UBX to RINEX observation file
m8t.obs: m8t.ubx
	convbin -od -os $< -o $@

f9t.obs: f9t.ubx
	convbin -od -os $< -o $@

# Create augmented JSONL files with decoded timing fields (bin field removed)
m8t-aug.jsonl: m8t.jsonl augment_ubx.py
	python3 augment_ubx.py $< | jq -c 'del(.bin)' > $@

f9t-aug.jsonl: f9t.jsonl augment_ubx.py
	python3 augment_ubx.py $< | jq -c 'del(.bin)' > $@

clean:
	rm -f m8t.ubx f9t.ubx m8t.obs f9t.obs m8t-aug.jsonl f9t-aug.jsonl

lint:
	ruff check .

typecheck:
	mypy fixobstime.py

test:
	python3 -m pytest tests/

check: lint typecheck test

.PHONY: all obs ubx clean lint typecheck test check
