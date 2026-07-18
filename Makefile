.PHONY: up down logs seed test unit integration e2e services

# Load .env (if present) so port overrides work in make targets too,
# matching what docker compose reads. `export` passes them to recipes.
-include .env
export

# Use the project venv when it exists, PATH tools otherwise.
PYTHON := $(shell [ -x .venv/bin/python ] && echo .venv/bin/python || echo python3)
PYTEST := $(shell [ -x .venv/bin/pytest ] && echo .venv/bin/pytest || echo pytest)

# Full stack (API on :8000 by default; override with API_PORT etc. in .env)
up:
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f api worker

# POST sample transcripts and print the resulting memory tree
seed:
	$(PYTHON) scripts/seed.py --base-url http://localhost:$${API_PORT:-8000}

# --- tests ---------------------------------------------------------------
unit:
	$(PYTEST) tests/unit

# needs: docker compose up -d postgres minio minio-init
integration:
	DATABASE_URL=postgresql+psycopg://memory:memory@localhost:$${POSTGRES_PORT:-5432}/memory_wiki \
	S3_ENDPOINT_URL=http://localhost:$${MINIO_PORT:-9000} \
	$(PYTEST) tests/integration

# needs the full stack running (make up)
e2e:
	E2E_BASE_URL=http://localhost:$${API_PORT:-8000} $(PYTEST) tests/e2e

test: unit integration e2e

# just the backing services, for running api/worker on the host
services:
	docker compose up -d postgres minio minio-init
