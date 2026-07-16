# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in AutoResearchStock, please report it privately:
- **Email**: Open a GitHub issue with `[SECURITY]` prefix, OR
- **Direct**: Contact the maintainer (see `pyproject.toml` authors)

Please **DO NOT** open a public issue for security vulnerabilities.

---

## Secret Management

### ⚠️ Critical Rules

1. **NEVER commit secrets to git** — No API keys, tokens, passwords, or private keys in any tracked file
2. **NEVER paste secrets in chat/AI conversations** — Once posted, they're in the session log forever
3. **NEVER share secrets via unencrypted email or screenshots**
4. **ALWAYS use environment variables** for runtime configuration (`.env` file)
5. **ALWAYS verify `.env` is in `.gitignore`** before first commit

### 2026-07-17 Incident: Chat-Exposed PAT

**What happened**: A GitHub Personal Access Token (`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`) was inadvertently pasted in an AI chat session. The token was logged in the session transcript.

**Immediate actions taken**:
- Verified the token was still valid (HTTP 200 from GitHub API)
- All push operations were performed with this token (commits f395bf6 → c39ce3b)
- User was advised to revoke the token immediately

**Long-term actions required**:
- [ ] Revoke the exposed token at https://github.com/settings/tokens
- [ ] Issue a new PAT with minimum required scope (`repo` only)
- [ ] Store the new PAT in PowerShell environment variable, never in chat:
  ```powershell
  $env:GH_TOKEN = "ghp_NEW_TOKEN_HERE"
  ```
- [ ] Audit any other systems that may have used the old token

**Detection**:
- `git log --all` for any commits made with the old token
- `git reflog` for any local commits
- GitHub Settings → Personal access tokens → Last used timestamp

---

## Supported Versions

| Version | Supported          |
|---------|--------------------|
| 0.1.x   | :white_check_mark: |

---

## Secret Categories & Best Practices

### 1. Database Passwords (`POSTGRES_PASSWORD`)
- Minimum 16 characters
- Mix of upper, lower, digits, symbols
- **Never** reuse across environments (dev/staging/prod)
- Rotate every 90 days

### 2. API Tokens (`GITHUB_TOKEN`, `LLM_API_KEY_*`, `GRAFANA_SERVICE_ACCOUNT_TOKEN`)
- Use the **minimum required scope**
  - GitHub PAT: `repo` only (NOT `admin:org`, NOT `delete_repo`)
  - OpenAI/Anthropic: project-scoped keys
- Set **expiration dates** (90 days max)
- Monitor usage in provider dashboards

### 3. Telegram Bot Tokens (`TELEGRAM_BOT_TOKEN`)
- Treat as high-privilege (can send messages to your chat)
- Restrict bot to specific chat IDs (`TELEGRAM_CHAT_ID`)
- If compromised: `revoke` via @BotFather

### 4. NAS SSH Credentials (`NAS_SSH_PASSWORD`)
- **Prefer SSH keys** over passwords (`ssh-keygen` + `ssh-copy-id`)
- If using password: use a dedicated, restricted user (no sudo, no other access)
- Restrict by IP in `sshd_config` (`AllowUsers`, `AllowGroups`)

### 5. Portainer Credentials (`PORTAINER_USER`, `PORTAINER_PASSWORD`)
- First-login password change is enforced
- Use 16+ character random password
- Enable 2FA if available

---

## Pre-commit Secret Detection

This project includes a `.pre-commit-config.yaml` with `detect-private-key` hook. Additionally, a local hook blocks `.env` from being staged:

```yaml
- id: check-env-not-committed
  name: Check .env is not staged for commit
  entry: bash -c 'if git diff --cached --name-only | grep -q "^.env$"; then echo ".env must not be committed to git"; exit 1; fi'
```

Install with:
```bash
pip install pre-commit
pre-commit install
```

---

## CI/CD Security

The GitHub Actions workflow (`.github/workflows/ci.yml`) runs on every push/PR. It does **NOT** have access to secrets by default.

If you need to add secrets to CI:
1. Go to Settings → Secrets and variables → Actions
2. Add as **repository secrets** (never in workflow YAML)
3. Reference in workflow: `${{ secrets.SECRET_NAME }}`

---

## Incident Response Checklist

If you suspect a secret has been compromised:

- [ ] **Revoke** the secret immediately at the provider
- [ ] **Audit** recent usage logs
- [ ] **Rotate** all related credentials
- [ ] **Notify** team members if the secret had broad access
- [ ] **Document** the incident in `DEVLOG.md`
- [ ] **Update** this SECURITY.md with lessons learned

---

## Tools Used in This Project

| Tool | Purpose |
|------|---------|
| `.gitignore` | Excludes `.env`, secrets, caches from git |
| `scripts/check_env.py` | Validates `.env` format, detects placeholder values |
| `scripts/setup_env.py` | Interactive `.env` setup with `getpass` (no echo) |
| `.pre-commit-config.yaml` | Pre-commit secret detection |

---

*Last updated: 2026-07-17 (post-incident documentation)*
