PYTHON_FILES=fixobstime.py pps_error.py ubxfixclk.py

lint:
	.venv/bin/ruff check $(PYTHON_FILES)

typecheck:
	.venv/bin/mypy $(PYTHON_FILES) tests/

test:
	.venv/bin/pytest tests/

check: lint typecheck test

.PHONY: lint typecheck test check
