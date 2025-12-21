DATES = 20251217 20251218 20251219 20251220
M8T_UBX_FILES = $(DATES:%=m8t.%.ubx)
F9T_UBX_FILES = $(DATES:%=f9t.%.ubx)
UBX_FILES = $(M8T_UBX_FILES) $(F9T_UBX_FILES)
OBS_FILES = $(UBX_FILES:.ubx=.obs)
OBS_GZ_FILES = $(OBS_FILES:.obs=.obs.gz)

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

# Extract dated UBX from full UBX using GPS time filtering
$(M8T_UBX_FILES): m8t.ubx
	../gpst-extract.py $(word 2,$(subst ., ,$(basename $@))) $< > $@

$(F9T_UBX_FILES): f9t.ubx
	../gpst-extract.py $(word 2,$(subst ., ,$(basename $@))) $< > $@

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