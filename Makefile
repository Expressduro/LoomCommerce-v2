.PHONY: up down dev test evals experiment lint verify

up:
	docker compose --env-file .env.docker -f infra/docker-compose.yml up -d --build

down:
	docker compose --env-file .env.docker -f infra/docker-compose.yml down

dev:
	powershell -ExecutionPolicy Bypass -File scripts/dev.ps1

test:
	.venv/Scripts/python.exe -m pytest tests/unit tests/integration tests/security --cov=core --cov=gateway --cov=learning --cov=providers --cov=apps/api

evals:
	.venv/Scripts/python.exe evals/metrics.py

experiment:
	.venv/Scripts/python.exe evals/experiment_11_4.py

lint:
	.venv/Scripts/ruff.exe check .
	.venv/Scripts/ruff.exe format --check .
	npm --prefix apps/web run typecheck
	npm --prefix apps/admin run typecheck

verify:
	powershell -ExecutionPolicy Bypass -File scripts/verify.ps1
