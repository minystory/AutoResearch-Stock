# Changelog — AutoResearchStock

> 이 프로젝트의 모든 주요 변경 사항은 이 파일에 기록됩니다.
> 형식: [Keep a Changelog](https://keepachangelog.com/ko/1.1.0/)
> 버전: [Semantic Versioning](https://semver.org/spec/v2.0.0.html)

## [Unreleased]

### Added

**Bootstrap & Initialization**
- `bootstrap.py`로 템플릿 초기화 (57개 플레이스홀더 발견)
- `.env`, `.env.example`, `.gitignore` 생성 (비밀정보 추적 제외)
- Git 원격 `https://github.com/minystory/AutoResearch-Stock` 연결, main 브랜치 설정
- `DEVLOG.md` 초기화 항목 작성

**Documentation**
- `AGENT_GUIDELINES.md` §4/§5/§6/§9 작성 (도메인 지식, 설정 파라미터, 서브시스템, 트러블슈팅)
- `RUNBOOK.md` 작성 (KIS API 장애, 트레이딩 루프/DB 고갈, SAFE_MODE 해제, 정기점검, 배포 절차)
- `QUICKSTART.md` 작성 (5단계 시작 가이드: clone → .env → validate → up → verify)

**Application Stack**
- `docker-compose.yml` (PostgreSQL 16 + Grafana + Portainer + FastAPI app, healthcheck, volumes, bridge network)
- `Dockerfile` (Python 3.13 멀티스테이지 빌드, libpq, curl healthcheck)
- `src/main.py` (FastAPI 앱: lifespan, `/`, `/health`, `/ready`, `/config` 엔드포인트, CORS)
- `src/core/settings.py` (pydantic-settings 기반 24필드 설정 관리, DB_URL 검증)
- `src/__init__.py`, `src/core/__init__.py` (패키지 마커)

**Developer Tools**
- `scripts/check_env.py` (.env 검증: 17개 필수 + 4개 선택 변수, URL/포트/TZ 형식, 플레이스홀더 감지)
- `scripts/setup_env.py` (대화형 .env 설정 마법사, getpass로 비밀값 보안, `--show`/`--validate` 모드)
- `Makefile` (18개 타겟: help, install, test, lint, format, typecheck, ci-local, up, down, logs, ps, rebuild, clean, env-setup, env-show, env-validate, pre-commit-install, setup-graph)
- `.pre-commit-config.yaml` (ruff + 파일 끝 개행 + 비밀키 감지 hooks)
- `.github/workflows/ci.yml` (GitHub Actions CI: ruff + mypy + pytest, Python 3.13 matrix)

**Testing**
- `tests/test_settings.py` (6개 테스트: load, validate DB_URL, accept valid URL, is_production, effective_telegram_chat_id, field count)
- `tests/test_main.py` (4개 테스트: root, health, ready, config 엔드포인트)
- `tests/__init__.py` (패키지 마커)
- 10/10 tests PASSED, settings 98% coverage, main 92% coverage

**Monitoring**
- `monitoring/grafana/provisioning/datasources/prometheus.yml` (Prometheus 데이터소스 자동 등록)
- `monitoring/grafana/provisioning/dashboards/dashboards.yml` (대시보드 프로바이더)
- `monitoring/grafana/dashboards/system-overview.json` (시스템 개요 대시보드)

**Observability**
- `src/main.py` Prometheus metrics: `HTTP_REQUESTS_TOTAL`, `HTTP_REQUEST_DURATION` (Counter, Histogram)
- `src/main.py` `/metrics` endpoint for Grafana/Prometheus scraping
- `src/main.py` `_check_database()` asyncpg-based DB ping (3s timeout, real connection verification)
- `/ready` endpoint now checks actual DB reachability (not just URL presence)

**Security**
- `SECURITY.md` (PAT 노출 사건 문서화 + 향후 비밀 관리 가이드라인)
- `pyproject.toml` mypy config fixed (removed invalid `explicit_any_base` option)

**Quality Fixes**
- All mypy errors in `src/` resolved (0 errors, 4 files clean)
- All ruff F401 errors in files I created resolved (unused imports)
- `src/main.py` `ConfigResponse` Pydantic model (replaced unsafe `dict[str, str]` return type)
- `tests/test_main.py` 12 → 13 tests (added DB ping, metrics, URL parsing)

**Docker Hardening**
- `.dockerignore` (excludes `.env`, secrets, `.git`, caches, tests/, docs, IDE files)

### Fixed

- **CRITICAL: `_check_database` SQLAlchemy URL parsing bug** — `asyncpg.connect()` was receiving the raw SQLAlchemy URL (`postgresql+psycopg://...`) which it doesn't understand. Added `_strip_sqlalchemy_driver()` helper that strips the `+psycopg`/`+asyncpg` suffix before passing to asyncpg. Without this fix, `/ready` would always return `not_ready` in production.
- Added regression test `test_strip_sqlalchemy_driver` covering 5 URL variations

### Changed

**Project Name Consistency**
- `pyproject.toml` package name: `orchestra-fi-stock` → `autoresearchstock`
- `docker-compose.yml` DB defaults: `orchestra`/`orchestra_fi` → `autoresearchstock` (3곳)
- `README.md` project structure path 업데이트
- `QUICKSTART.md` psql 명령어 업데이트
- `RUNBOOK.md` grep 명령어 업데이트

**Documentation Correction**
- `AGENT_GUIDELINES.md` §4 도메인 지식을 인프라(Docker/Grafana/Portainer/NAS/LLM) 기반으로 재작성
  - 이전: "한국 시장 대상 AI 기반 정량 트레이딩 시스템" (잘못된 가정)
  - 현재: "AI 기반 정량 트레이딩 애플리케이션을 위한 인프라/오케스트레이션 시스템"
- `AGENT_GUIDELINES.md` §5-1 설정 파라미터 표를 실제 .env 변수 21개로 교체
  - 이전: KIS API, asyncpg, SAFE_MODE/KILL_SWITCH 등 (잘못된 변수)
  - 현재: TZ, POSTGRES_PASSWORD, GRAFANA_*, TELEGRAM_*, LLM_*, NAS_*, PORTAINER_*
- `AGENT_GUIDELINES.md` §5-2 사이드 이펙트 체크리스트 재작성 (Docker/DB/NAS/Grafana/Telegram)
- `AGENT_GUIDELINES.md` §6 서브시스템 재작성 (Database/Monitoring/ContainerMgmt/Notifications/AI-LLM/NAS)
- `AGENT_GUIDELINES.md` §9 트러블슈팅 표 재작성 (Docker/DB/Telegram/NAS/Grafana/Portainer)
- `AGENT_GUIDELINES.md` §0 프로젝트 설명 업데이트
- `.env.example` 재작성 (21개 변수, 8개 섹션: 시간대/DB/Grafana/GitHub/Telegram/LLM/NAS/Portainer)
- `CHANGELOG.md`, `WIKI_INDEX.md`, `MCP_INDEX.md`, `opencode_troubleshooting.md`의 `Orchestra-FI-Stock` → `AutoResearchStock`

**Unicode Fix**
- `scripts/check_env.py` 출력에서 이모지(🔍📄📋✅❌⚠️💡)를 ASCII(`[CHECK]`, `[FILE]`, `[INFO]`, `[OK]`, `[ERROR]`, `[WARN]`, `[TIP]`)로 교체
- Windows cmd/PowerShell 등 비-UTF-8 터미널에서 정상 렌더링 보장

### Fixed

- **CRITICAL: `_check_database` SQLAlchemy URL parsing bug** — `asyncpg.connect()` was receiving the raw SQLAlchemy URL (`postgresql+psycopg://...`) which it doesn't understand. Added `_strip_sqlalchemy_driver()` helper that strips the `+psycopg`/`+asyncpg` suffix before passing to asyncpg. Without this fix, `/ready` would always return `not_ready` in production.
- Added regression test `test_strip_sqlalchemy_driver` covering 5 URL variations
- `scripts/check_env.py:23` and `scripts/setup_env.py:22` mypy errors (added `type: ignore[union-attr]` for `sys.stdout.reconfigure`)
- `.env` 첫 줄 `# -- .env -- {PROJECT_NAME}` 플레이스홀더를 `# -- .env -- AutoResearchStock`으로 교체
- 노출된 GitHub PAT 즉시 폐기 필요 알림 (사용자 액션: StatusCode 200으로 유효 확인됨)
- 이전 부트스트랩 출력의 `{PROJECT_NAME}` 등 미치환 플레이스홀더는 의도적으로 보존 (unknown_keys 처리 로직)

### Added (commits 14-17)

**Observability (commit 5127e39)**
- `src/main.py` Prometheus metrics: `HTTP_REQUESTS_TOTAL` (Counter), `HTTP_REQUEST_DURATION` (Histogram)
- `src/main.py` `/metrics` endpoint for Grafana/Prometheus scraping
- `src/main.py` `_check_database()` asyncpg-based DB ping (3s timeout, real connection verification)
- `/ready` endpoint now checks actual DB reachability (not just URL presence)
- `.dockerignore` (excludes `.env`, secrets, `.git`, caches, tests/, docs, IDE files)

**Security (commit 4876e9f)**
- `Dockerfile` non-root user (UID 1000, appuser) in runtime stage
- `Dockerfile` `COPY --chown` for proper file ownership
- `Dockerfile` `USER appuser` before CMD (was running as root)
- `docker-compose.yml` healthcheck on app service (curl /health, 30s interval)

**Setup automation (commit 43998b6)**
- `scripts/setup_env.py` auto-generates `SECRET_KEY` using `secrets.token_urlsafe(32)` (43-char key, 32+ char requirement)
- `scripts/setup_env.py` preserves existing `SECRET_KEY` if user chooses to keep it
- `scripts/check_env.py` `SECRET_KEY` added to REQUIRED list (now validated)

### Removed

- (없음)

---

## [0.1.0] - 2026-07-17

### Added
- 초기 프로젝트 부트스트랩 (Orchestra-FI-Stock 템플릿 기반)
- 78 파일, 6,953 라인 (CHANGELOG.md, HOWTO_USE.md, RUNBOOK.md, AGENT_GUIDELINES.md, AGENTS.md, README.md, DEVLOG.md, pyproject.toml, scripts/, agent_knowledge/)
- GitHub 원격 저장소: `minystory/AutoResearch-Stock` (private)
