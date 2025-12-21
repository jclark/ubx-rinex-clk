SRC_FILES=fixobstime.py ubxfixclk.py
TEST_FILES=tests/test_fixobstime.py tests/test_ubxfixclk.py

dev-deps:
	.venv/bin/pip install -e ".[dev]"

lint:
	.venv/bin/ruff check $(SRC_FILES)

typecheck:
	.venv/bin/mypy $(SRC_FILES) $(TEST_FILES)

test:
	.venv/bin/pytest -n auto $(TEST_FILES)

check: lint typecheck test

.PHONY: dev-deps lint typecheck test check
