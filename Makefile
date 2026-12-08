PYTHON ?= .venv/bin/python

.PHONY: dev test

dev:
	SPINESENSE_DATA_DIR=./data $(PYTHON) -m uvicorn spinesense.api:app --app-dir backend --host 127.0.0.1 --port 8000

test:
	$(PYTHON) -m pytest -c backend/pyproject.toml backend/tests
