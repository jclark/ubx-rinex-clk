lint:
	.venv/bin/ruff check .

typecheck:
	.venv/bin/mypy fixobstime.py pps_error.py ubxfixclk.py

test:
	.venv/bin/pytest tests/

check: lint typecheck test

.PHONY: lint typecheck test check
