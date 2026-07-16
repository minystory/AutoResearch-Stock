# AutoResearchStock — Makefile
# Common development and operations commands.
# Usage: make <target>

.PHONY: help install test lint format validate up down logs ps clean \
        env-setup env-show env-validate setup-graph ci-local pre-commit-install

# ── Help ──
help:  ## Show this help message
	@echo "AutoResearchStock — Available targets:"
	@echo ""
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2}'
	@echo ""

# ── Setup ──
install:  ## Install package + dev dependencies (pip install -e ".[dev]")
	pip install -e ".[dev]"

env-setup:  ## Interactive .env setup wizard
	python scripts/setup_env.py

env-show:  ## Show current .env (secrets masked)
	python scripts/setup_env.py --show

env-validate:  ## Validate .env file
	python scripts/check_env.py

# ── Code Quality ──
lint:  ## Run ruff linter
	ruff check src/ tests/

format:  ## Auto-format with ruff
	ruff format src/ tests/

typecheck:  ## Run mypy type checker
	mypy src/ --ignore-missing-imports

test:  ## Run pytest test suite
	pytest tests/ -v --tb=short

test-cov:  ## Run pytest with coverage report
	pytest tests/ -v --tb=short --cov=src --cov-report=term-missing

ci-local:  ## Run all CI checks locally (lint + typecheck + test + env-validate)
	@echo "==> Running ruff..."
	@ruff check src/ tests/
	@echo "==> Running mypy..."
	@mypy src/ --ignore-missing-imports
	@echo "==> Running pytest..."
	@pytest tests/ -v --tb=short
	@echo "==> Validating .env..."
	@python scripts/check_env.py

# ── Docker Stack ──
up:  ## Start full Docker stack (db + app + grafana + portainer)
	docker compose up -d

down:  ## Stop Docker stack
	docker compose down

down-clean:  ## Stop Docker stack AND remove volumes (DESTRUCTIVE)
	docker compose down -v

logs:  ## Follow logs from all services
	docker compose logs -f

logs-app:  ## Follow app logs only
	docker compose logs -f app

ps:  ## Show service status
	docker compose ps

rebuild:  ## Rebuild and restart app container
	docker compose up -d --build app

# ── Pre-commit ──
pre-commit-install:  ## Install pre-commit hooks
	pip install pre-commit
	pre-commit install

pre-commit-run:  ## Run pre-commit on all files
	pre-commit run --all-files

# ── Project Indexing ──
setup-graph:  ## Run GitNexus code intelligence indexing
	npx --yes gitnexus analyze

# ── Cleanup ──
clean:  ## Remove Python cache + temp files
	find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name ".pytest_cache" -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name ".ruff_cache" -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name ".mypy_cache" -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete 2>/dev/null || true
	@echo "Cleaned Python caches"

# ── Default ──
.DEFAULT_GOAL := help
