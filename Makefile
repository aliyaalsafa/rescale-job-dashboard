# Docker Desktop can install its CLI inside the macOS app, outside PATH.
ifneq ($(wildcard /Applications/Docker.app/Contents/Resources/bin/docker),)
export PATH := $(PATH):/Applications/Docker.app/Contents/Resources/bin
endif

COMPOSE_PROJECT_NAME ?= rescale
DEV = docker compose -p "$(COMPOSE_PROJECT_NAME)" -f docker-compose.yml

.PHONY: build up test stop clean

build:
	$(DEV) build backend

up: build
	$(DEV) up -d backend
	$(DEV) exec -T backend python -m config.wait_for_backend
	@address=$$($(DEV) port backend 8000) && echo "Django ready at http://$$address/health/"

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
