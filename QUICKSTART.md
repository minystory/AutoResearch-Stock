# AutoResearchStock — Quick Start Guide

> Get from zero to running stack in 5 steps.

## Prerequisites

- Docker 24+ and Docker Compose v2
- Python 3.13+ (for local dev, not required for Docker stack)
- Git

## Step 1: Clone and configure

```bash
git clone https://github.com/minystory/AutoResearch-Stock.git
cd AutoResearch-Stock
cp .env.example .env
```

## Step 2: Fill in .env values

**Option A — Interactive (recommended)**:
```bash
python scripts/setup_env.py
```
This prompts for each required variable. Secrets (tokens, passwords) are entered with `getpass` and never echoed.

**Option B — Manual**:
```bash
notepad .env   # Windows
nano .env      # Linux/Mac
```

**Required values** (see `.env.example` for full reference):
- `POSTGRES_PASSWORD` — database password
- `GRAFANA_SERVICE_ACCOUNT_TOKEN` — Grafana admin token
- `GITHUB_TOKEN` — GitHub PAT
- `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` — notification credentials
- `LLM_API_KEY_OPS` + `LLM_API_KEY_DEV` — AI API keys
- `NAS_SSH_*` + `NAS_DOMAIN` + `NAS_MCP_URL` — NAS connection
- `PORTAINER_DOMAIN` + `PORTAINER_USER` + `PORTAINER_PASSWORD` — container UI

## Step 3: Validate

```bash
python scripts/check_env.py
```

Expected output:
```
============================================================
  [CHECK] AutoResearchStock - .env validation result
============================================================
  [FILE] Target: ...\.env
  [INFO] Variables found: 21

  [OK] All checks passed! .env is properly configured.
```

If errors appear, fix them and re-run.

## Step 4: Start the stack

```bash
docker compose up -d
```

This starts:
- `autoresearchstock-db` — PostgreSQL 16
- `autoresearchstock-app` — FastAPI app on port 8000
- `autoresearchstock-grafana` — Grafana on port 3000
- `autoresearchstock-portainer` — Portainer on port 9443

Check status:
```bash
docker compose ps
```

## Step 5: Verify

```bash
# Health check
curl http://localhost:8000/health

# Readiness check
curl http://localhost:8000/ready

# Service info
curl http://localhost:8000/
```

Expected responses:
```json
// /health
{"status":"healthy","app_env":"development","tz":"Asia/Seoul","db_configured":true}

// /ready
{"status":"ready","checks":{"db_url_set":"ok","github_token":"ok",...}}
```

## Web UIs

| Service | URL | Default Credentials |
|---------|-----|---------------------|
| FastAPI | http://localhost:8000 | — |
| Grafana | http://localhost:3000 | `${PORTAINER_USER}` / `${PORTAINER_PASSWORD}` |
| Portainer | https://localhost:9443 | Set on first login |

## Useful Commands

```bash
# View logs
docker compose logs -f app

# Restart a service
docker compose restart db

# Stop everything
docker compose down

# Stop and remove volumes (DESTRUCTIVE)
docker compose down -v
```

## Local Development (without Docker)

```bash
# Create virtual environment
python -m venv .venv
.venv\Scripts\Activate   # Windows
source .venv/bin/activate  # Linux/Mac

# Install dependencies
pip install -e ".[dev]"

# Run the app
uvicorn src.main:app --reload --port 8000

# Run tests
pytest tests/ -v

# Lint
ruff check src/
mypy src/
```

## Troubleshooting

Run `python scripts/check_env.py` first — it detects most common .env issues.

For Docker stack issues:
```bash
docker compose ps              # service status
docker compose logs <service>  # service logs
docker compose config          # validate docker-compose.yml
```

For database connection issues:
```bash
docker compose exec db psql -U autoresearchstock -d autoresearchstock
```

## Next Steps

- Read [AGENT_GUIDELINES.md](./AGENT_GUIDELINES.md) for development rules
- Read [RUNBOOK.md](./RUNBOOK.md) for incident response procedures
- Check [CHANGELOG.md](./CHANGELOG.md) for version history
