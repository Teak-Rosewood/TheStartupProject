.PHONY: help up down test lint check synth backup-test legal-check docs-check docs-graph docs-adr landing api-client api-client-check api-diff


.PHONY: help up down test lint check synth backup-test legal-check docs-check docs-upgrading landing api-client api-client-check
PY = cd python && uv run

help:        ## list tasks
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed 's/:.*##/\t/'

up:          ## start local Postgres, Valkey, DynamoDB Local
	docker compose up -d

down:        ## stop local services
	docker compose down

test:        ## run all tests (start `make up` first for the integration tests)
	$(PY) pytest -q

lint:        ## ruff + mypy
	$(PY) ruff check . && uv run ruff format --check . && uv run mypy packages apps/api/src apps/worker/src

check: lint test  ## everything CI runs for Python

synth:       ## synthesize the CDK app (cdk-nag runs in the infra tests)
	$(PY) pytest packages/infra -q && cd apps/infra && npx --yes aws-cdk@2 synth --quiet

backup-test: ## prove backup and point-in-time restore end to end (needs docker)
	docker build -t tsp-postgres:test docker/postgres && docker/postgres/test_backup.sh

legal-check: ## every {{placeholder}} in docs/legal is defined in company.example.toml
	python3 docs/legal/check_placeholders.py

docs-check:  ## doc links resolve, every package and setting is listed in the docs, versions agree, make recipes run, the changelog keeps its shape
	python3 docs/check_links.py
	python3 docs/check_modules.py
	python3 docs/check_settings.py
	python3 scripts/version.py check
	python3 scripts/check_makefile.py
	python3 scripts/check_changelog.py
	python3 scripts/docs_graph.py --check
	python3 scripts/adr_index.py --check
	python3 scripts/check_module_pages.py

docs-graph:  ## rewrite docs/architecture.md from the packages' dependencies
	python3 scripts/docs_graph.py

docs-adr:    ## rewrite docs/adr/README.md from the records' headers
	python3 scripts/adr_index.py


	python3 scripts/upgrade_guide.py --check

docs-upgrading: ## rewrite docs/upgrading.md from the changelog and release notes
	python3 scripts/upgrade_guide.py

legal-render: ## render docs/legal into python/apps/api/legal (uses docs/legal/company.toml, else the example)
	cd python && C=../docs/legal/company.toml; [ -f $$C ] || C=../docs/legal/company.example.toml; \
	uv run tsp-compliance render-legal --config $$C --src ../docs/legal --out apps/api/legal

landing:     ## build and verify the landing site (needs `cd js && npm ci` once)
	$(MAKE) legal-render && cd js && npm run build -w @tsp/landing && npm run verify -w @tsp/landing && npm test -w @tsp/landing

api-client:  ## regenerate the TypeScript API client and docs/api/reference.md from the API's OpenAPI schema (needs `cd js && npm ci` once)
	$(PY) python -m tsp_api.openapi --out ../js/packages/api-client/openapi.json
	$(PY) python -m tsp_api.reference --out ../docs/api/reference.md
	cd js && npm run generate -w @tsp/api-client

api-diff:    ## routes added, removed and changed since a tag: make api-diff REF=v0.3.0
	python3 scripts/api_diff.py $(REF)

api-client-check: ## fail if the committed API client or API reference no longer matches the API (what CI runs)
	$(PY) python -m tsp_api.openapi --check --out ../js/packages/api-client/openapi.json
	$(PY) python -m tsp_api.reference --check --out ../docs/api/reference.md
	cd js && npm run check -w @tsp/api-client
