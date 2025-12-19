DATASETS=m8t.20251217 f9t.20251217 m8t.20251218 f9t.20251218
OBS_FILES=$(DATASETS:=.obs)
UBX_FILES=$(DATASETS:=.ubx)
OBS_GZ_FILES=$(DATASETS:=.obs.gz)
AUG_FILES=$(DATASETS:=-aug.jsonl)

help:
	@echo "Available targets:"
	@echo "  obs      - Create RINEX observation files: $(OBS_FILES)"
	@echo "  ubx      - Create UBX files: $(UBX_FILES)"
	@echo "  obs-gz   - Create compressed observation files: $(OBS_GZ_FILES)"
	@echo "  clean    - Remove generated files that are not committed"

obs-gz: $(OBS_GZ_FILES)

obs: $(OBS_FILES)

ubx: $(UBX_FILES)

# Extract all UBX packets and convert to binary
%.ubx: %.jsonl
	jq -r 'select(.tag == "UBX") | .bin' $< | xxd -r -p > $@

# Convert UBX to RINEX observation file
%.obs: %.ubx
	convbin -od -os $< -o $@

# Compress observation file
%.obs.gz: %.obs
	gzip -c $< > $@

# Create augmented JSONL files with decoded timing fields (bin field removed)
%-aug.jsonl: %.jsonl ../augment_ubx.py
	python3 ../augment_ubx.py $< | jq -c 'del(.bin)' > $@

clean:
	rm -f *-aug.jsonl *.obs

.PHONY: help obs ubx aug clean