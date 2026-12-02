# Uses uv by default. Without uv: make demo PYTHON=python3 (the demo needs no packages).
PYTHON ?= uv run python
SCENARIO ?= 01-runaway-loop

export PYTHONPATH := src

.PHONY: demo test lint check clean

demo:
	@$(PYTHON) -m agent_failure_lab demo $(SCENARIO)

test:
	$(PYTHON) -m pytest

lint:
	$(PYTHON) -m ruff check src tests
	$(PYTHON) -m ruff format --check src tests

check: lint test

clean:
	rm -rf .pytest_cache .hypothesis .ruff_cache build dist
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
