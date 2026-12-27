.DEFAULT_GOAL := help
UV ?= uv
PYTHON ?= .venv/bin/python
ENV_FILE = $(if $(wildcard .env),--env-file .env,)

.PHONY: help install lint format format-check type typecheck test e2e browser-qa live live-full schema-check doctor check sync generate plugin-build verify-dist eval-validate

help:
	@echo "install       Install SDK, CLI, and development dependencies"
	@echo "lint          Check Python lint rules"
	@echo "format        Format Python source and tests"
	@echo "format-check  Check formatting without modifying files"
	@echo "typecheck     Check types across SDK, CLI, scripts, evals, and skill helpers (alias: type)"
	@echo "test          Run mocked tests with a 95% overall and per-module line/branch coverage gate"
	@echo "e2e           Run local HTTPS and CLI subprocess tests"
	@echo "browser-qa    Run opt-in Playwright headless-browser QA tests for rendered HTML maps"
	@echo "live          Explicit live Regrid smoke test (may incur one parcel charge)"
	@echo "live-full     Explicit live check of every read-only endpoint (about 26 requests; may incur charges)"
	@echo "schema-check  Zero-token live check of all 5 public US /schemas/* catalogs against bundled snapshots"
	@echo "doctor        Check local .env and token configuration without API calls"
	@echo "check         Run lint, format-check, typecheck, and test"
	@echo "sync          Copy src/regrid/offline/*.py helpers into the skill scripts"
	@echo "generate      Regenerate parcel_fields.py and skill references field catalogs"
	@echo "plugin-build  Build Cowork, Claude Code, and standalone skill ZIPs into dist/"
	@echo "verify-dist   Build and verify sdist, wheel, isolated wheel smoke install, and plugin ZIPs"
	@echo "eval-validate Validate plugin eval fixtures, schemas, and rubrics"

install:
	$(UV) sync --group dev

lint:
	$(PYTHON) -m ruff check .

format:
	$(PYTHON) -m ruff format .

format-check:
	$(PYTHON) -m ruff format --check .

type: typecheck

typecheck:
	$(PYTHON) -m mypy src scripts plugins/regrid-research/evals plugins/regrid-research/skills/property-research/scripts

test:
	$(PYTHON) -m coverage erase
	$(PYTHON) -m pytest -m "not e2e and not browser" --cov=regrid --cov-branch --cov-report=term-missing --cov-report=xml
	$(PYTHON) scripts/check_module_coverage.py --source-dir src/regrid

e2e:
	$(PYTHON) -m pytest -m e2e

browser-qa:
	$(PYTHON) -m pytest -m browser

live:
	@$(UV) run --no-cache --no-sync $(ENV_FILE) $(PYTHON) -m regrid.live 2>/dev/null || { echo "Live check failed; check configuration with make doctor"; exit 1; }

live-full:
	@$(UV) run --no-cache --no-sync $(ENV_FILE) $(PYTHON) -m regrid.live_full 2>/dev/null || { echo "Live check failed; check configuration with make doctor"; exit 1; }

schema-check:
	$(PYTHON) -m regrid.schema_check

doctor:
	@$(UV) run --no-cache --no-sync $(ENV_FILE) $(PYTHON) -m regrid.doctor 2>/dev/null || { echo "Doctor failed; check .env syntax and local installation"; exit 1; }

check: lint format-check typecheck test

sync:
	$(PYTHON) scripts/sync_skill_helpers.py

generate:
	$(PYTHON) scripts/generate_parcel_fields.py
	$(PYTHON) scripts/generate_skill_fields.py

plugin-build:
	$(PYTHON) scripts/build_claude_plugins.py

verify-dist:
	$(UV) build
	$(PYTHON) scripts/build_claude_plugins.py
	$(PYTHON) scripts/verify_dist.py --smoke-install --verify-plugins

eval-validate:
	$(PYTHON) plugins/regrid-research/evals/run.py validate --suite all
