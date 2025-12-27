DATES = 20251217 20251218 20251219 20251220 20251221
M8T_UBX_FILES = $(DATES:%=m8t.%.ubx)
F9T_UBX_FILES = $(DATES:%=f9t.%.ubx)
UBX_FILES = $(M8T_UBX_FILES) $(F9T_UBX_FILES)
OBS_FILES = $(UBX_FILES:.ubx=.obs)
OBS_GZ_FILES = $(OBS_FILES:.obs=.obs.gz)

# Time-interval JSONL files (dates with CLK files, will become DATES later when complete)
M8T_R_DATES = $(DATES)
M8T_UR_DATES = 20251217
F9T_R_DATES = $(DATES)
F9T_UR_DATES = 20251217

# Time-interval JSONL files constructed from date lists
M8T_R_TI_FILES = $(M8T_R_DATES:%=m8t.%.csrs_ppp_r.ti.gps.jsonl)
M8T_UR_TI_FILES = $(M8T_UR_DATES:%=m8t.%.csrs_ppp_ur.ti.gps.jsonl)
M8T_TI_FILES = $(M8T_R_TI_FILES) $(M8T_UR_TI_FILES)

F9T_R_TI_FILES = $(F9T_R_DATES:%=f9t.%.csrs_ppp_r.ti.gps.jsonl)
F9T_UR_TI_FILES = $(F9T_UR_DATES:%=f9t.%.csrs_ppp_ur.ti.gps.jsonl)
F9T_TI_FILES = $(F9T_R_TI_FILES) $(F9T_UR_TI_FILES)

TI_FILES = $(M8T_TI_FILES) $(F9T_TI_FILES)

# Date-specific targets built from DATES variable
# Usage: make 20251217-obs   (builds .obs.gz only)
#        make 20251217-ti    (builds .ti.gps.jsonl, which also builds .obs.gz)

# Generate -obs targets for each date: builds .obs.gz files
$(DATES:%=%-obs): %-obs: m8t.%.obs.gz f9t.%.obs.gz

# Generate -r targets for each date: builds rapid CLK TI files
$(DATES:%=%-r): %-r: m8t.%.csrs_ppp_r.ti.gps.jsonl f9t.%.csrs_ppp_r.ti.gps.jsonl

# Generate -ur targets for each date: builds ultra-rapid CLK TI files
$(DATES:%=%-ur): %-ur: m8t.%.csrs_ppp_ur.ti.gps.jsonl f9t.%.csrs_ppp_ur.ti.gps.jsonl

UBXFIXCLK_FLAGS=--stats

help:
	@echo "Available targets:"
	@echo "  obs         - Create RINEX observation files: $(OBS_FILES)"
	@echo "  ubx         - Create UBX files: $(UBX_FILES)"
	@echo "  obs-gz      - Create compressed observation files: $(OBS_GZ_FILES)"
	@echo "  ti          - Create time-interval JSONL files: $(TI_FILES)"
	@echo "  YYYYMMDD-obs - Build .obs.gz files for specific date (e.g., make 20251221-obs)"
	@echo "  YYYYMMDD-r   - Build rapid TI files for specific date (e.g., make 20251221-r)"
	@echo "  YYYYMMDD-ur  - Build ultra-rapid TI files for specific date (e.g., make 20251221-ur)"
	@echo "  clean       - Remove generated files that are not committed"
	@echo ""
	@echo "Available dates: $(DATES)"

obs-gz: $(OBS_GZ_FILES)

obs: $(OBS_FILES)

ubx: $(UBX_FILES)

ti: $(TI_FILES)

# Extract all UBX packets and convert to binary
%.ubx: %.jsonl
	jq -r 'select(.tag == "UBX") | .bin' $< | xxd -r -p > $@

# Mark dated UBX files as secondary (don't auto-rebuild, but keep if built)
.SECONDARY: $(M8T_UBX_FILES) $(F9T_UBX_FILES)

# Extract dated UBX from full UBX - only when explicitly requested
# Usage: make m8t.20251217.ubx
m8t.%.ubx: m8t.ubx
	../gpst-extract.py $(word 2,$(subst ., ,$(basename $@))) $< > $@

f9t.%.ubx: f9t.ubx
	../gpst-extract.py $(word 2,$(subst ., ,$(basename $@))) $< > $@

# Convert UBX to RINEX observation file
%.obs: %.ubx
	convbin -od -os $< -o $@

# Compress observation file
%.obs.gz: %.obs
	gzip -c $< > $@

# Generate time-interval JSONL from UBX and CLK files
%.csrs_ppp_r.ti.gps.jsonl: %.r.clk %.ubx
	../ubxfixclk.py $(UBXFIXCLK_FLAGS) $(word 2,$^) $< -j > $@

%.csrs_ppp_ur.ti.gps.jsonl: %.ur.clk %.ubx
	../ubxfixclk.py $(UBXFIXCLK_FLAGS) $(word 2,$^) $< -j > $@

# Create augmented JSONL files with decoded timing fields (bin field removed)
%-aug.jsonl: %.jsonl ../augment_ubx.py
	../augment_ubx.py $< | jq -c 'del(.bin)' > $@

clean:
	-rm -f $(OBS_FILES) $(TI_FILES)

.PHONY: help obs ubx ti clean $(DATES:%=%-obs) $(DATES:%=%-r) $(DATES:%=%-ur)