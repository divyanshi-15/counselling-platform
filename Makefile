PYTHON ?= python3

# Migrations run as the table owner; the app itself connects as the restricted app_user (row-level security applies to it).
# A production app container does not hold the owner password; there deploy.sh has already migrated.
MIGRATE = if [ -n "$$POSTGRES_PASSWORD" ]; then OWNER_DATABASE_URL=postgresql+psycopg://$$POSTGRES_USER:$$POSTGRES_PASSWORD@postgres:5432/$$POSTGRES_DB alembic -c backend/alembic.ini upgrade head; fi

.PHONY: up down seed test test-rls kb calibrate risk-report create-admin reset-admin e2e

up:
	docker compose up --build -d

seed:
	docker compose run --build --rm api sh -c '$(MIGRATE) && python -m backend.scripts.seed $(ARGS)'

create-admin:
	docker compose run --build --rm api sh -c '$(MIGRATE) && python -m backend.scripts.create_admin "$(EMAIL)"'

reset-admin:
	docker compose run --rm api python -m backend.scripts.create_admin "$(EMAIL)" --reset

kb:
	docker compose run --build --rm api sh -c '$(MIGRATE) && python -m backend.scripts.load_kb'

calibrate:
	docker compose run --build --rm api sh -c '$(MIGRATE) && python -m backend.scripts.calibrate_rag'

risk-report:
	docker compose run --build --rm -v "$(CURDIR):/app" api python -m backend.scripts.risk_report

# Runs in parallel shards, each on its own fresh database (scripts/test.sh). ARGS passes files or pytest options.
test:
	docker compose up -d --wait postgres redis
	docker compose build api
	scripts/test.sh owner $(ARGS)

# The whole suite again, this time connected as app_user, so row-level security is enforced on every query.
test-rls:
	docker compose up -d --wait postgres redis
	docker compose build api
	scripts/test.sh rls $(ARGS)

down:
	docker compose down -v

.PHONY: api-types
api-types:
	docker compose run --rm -T --no-deps -v "$(CURDIR):/app" -e PYTHONPATH=/app api python -c "import json; from backend.app.main import app; print(json.dumps(app.openapi()))" > frontend/openapi.json
	cd frontend && npm run gen:api

E2E_COMPOSE = docker compose -p cp-e2e -f docker-compose.yml -f docker-compose.e2e.yml

e2e:
	$(E2E_COMPOSE) down -v
	$(E2E_COMPOSE) build
	$(E2E_COMPOSE) up -d --wait postgres redis
	$(E2E_COMPOSE) run --rm --no-deps api sh -c '$(MIGRATE) && python -m backend.scripts.seed' >/dev/null
	$(E2E_COMPOSE) up -d
	@status=1; \
	for i in $$(seq 1 60); do \
	  if $(E2E_COMPOSE) exec -T api python -c "import urllib.request as u; u.urlopen('http://localhost:8000/health')" >/dev/null 2>&1; then break; fi; sleep 2; \
	done; \
	true \
	  && (cd e2e && npm install --no-audit --no-fund >/dev/null && npx playwright install chromium >/dev/null && npx playwright test); \
	status=$$?; $(E2E_COMPOSE) down -v >/dev/null 2>&1; exit $$status
