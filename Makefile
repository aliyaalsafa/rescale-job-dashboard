# Docker Desktop can install its CLI inside the macOS app, outside PATH.
ifneq ($(wildcard /Applications/Docker.app/Contents/Resources/bin/docker),)
export PATH := $(PATH):/Applications/Docker.app/Contents/Resources/bin
endif

COMPOSE_PROJECT_NAME ?= rescale
DEV = docker compose -p "$(COMPOSE_PROJECT_NAME)" -f docker-compose.yml

.PHONY: build up seed reseed test stop clean

build:
	$(DEV) build backend mcp frontend

up: build
	$(DEV) up -d backend
	$(DEV) exec -T backend python -m config.wait_for_backend
	@address=$$($(DEV) port backend 8000) && echo "Django ready at http://$$address/health/"
	$(DEV) up -d --no-deps mcp frontend
	$(DEV) exec -T mcp python -m src.wait_for_mcp
	@address=$$($(DEV) port mcp 8001) && echo "MCP ready at http://$$address/mcp"
	$(DEV) exec -T frontend node wait-for-frontend.mjs
	@address=$$($(DEV) port frontend 5173) && echo "Dashboard ready at http://$$address/"

# This target never passes a replacement flag, even with CONFIRM=1.
seed:
	$(DEV) exec -T backend python manage.py seed_jobs

reseed:
	@echo "Compose project: $(COMPOSE_PROJECT_NAME)"
# Only an explicit command-line assignment can authorize replacement.
ifeq ($(origin CONFIRM):$(CONFIRM),command line:1)
	@$(DEV) exec -T backend python manage.py seed_jobs --reseed --confirm=1
else
	@$(DEV) exec -T backend python manage.py seed_jobs --reseed
endif

test:
	@bash scripts/test.sh

stop:
	$(DEV) stop

clean:
# A stale CONFIRM in the shell environment must never authorize deletion.
ifeq ($(origin CONFIRM):$(CONFIRM),command line:1)
	@echo "Removing development project $(COMPOSE_PROJECT_NAME) and database volume $(COMPOSE_PROJECT_NAME)_pgdata"
	$(DEV) down --volumes
else
	$(DEV) down
	@echo "Development database kept. To delete it, run make clean CONFIRM=1"
endif
