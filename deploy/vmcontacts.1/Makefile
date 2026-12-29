# vmcontacts.1 — up / down / logs / status
SHELL = /bin/bash
.PHONY: all up down restart logs status addr

ROOT = $(CURDIR)
ID = vmcontacts.1
IMAGE ?= vmcontacts-cloud:1.0

-include $(ROOT)/.env

export CLOUD_USER CLOUD_PASSWORD API_KEY IMAGE

COMPOSE = docker compose --project-directory $(ROOT) -f $(ROOT)/docker-compose.yml

all: up

up:
	@mkdir -p $(ROOT)/data $(ROOT)/log $(ROOT)/www
	@test -f $(ROOT)/.env || { echo "missing .env — copy .env.example" >&2; exit 1; }
	@docker image inspect $(IMAGE) >/dev/null 2>&1 || { echo "image $(IMAGE) missing" >&2; exit 1; }
	$(COMPOSE) up -d --remove-orphans
	@$(MAKE) addr

down:
	-$(COMPOSE) down

restart: down up

logs:
	$(COMPOSE) logs -f --tail=200

status:
	@$(COMPOSE) ps || true

addr:
	@echo "backend  http://127.0.0.1:7798/   https://127.0.0.1:7799/"
	@echo "web      http://127.0.0.1:9798/"
	@echo "web-ssl  https://127.0.0.1:9799/"
