.PHONY: dev test lint format

dev:
	uv run uvicorn interview_trainer.main:app --reload --host 127.0.0.1 --port 8000

test:
	uv run pytest

lint:
	uv run ruff check .
	uv run mypy

format:
	uv run ruff format .
