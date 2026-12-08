.DEFAULT_GOAL := help
PY ?= python
VENV ?= .venv

.PHONY: help check-python install run test test-fast cov lint typecheck check ingest eval docker-build docker-up docker-down demo clean

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

check-python: ## Fail fast when the interpreter is older than 3.11
	@$(PY) scripts/check_python.py

install: check-python ## Create the virtualenv and install runtime + dev dependencies
	$(PY) -m venv $(VENV)
	$(VENV)/bin/pip install --upgrade pip
	$(VENV)/bin/pip install -e ".[dev]"

run: ## Run the API with autoreload (deterministic mode unless .env says otherwise)
	$(VENV)/bin/uvicorn app.main:create_app --factory --reload --port 8000

test: ## Run the full test suite
	$(VENV)/bin/pytest

test-fast: ## Run tests without the slow end-to-end scenarios
	$(VENV)/bin/pytest -m "not slow"

cov: ## Run tests with a coverage report
	$(VENV)/bin/pytest --cov=app --cov-report=term-missing

lint: ## Lint and format check
	$(VENV)/bin/ruff check app tests eval
	$(VENV)/bin/ruff format --check app tests eval

typecheck: ## Static typing
	$(VENV)/bin/mypy app

check: lint typecheck test ## Everything CI runs

ingest: ## Rebuild the RAG index from data/sources/urls.txt
	$(VENV)/bin/python -m app.rag.ingest build

eval: ## Run the evaluation dataset against the configured LLM
	$(VENV)/bin/python -m eval.run_eval

docker-build: ## Build the container image
	docker build -t getnet-multiagent-orchestrator:1.0.0 .

docker-up: ## Start the service with docker compose
	docker compose up --build -d

docker-down: ## Stop the service
	docker compose down

demo: ## Ask the three showcase questions through the CLI
	$(VENV)/bin/python -m app.cli ask "Quanto vou receber das vendas de ontem?" --user cliente1988
	$(VENV)/bin/python -m app.cli ask "Minha maquininha T-8842 não conecta, aparece o erro 4-91" --user cliente1988
	$(VENV)/bin/python -m app.cli ask "Quero falar com um atendente humano" --user cliente1988

clean: ## Remove caches and local databases
	rm -rf .pytest_cache .ruff_cache .mypy_cache htmlcov .coverage data/getnet.sqlite3
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
