# corral. `make verify` is the one verdict before a commit (CLAUDE.md).
SHELL := /bin/bash
.SHELLFLAGS := -euo pipefail -c
.DEFAULT_GOAL := help

PYTHON ?= python3.11
BACKEND_PY := backend/.venv/bin/python
CLI_PY := cli/.venv/bin/python
COMPOSE := docker compose -f compose.dev.yaml

.PHONY: help install dev-up dev-down test-backend test-cli test-checks lint \
	check-spec-references check-settings check-tracked-sources check-incus-boundary \
	check-migrations check-manifest-schema verify test-lab test-setup deb \
	build-frontend test-frontend check-frontend-types check-frontend-styles check-frontend-text

help: ## List the targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-24s %s\n", $$1, $$2}'

install: ## Create the backend and CLI virtualenvs with their pinned dependencies
	test -d backend/.venv || $(PYTHON) -m venv backend/.venv
	backend/.venv/bin/pip install -q --upgrade pip
	backend/.venv/bin/pip install -q -r backend/requirements-dev.txt
	packaging/fetch_restic.sh backend/.venv/bin/restic
	backend/.venv/bin/pip install -q -e cli  # the end-to-end sign-in test drives the real CLI
	test -d cli/.venv || $(PYTHON) -m venv cli/.venv
	cli/.venv/bin/pip install -q --upgrade pip
	cli/.venv/bin/pip install -q -e 'cli[dev]'
	cd frontend && npm ci --no-audit --no-fund --loglevel=error

build-frontend: ## Build the panel into frontend/dist/browser, which the backend serves
	cd frontend && npx ng build --configuration production

test-frontend: ## The panel's unit tests (vitest)
	cd frontend && npx ng test --watch=false

check-frontend-types: ## The manifest's TypeScript types are what schema/stack.v1.json generates
	cd frontend && node scripts/generate-types.mjs --check

check-frontend-styles: ## Every class is a design token, and no component carries inline CSS
	$(BACKEND_PY) scripts/checks/check_frontend_styles.py

check-frontend-text: ## No template carries words of its own: every word is a message (ADR 0019)
	$(BACKEND_PY) scripts/checks/check_frontend_text.py

dev-up: ## Start the development PostgreSQL, Redis and S3 (loopback ports 55432, 56379, 57070)
	$(COMPOSE) up -d --wait

dev-down: ## Stop them (the database volume is kept)
	$(COMPOSE) down

# At most 12: each worker takes one of Redis's 16 databases.
TEST_WORKERS ?= 12

test-backend: ## Backend tests, including PostgreSQL, Redis and throwaway KDCs (krb5kdc)
	cd backend && CORRAL_REQUIRE_KDC=1 .venv/bin/pytest -n $(TEST_WORKERS)

test-cli: ## CLI tests
	cd cli && .venv/bin/pytest

test-setup: ## corral-setup's tests (pure renderers, the runner, steps on a fake host)
	$(BACKEND_PY) -m pytest -q --tb=short -p no:cacheprovider setup/tests

deb: ## Build dist/corral_<version>_amd64.deb in an ubuntu:26.04 container (needs docker)
	packaging/build_deb.sh

test-checks: ## The checks' own negative controls: each check, broken on purpose, must fail
	$(BACKEND_PY) -m pytest -q --tb=short -p no:cacheprovider scripts/checks/tests

lint: ## ruff over everything Python
	backend/.venv/bin/ruff check backend cli scripts setup

LAB_INCUS_URL ?= https://192.0.2.10:18443
LAB_CREDS ?= $(HOME)/.config/corral-lab
# corral-lab-2's pools by default; a member set up by corral-setup: LAB_POOL=corral
# LAB_LOOP_POOL=corral LAB_OBJECTS=setup (lab/README.md).
LAB_POOL ?= default
LAB_LOOP_POOL ?= looppool
LAB_OBJECTS ?= lab-2

test-lab: ## The Incus client against a real lab member (lab/README.md); not part of verify
	cd backend && CORRAL_LAB_REQUIRED=1 CORRAL_LAB_INCUS_URL=$(LAB_INCUS_URL) \
		CORRAL_LAB_CREDS=$(LAB_CREDS) CORRAL_LAB_POOL=$(LAB_POOL) \
		CORRAL_LAB_LOOP_POOL=$(LAB_LOOP_POOL) CORRAL_LAB_OBJECTS=$(LAB_OBJECTS) \
		.venv/bin/pytest -m incus_lab tests/infrastructure/incus/test_lab.py

check-spec-references: ## Every PLAN/ADR/docs/lab/scripts/make pointer resolves
	$(BACKEND_PY) scripts/checks/check_spec_references.py

check-settings: ## corral.env.example and the settings the backend reads are the same set
	$(BACKEND_PY) scripts/checks/check_settings.py

check-tracked-sources: ## Every source file is in git (not ignored, not untracked)
	$(BACKEND_PY) scripts/checks/check_tracked_sources.py

check-incus-boundary: ## Only infrastructure/incus/ talks to Incus, only kerberos.py to gssapi; no processes
	$(BACKEND_PY) scripts/checks/check_incus_boundary.py

check-manifest-schema: ## The manifest schema is valid, every field has a change class, examples validate
	$(BACKEND_PY) scripts/checks/check_manifest_schema.py

check-migrations: ## Replay the migration chain onto a scratch database and compare with the models
	scripts/checks/check_migrations.sh

verify: dev-up ## Everything that must pass before a commit
	@echo "== lint";                  $(MAKE) --no-print-directory lint
	@echo "== backend";               $(MAKE) --no-print-directory test-backend
	@echo "== cli";                   $(MAKE) --no-print-directory test-cli
	@echo "== setup";                 $(MAKE) --no-print-directory test-setup
	@echo "== frontend";              $(MAKE) --no-print-directory test-frontend
	@echo "== frontend build";        $(MAKE) --no-print-directory build-frontend
	@echo "== checks' controls";      $(MAKE) --no-print-directory test-checks
	@echo "== spec references";       $(MAKE) --no-print-directory check-spec-references
	@echo "== settings";              $(MAKE) --no-print-directory check-settings
	@echo "== incus boundary";        $(MAKE) --no-print-directory check-incus-boundary
	@echo "== manifest schema";       $(MAKE) --no-print-directory check-manifest-schema
	@echo "== frontend types";        $(MAKE) --no-print-directory check-frontend-types
	@echo "== frontend styles";       $(MAKE) --no-print-directory check-frontend-styles
	@echo "== frontend text";         $(MAKE) --no-print-directory check-frontend-text
	@echo "== migrations";            $(MAKE) --no-print-directory check-migrations
	@echo "== tracked sources";       $(MAKE) --no-print-directory check-tracked-sources
	@echo "verify: everything passed"
