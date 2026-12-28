# AutoResearchStock — AI 에이전트 개발 지침서

> **대상 독자**: 이 프로젝트를 수정하는 모든 코딩 AI / 자율 에이전트
> **작성 기준일**: 2026-07-17
> **최우선 원칙**: 이 문서에 명시된 설계 원칙과 경계를 지키지 않으면 **운영 중인 시스템에 직접 장애/손실이 발생할 수 있습니다.**

---

## P0 규칙 (절대 위반 불가) — Orchestra-FI-Crypto 규칙 차용

> 다음 규칙은 **절대 위반 불가**입니다. 위반 시 즉시 수정하고 사용자에게 보고하십시오.

| # | 규칙 | 검증 방법 |
|:-:|:-----|:----------|
| **P0-1** | **타입 억제 금지** — `as any`, `@ts-ignore`, `@ts-expect-error`, `# type: ignore[...]` 남용 금지 (mypy 오류 회피 목적 사용 금지) | `mypy src/` 0 errors, `ruff check` 0 errors |
| **P0-2** | **빈 catch 블록 금지** — `except: pass`, `except: ...` 형태의 빈 에러 처리 금지. 최소한 로깅 필요 | 코드 리뷰 |
| **P0-3** | **시크릿 커밋 금지** — `.env`, `auth.json`, `*.pem`, `*.key`, API 토큰 파일 Git 커밋 불가. 로그/출력에도 노출 금지 | `git status` + `scripts/check_env.py` + pre-commit `detect-private-key` |
| **P0-4** | **기존 테스트 삭제/비활성화 금지** — 실패 테스트를 삭제하거나 `@pytest.skip`/`@pytest.mark.skip`으로 우회하여 "통과" 처리 금지. 실패 테스트는 **고치는 것**이 유일한 선택 | `pytest tests/` 0 skipped (의도적 skip 제외) |
| **P0-5** | **버그 수정과 리팩토링 동시 수행 금지** — 각각 별도 커밋으로 분리. 리뷰 추적성 보장 | git log 검증 |
| **P0-6** | **모든 에러 보고 필수** — 현재 작업과 직접 관련 없더라도 발견한 모든 LSP 에러, 타입 오류, 테스트 실패, 린트 경고를 사용자에게 반드시 보고. 숨기거나 무시하고 진행 불가 | 작업 종료 시 발견된 모든 이슈 보고 |
| **P0-7** | **코드 주석 한국어 작성** — 소스코드 주석(`#`, `//`, `/* */`, docstring)은 한국어로 작성. 단, 파일 경로, 명령어, API/라이브러리명, 식별자(함수/클래스/변수명)는 영문 유지 | 코드 리뷰 |
| **P0-8** | **GitNexus Impact 분석 필수** (인덱싱된 프로젝트) — 심볼/함수/클래스 수정 전 `gitnexus_impact` 실행. 영향받는 호출자/실행 흐름 파악 후 변경 | `gitnexus_impact` 호출 이력 |
| **P0-9** | **사용자 응답 한국어 전용** — 사용자에게 보이는 모든 설명·요약·질문·보고는 한국어(존댓말)로 작성. 외국어 단어 혼용 금지. 단, 소스코드·파일 경로·명령어·API/라이브러리명·에러 원문 인용은 영문 유지 | 코드 리뷰 |
| **P0-10** | **진입 지표 비의존 청산 (`CCI` 청산 절대 금지)** — 매수 체결 이후 청산(Exit) 단계에는 `CCI9` 등 **매수 진입에 사용한 어떤 진입 지표·신호도 사용하지 않는다**. 진입과 청산은 완전히 직교 분리하며, 청산은 가격·`ATR`·거래량·`Donchian`만 사용(동결 레거시 `cci_tuned_fr_b60_*` 제외) | 청산 정책·코드 리뷰 |
| **P0-11** | **청산 2분리 원칙 (수익 청산 vs 손실 청산 엄격 분리)** — 모든 신규·개선 청산 로직은 **① 손실 청산(최소 손실 방어)**과 **② 수익 청산(최대 이익 회수)** 2가지로 엄격히 분리한다. 손실 청산(시간손절 포함)이 수익권 포지션을 침범해 조기 청산해서는 안 된다 | 청산 정책·코드 리뷰 |

> **참고**: 위 P0 규칙은 `D:\Agent Project\Orchestra-FI-Crypto\.opencode\rules.md` §1에서 차용, AutoResearchStock 컨텍스트에 맞게 적응.

---

## P0-A 인증키(API Key) 관리 원칙 — **매우 중요**

> 이 섹션은 **2026-07-17 PAT 노출 사건** 직후 강화되었습니다. 이 사건이 다시 발생하지 않도록 모든 AI 에이전트는 아래 원칙을 **엄격히** 준수해야 합니다.

### 절대 금지

1. **인증키를 채팅/터미널/로그에 직접 입력하거나 노출하지 않는다**
2. **`.env`의 `GITHUB_TOKEN`, `LLM_API_KEY_*`, `TELEGRAM_BOT_TOKEN`, `POSTGRES_PASSWORD` 등을 읽거나 출력하지 않는다**
3. **인증키 값을 코드, 주석, 로그, GitHub Issues, GitHub PR, Discord 등에 기록하지 않는다**
4. **노출된 것으로 의심되는 키는 즉시 사용자에게 보고하고, 임의로 재발급/교체하지 않는다**

### 필수 절차 (인증키 관련 작업 시)

```
1. 현재 상태 보고 → 어떤 키가 어디에 있고 무엇이 문제인지 사용자에게 설명
2. 변경 제안 → 무엇을 어떻게 바꾸려는지 명확히 제시
3. 사용자 승인 대기 → 명시적 승인("ok", "진행", "수정해")을 받기 전까지 절대 수정 금지
4. 수정 및 검증 → 승인 후 수정, 동기화 상태 보고
5. 로그/출력 정리 → 키 관련 값이 어디에도 출력되지 않았는지 확인
```

**예외 없음**: 인증키가 "틀렸다", "만료되었다"고 판단되어도 에이전트 임의로 교체 불가. 항상 사용자에게 먼저 문의하고 지시를 받을 것.

### 2026-07-17 사건 교훈 (반드시 숙지)

- **GitHub PAT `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`가 채팅에 노출됨**
- 해당 PAT로 **22개 커밋이 푸시됨** (f395bf6 ~ c68c1d4, 5시간 + 알파)
- 노출된 PAT는 **현재도 유효** (사용자가 폐기하지 않음)
- **교훈**: PAT, API 키, 토큰은 **절대** 채팅에 입력하지 말 것. PowerShell 환경변수에만 설정: `$env:GH_TOKEN = "ghp_..."`
- 자세한 내용: `SECURITY.md`

### 관련 파일 위치 (절대 커밋 금지)

- `~/.local/share/opencode/auth.json` (OpenCode 인증)
- `.env` (프로젝트 환경변수, git 추적 제외)
- `.opencode/opencode.json`의 `mcp` 섹션에서 환경변수 참조

### 민감 정보 마스킹 규칙 (MUST)

**모든 민감 정보는 프롬프트, 코드, 로그, 출력에 표시할 때 반드시 `******`로 치환한다.**

| 대상 | 예시 | 마스킹 |
|------|------|--------|
| API 키 / 토큰 | `KIS_APP_KEY=PSUV1hOvL...` | `KIS_APP_KEY=******` |
| 암호 / 비밀번호 | `POSTGRES_PASSWORD=NfNd...` | `POSTGRES_PASSWORD=******` |
| 계좌번호 | `50189648-01` | `******-01` |
| PAT / Access Token | `ghp_xxxxxxxxxxxx` | `ghp_******` |
| 개인 식별 정보 | 이메일, 전화번호 등 | `******` |

```python
# ✅ 올바른 예 — 민감값 마스킹
logger.info("KIS 연결: app_key=%s", "******")

# ❌ 금지 — 실제 키/암호 노출
logger.info("KIS 연결: app_key=%s", settings.kis_app_key)
```

> **예외 없음**: 디버깅 목적으로도 실제 값을 출력하지 않는다. 마스킹된 값만 사용한다.

---

## 데이터 수집·외부 API 호출 규칙 (MANDATORY — ADR-038)

> 정본: `docs/research/data-collection-rule-20261220.md` / `docs/decisions/ADR-038.md`

- 외부 API 수집(OpenDART·KIS·KRX/Naver 보조 포함)은 **운영자 승인 후** 실행하고, 데이터 수집 단계에서 OOS(`2024+`) 수익률·자산곡선을 열람하지 않는다.
- **OpenDART**: 일일 안전 상한 `18,000`회를 `DailyCallLedger`(`src/collector/dart_quota.py`) 또는 `dart.api_call_log`로 실제 HTTP 시도마다 카운트한다. 상한 도달 시 즉시 중단하고 체크포인트를 보존한다. `HTTP 429`는 재시도 금지(`DartRateLimitError`), `status=020`은 재시도 금지(`DartQuotaApiError`). 전역 rate limiter(또는 최소 `0.5s` 간격)를 경유한다.
- **KIS**: 모든 호출은 `KisCallGate`(`0.35s` 간격 + `0~0.15s` 지터, 일 `20,000`회 상한, 스로틀 `5s`/차단 `300s` 쿨다운)를 필수 경유한다.
- **보안(P0-A)**: API 키·DB 비밀번호는 환경변수에서만 읽고 로그·원장·manifest·채팅·에러 메시지에 기록하지 않는다.
- **감사**: 수집 전 예상 호출 수, 수집 후 실제 호출 수·커버리지·SHA-256 manifest·IS 보존/PIT 무결성 검증 결과를 문서(`DEVLOG.md`, `docs/research/`)에 남긴다.

---

## 가설 생성 규칙 (MANDATORY — ADR-039)

- 신규 가설은 모두 **`CCI9` 기반 진입 신호 + 추가 요소** 형태로만 생성한다(`docs/research/hypothesis-generation-rule-20261220.md`).
- **매수 이후 청산은 진입 지표에 비의존한다 (`P0-10`)**: `CCI`는 현재 진입 테스트 지표 중 하나일 뿐 향후 다른 진입 지표·전략이 적용될 수 있으며, **매수 진입에 사용했던 어떤 지표도 매수 이후 청산 로직에는 불필요하며 사용하지 않는다**. 진입 모듈과 청산 모듈은 완전히 직교 분리해 공통 기계적 청산(`TrendTrailingExitPolicy`, 손실/수익 2분리)만 적용한다(동결 레거시 `cci_tuned_fr_b60_*` 제외).
- **청산은 수익 청산 · 손실 청산 2가지로 반드시 분리한다 (`P0-11`)**: 손실 방어 규칙(손절·투매방어·정체손절)과 수익 회수 규칙(초기 수익 보호·트레일링·익절)의 경계를 엄격히 분리하며, 손실 청산 로직이 수익 포지션을 침범하지 않도록 설계한다.
- 기존 생성 가설(`H-001`~`H-025` 및 Step0 NOGO 트랙)은 제외하며 재사용·재명명·파라미터 변경을 금지한다. 신규 ID는 `H-026`부터 부여한다.
- 사전 등록 전 Step0(0-trial, IS 봉인) 리뷰와 `ADR-037`·`ADR-038`·`oos-policy-20261205.md` 준수가 필수다.

---

## 절대 수정 금지 파일 (DO NOT TOUCH) — AutoResearchStock

> **운영팀(사람)의 명시적 승인 없이 절대 수정하지 마십시오.**

### 파일 단위 보호

| 파일 | 이유 |
|------|------|
| `src/main.py` | FastAPI 앱 진입점 — 엔드포인트 변경은 API 계약 파괴 |
| `src/core/settings.py` | pydantic-settings 기반 설정 — DB_URL 검증, DB 호환성 검증 |
| `docker-compose.yml` | 4개 서비스 (db, app, grafana, portainer) 정의. healthcheck, volumes, network |
| `Dockerfile` | 비-root user(UID 1000), multi-stage build, healthcheck |
| `.env.example` | 21개 환경변수 템플릿. 추가 시 `scripts/check_env.py`도 업데이트 필수 |
| `pyproject.toml` | 의존성, dev 도구, pytest/mypy/ruff 설정. 변경 시 poetry export 재실행 |
| `.opencode/opencode.json` | MCP 4개 등록 (gitnexus, filesystem, playwright, sequential-thinking) |
| `.github/workflows/ci.yml` | CI 파이프라인 (ruff + mypy + pytest). 변경 시 PR 검증 영향 |

### 로직 단위 보호

```python
# 🔴 src/main.py의 이 패턴은 절대 제거하거나 우회하지 마십시오
async def ready() -> ReadinessResponse:
    """Readiness check - DB 연결 검증이 핵심"""
    settings = get_settings()
    db_ok = checks.get("db_url_set") == "ok" and checks.get("db_reachable") == "ok"
    overall = "ready" if db_ok else "not_ready"

# 🔴 src/core/settings.py의 field_validator는 절대 제거 금지
@field_validator("db_url")
@classmethod
def validate_db_url(cls, v: str) -> str:
    """DB_URL 형식 검증 — asyncpg 호환성 보장"""
    if not v or "postgresql" not in v:
        raise ValueError("DB_URL must be a valid PostgreSQL connection string")
    return v

# 🔴 check_env.py의 REQUIRED 목록은 절대 축소 금지
REQUIRED = [
    "TZ", "POSTGRES_PASSWORD", "DB_URL",
    "GRAFANA_SERVICE_ACCOUNT_TOKEN", "GITHUB_TOKEN",
    # ... (전체 목록 유지)
]
```

### 환경별 보호 규칙

- **production 환경** (APP_ENV=production): DEBUG=False 필수, CORS origins 제한, KILL_SWITCH=True
- **staging 환경** (APP_ENV=staging): DEBUG=False, 테스트 데이터 사용
- **development 환경** (APP_ENV=development): DEBUG=True, 모든 기능 활성화

> **참고**: DO NOT TOUCH 파일 목록은 Orchestra-FI-Crypto의 §4를 차용, AutoResearchStock 컨텍스트에 맞게 적응.

---

## 설계 원칙 (변경 불가) — P3 적용

### 원칙 1: 환경변수 기반 Feature Flag

```python
# ✅ 올바른 패턴 — settings.py 에 추가
new_feature_enabled: bool = Field(default=False, alias="NEW_FEATURE_ENABLED")

# ✅ main.py 에서 사용
if settings.new_feature_enabled:
    ...
```

### 원칙 2: DB 스키마 변경 = Alembic 마이그레이션 필수

`src/core/settings.py` 또는 SQLAlchemy 모델 변경 시 반드시 Alembic 마이그레이션 파일을 함께 커밋.

### 원칙 3: 모든 새 기능은 3단계 통합 패턴

```
1. settings.py에 feature flag + 파라미터 추가 (기본 false/보수적 값)
2. main.py에 1~3개의 통합 포인트 삽입 (fail-fast 원칙)
3. Feature flag=false에서 기존 동작 100% 유지 (회귀 금지)
```

### 원칙 4: 비동기 + Pydantic v2

- 모든 I/O는 `async/await` (asyncpg, httpx, structlog)
- 요청/응답 모델은 `pydantic.BaseModel` 상속
- `Field(..., description="...")` 으로 OpenAPI 문서화

### 원칙 5: 구조화 로깅 (structlog)

```python
# ✅ JSON 로깅 (운영 환경)
logger.info("user_action", user_id=123, action="login", ip="1.2.3.4")

# ❌ print 사용 금지
print("User logged in")
```

### 최우선 목표 (2026-09-29 사용자 선언 — S-003 검증보다 우선)

1. **측정 가능하고 재현 가능한 시스템 설계** — 모든 주장은 수치로 측정한다 (테스트·로그·실행 기록). 동일 입력은 동일 출력을 낸다 (수기 개입 없는 루프, 기록 해시 추적).
2. **수익 실현을 추구하며 투자의 지속성을 유지하는 전략** — 미실현 평가가 아닌 비용 차감 후 실현 손익을 기준으로 판단한다. 지속성은 리스크 한도·과집중 방지·손실 생존 가능성으로 유지한다.

---

## 0. 읽기 전 필수 사항

이 시스템은 **AI-driven quantitative stock trading system for Korean markets (AutoResearchStock)** 입니다.
아래 지침은 전체 코드베이스 전반에 적용됩니다.

```
⛔ 금지: 이 문서를 읽지 않고 핵심 파일을 수정하는 행위
⛔ 금지: "작동할 것 같으니" 추측으로 중요 파라미터 변경
⛔ 금지: 안전 장치(Failsafe/Circuit Breaker)를 우회하거나 비활성화하는 코드 작성
✅ 허용: 새 기능은 반드시 feature flag(env 변수)로 on/off 가능하게 구현
✅ 허용: 모든 변경은 기존 테스트 통과 후 제출
```

---

## 1. 프로젝트 전체 구조 맵

```
├── src/                         ← 🔴 핵심 애플리케이션 코드 (최고 보호 영역)
│   └── ...
│
├── services/                    ← 🟡 마이크로서비스 (독립 실행)
│   └── ...
│
├── libs/                        ← 🟢 공유 라이브러리 (상대적으로 자유)
│   └── ...
│
├── scripts/                     ← 유틸리티 스크립트
│   └── ...
│
├── tests/                       ← 테스트 코드
│   ├── unit/
│   └── integration/
│
├── docs/                        ← 문서
│   ├── decisions/               ← ADR
│   └── ...
│
├── agent_knowledge/             ← LLM Wiki (Karpathy Pattern)
│   └── WIKI_INDEX.md
│
├── .env                         ← 🔴 절대 Git 커밋 금지. 중요 설정 포함
├── .env.example                 ← 설정 레퍼런스 (커밋 허용)
└── AGENT_GUIDELINES.md          ← 이 파일
```

---

## 2. 절대 수정 금지 목록 (DO NOT TOUCH)

아래 항목은 **운영팀(사람)의 명시적 승인 없이 절대 수정하지 마십시오.**

### 2-1. 파일 단위 보호

src/core/settings.py — 설정 관리 모듈

### 2-2. 로직 단위 보호

```python
# 🔴 이 패턴은 절대 제거하거나 우회하지 마십시오
# 프로젝트별 Critical Logic Pattern 을 여기에 정의
```

---

## 3. 시스템 핵심 설계 원칙 (변경 불가)

### 원칙 1: Feature Flag 기반 롤아웃

모든 새 기능은 `settings.py`에 `bool` 필드를 추가하고 `.env`로 제어해야 합니다.

```python
# ✅ 올바른 패턴 — settings.py 에 추가
new_feature_enabled: bool = Field(default=False, alias="NEW_FEATURE_ENABLED")

# ✅ main.py 에서 사용
if settings.new_feature_enabled:
    ...
```

### 원칙 2: DB 스키마 변경 = 마이그레이션 필수

DB 모델을 수정하면 반드시 마이그레이션을 생성하고 함께 커밋해야 합니다.

### 원칙 3: 모든 새 기능은 3단계 통합 패턴 준수

새 기능은 반드시 아래 3가지를 모두 충족해야 합니다:

```
1. settings.py에 feature flag + 파라미터 추가 (기본 false/보수적 값)
2. main 로직에 1~3개의 통합 포인트 삽입 (fail-fast 원칙)
3. Feature flag=false에서 기존 동작 100% 유지 (회귀 금지)
```

---

## 4. 도메인 지식 (수정 시 필독)

> **최종 업데이트**: 2026-07-17

이 시스템은 AI 기반 정량 트레이딩 애플리케이션을 위한 **인프라/오케스트레이션 시스템**입니다. 핵심 구성:

- **컨테이너 오케스트레이션**: Docker Compose — PostgreSQL, Grafana, Portainer 컨테이너 통합 관리
- **데이터 저장소**: PostgreSQL (docker-compose 네트워크, `psycopg` 동기 드라이버 — `DB_URL` 참조)
- **모니터링 대시보드**: Grafana + Prometheus (Service Account Token 기반 인증 — `GRAFANA_SERVICE_ACCOUNT_TOKEN`)
- **컨테이너 관리 UI**: Portainer 웹 인터페이스 (`PORTAINER_DOMAIN`)
- **알림 시스템**: Telegram Bot (메인 알림 + 헬스체커 전용 분리 — `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TELEGRAM_CHAT_ID_CHECKER`)
- **AI/LLM 통합**: 운영/개발 환경 분리 (`LLM_API_KEY_OPS`, `LLM_API_KEY_DEV`)
- **NAS 연동**: 개인 서버 SSH 접속 + Wiki MCP 연동 (`NAS_SSH_*`, `NAS_DOMAIN`, `NAS_MCP_URL`)
- **GitHub 연동**: PAT 기반 (`GITHUB_TOKEN`)
- **시간대**: `Asia/Seoul` 기본

---

## 5. 주요 설정 파라미터 현황 및 수정 가이드

### 5-1. 현재 운영값

| 변수명 | 기본값 | 설명 |
|--------|--------|------|
| `TZ` | `Asia/Seoul` | 시스템 시간대 |
| `POSTGRES_PASSWORD` | (필수) | PostgreSQL 비밀번호 (docker-compose 컨테이너 시작 시 사용) |
| `DB_URL` | `postgresql+psycopg://...` | DB 접속 주소 (docker-compose 네트워크 기준) |
| `DB_HOST_PORT` | `5432` | 호스트에서 접근할 DB 포트 |
| `GRAFANA_HOST_PORT` | `3000` | Grafana 웹 UI 포트 |
| `GRAFANA_SERVICE_ACCOUNT_TOKEN` | (필수) | Grafana Service Account Token (Prometheus 데이터소스 인증) |
| `GITHUB_TOKEN` | (필수) | GitHub Personal Access Token (repo, workflow scope) |
| `TELEGRAM_BOT_TOKEN` | (필수) | Telegram Bot Token (@BotFather 발급) |
| `TELEGRAM_CHAT_ID` | (필수) | 메인 알림 수신 Chat ID |
| `TELEGRAM_CHAT_ID_CHECKER` | (선택) | 헬스체커 전용 Chat ID |
| `LLM_API_KEY_OPS` | (필수) | 운영 환경용 LLM API Key |
| `LLM_API_KEY_DEV` | (필수) | 개발 환경용 LLM API Key |
| `NAS_SSH_HOST` | (필수) | NAS SSH 호스트 |
| `NAS_SSH_PORT` | `22` | NAS SSH 포트 |
| `NAS_SSH_USER` | (필수) | NAS SSH 사용자 |
| `NAS_SSH_PASSWORD` | (필수) | NAS SSH 비밀번호 |
| `NAS_DOMAIN` | (필수) | NAS 외부 접근 도메인 |
| `NAS_MCP_URL` | (필수) | NAS MCP 서버 URL (Wiki 연동) |
| `PORTAINER_DOMAIN` | (필수) | Portainer 웹 UI 도메인 |
| `PORTAINER_USER` | (필수) | Portainer 관리자 계정 |
| `PORTAINER_PASSWORD` | (필수) | Portainer 관리자 비밀번호 |

> **규칙**: 설정 파라미터는 **소스 코드가 아닌 `.env` 파일로만** 조정합니다.
> `settings.py`의 기본값은 "코드 안전망"이며 운영은 항상 `.env`가 우선합니다.

### 5-2. 파라미터 수정 시 사이드 이펙트 체크리스트

- `TZ` 변경 시: 모든 timestamp/log/Cron 작업의 시간대 기준이 변경. Asia/Seoul 외 시간대 사용 시 일광절약시간 처리 확인
- `POSTGRES_PASSWORD` / `DB_URL` 변경 시: docker-compose down & up 필요. 기존 DB 데이터가 호환되지 않으면 마이그레이션 필요
- `DB_HOST_PORT` 변경 시: 호스트의 다른 서비스가 해당 포트를 사용 중인지 확인. 충돌 시 컨테이너 시작 실패
- `GRAFANA_HOST_PORT` 변경 시: 브라우저 접속 URL이 변경됨. 방화벽/리버스 프록시 설정 확인
- `GRAFANA_SERVICE_ACCOUNT_TOKEN` 변경 시: Grafana 컨테이너 재시작 필요. Prometheus 데이터소스 재인증 필요
- `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` 변경 시: 알림 수신 대상 즉시 변경. 헬스체크 테스트로 확인 권장
- `LLM_API_KEY_OPS` / `LLM_API_KEY_DEV` 변경 시: AI 모델 호출이 새 키로 전환. 사용량 한도/quota 즉시 적용
- `NAS_SSH_PASSWORD` 변경 시: NAS 백업/동기화 작업 실패 가능. SSH 키 방식으로 전환 권장
- `NAS_MCP_URL` 변경 시: Wiki/지식 베이스 연동 즉시 중단/복구. MCP 클라이언트 재시작 필요
- `PORTAINER_PASSWORD` 변경 시: Portainer 웹 UI 재로그인 필요. 2FA 활성화 여부 확인

---

## 6. 서브시스템 이해

## 서브시스템 A: Database (PostgreSQL via Docker Compose)

### 역할
- Docker Compose로 PostgreSQL 컨테이너 실행
- `DB_URL` (psycopg 동기 드라이버) 기반 DB 접속
- 트레이딩 데이터, 설정, 로그 저장
- `POSTGRES_PASSWORD`로 컨테이너 초기화 시 비밀번호 설정
- `DB_HOST_PORT`로 호스트 포트 매핑 (기본 5432)
- 스키마 마이그레이션 (alembic 등) 관리

## 서브시스템 B: Monitoring (Grafana + Prometheus)

### 역할
- Grafana 웹 UI를 통한 메트릭 대시보드 제공 (`GRAFANA_HOST_PORT=3000`)
- Prometheus 데이터소스에서 시계열 메트릭 수집
- `GRAFANA_SERVICE_ACCOUNT_TOKEN` 기반 API 인증
- 시스템 헬스, 트레이딩 성능, DB 메트릭 시각화
- 알림 규칙(Alert Rules) 설정 가능

## 서브시스템 C: Container Management (Portainer)

### 역할
- Portainer 웹 UI를 통한 Docker 컨테이너/이미지/볼륨 관리
- `PORTAINER_DOMAIN`으로 외부 접근
- 컨테이너 시작/중지/재시작/로그 확인
- docker-compose 스택 배포/업데이트
- 사용자/팀 권한 관리

## 서브시스템 D: Notifications (Telegram Bot)

### 역할
- `TELEGRAM_BOT_TOKEN` 기반 Bot API 호출
- `TELEGRAM_CHAT_ID`로 메인 알림 채널
- `TELEGRAM_CHAT_ID_CHECKER`로 헬스체크 전용 채널 (선택)
- 트레이딩 시그널, 시스템 알림, 장애 알림 발송
- 명령어 핸들러를 통한 원격 시스템 제어 (선택)

## 서브시스템 E: AI/LLM Integration

### 역할
- `LLM_API_KEY_OPS` (운영) / `LLM_API_KEY_DEV` (개발) 환경 분리
- OpenAI, Anthropic 등 LLM API 호출
- 시장 분석, 감성 분석, 전략 신호 생성
- 토큰 사용량 모니터링 및 quota 관리
- API 장애 시 fallback 전략

## 서브시스템 F: NAS Integration (개인 서버)

### 역할
- `NAS_SSH_*` 자격증명으로 NAS 백업/동기화
- `NAS_DOMAIN` (https://minystory.com) 외부 접근
- `NAS_MCP_URL` (https://wikimcp.minystory.com/mcp) Wiki/지식 베이스 연동
- agent_knowledge/, DEVLOG.md, 설정 파일 백업
- SSH 키 방식 인증 전환 권장 (비밀번호 보안 강화)

---

## 7. 테스트 및 검증 필수 절차

### 7-0. ⚠️ 코드 수정 전 체크 (가장 먼저)

```
1. 수정할 파일이 §2 "절대 수정 금지 목록"에 있는지 확인
2. 설정 파라미터 변경이면 .env로만 조정 (소스 코드 수정 금지)
3. 아키텍처/설계 변경이면 docs/decisions/ADR-NNN.md 작성 준비
```

### 7-1. 코드 수정 후 필수 실행 순서

```bash
# ① DEVLOG.md 기록 (가장 먼저, 코드 수정 완료 즉시)
#    → DEVLOG.md 맨 위에 오늘 날짜 항목 추가 (서식은 .opencode/rules.md §2 참조)

# ② 린팅 및 타입 검사
ruff check src/
mypy src/

# ③ 단위 테스트
pytest tests/ -v
```

### 7-2. DEVLOG.md 기록 서식

**현재 검증 상태** (2026-06-06 기준):
- ruff: 0 error ✅
- mypy (src/): 0 error ✅
- pytest: N passed ✅

`DEVLOG.md` 맨 위에 아래 서식으로 추가합니다.

```markdown
---
## [YYYY-MM-DD] 작업자: {AI 모델명 또는 개발자명}

### 변경 파일
- `경로/파일명` — 변경 내용 한 줄 요약

### 작업 내용 (What)
무엇을 변경했는지 서술형으로 기술.

### 작업 이유 (Why)
왜 이 변경이 필요했는지. 어떤 문제를 해결하는지.
관련 ADR이 있으면 참조: ADR-NNN

### 사이드 이펙트 검토
- [ ] 영향 확인
- [ ] Feature flag 적용 여부
- [ ] 테스트 추가 여부
- [ ] AGENT_GUIDELINES.md 업데이트 필요 여부

### 미완료 / 다음 작업
- 후속 AI 또는 개발자가 이어받아야 할 작업 목록

---
```

### 7-3. ADR 작성 기준 (언제 써야 하나)

아래 변경 시 `docs/decisions/ADR-NNN.md` 생성 **필수**:

```
✅ ADR 필요:
  - 핵심 비즈니스 로직 변경
  - 설정 파라미터 기본값 변경
  - 새 모듈/서비스 추가
  - DB 스키마 변경
  - API 계약/인터페이스 변경
  - 아키텍처 결정

❌ ADR 불필요:
  - 버그 수정 (로직 변경 없는)
  - 로그 메시지·주석 수정
  - 테스트 추가
  - 문서 업데이트
```

ADR 서식은 `docs/decisions/ADR-000-template.md` 참조.

### 7-4. 새 설정 파라미터 추가 절차

```
1. docs/decisions/ADR-NNN.md 작성 (왜 이 파라미터가 필요한가)
2. settings.py에 Field 추가 (기본값은 현재 동작을 변경하지 않는 값으로)
3. .env.example에 변수명 + 설명 주석 추가
4. 해당 로직 구현 (feature flag로 비활성화 상태 유지)
5. tests/ 에 단위 테스트 추가
6. DEVLOG.md에 작업 기록
7. 충분한 검증 후 .env에서 활성화
```

### 7-5. 구현 완료 후 독립 리뷰 (MANDATORY)

구현 완료를 보고하기 전에 **독립 리뷰**를 반드시 수행한다. 리뷰는 구현과 분리된 read-only 에이전트가 수행한다.

- **OMO(OpenCode) 환경**: `review work` 트리거로 게이트 리뷰 실행 (목표 검증·코드 품질·보안·QA 실행 병렬, 전 항목 통과 필요).
- **그 외 하네스**(Claude Code / Codex / Copilot): `oracle-reviewer` 스킬 또는 oracle 서브에이전트로 동일 기준 리뷰.
- **판정 기준**: CRITICAL / HIGH **0건**이어야 완료로 인정. REQUEST_CHANGES 시 수정 후 재리뷰.
- 리뷰 결과(발견 요약 + 판정)를 DEVLOG.md에 기록한다.

### 7-6. 민감정보 보호 — 하드코딩·외부 노출 금지 (MANDATORY)

민감한 **개인정보**(실명·연락처·이메일·계좌번호 등)와 **서버정보**(호스트·IP·도메인·포트·계정·경로 등)는 다음을 반드시 준수한다.

- **하드코딩 금지**: 코드·설정·테스트·주석·문서 어디에도 실제 값을 직접 기입하지 않는다. 환경변수(`.env`) 또는 안전한 시크릿 저장소를 통해서만 참조한다.
- **외부 노출 절대 금지**: 커밋·PR·이슈·위키 등 GitHub 및 외부 서비스에 어떤 형태로도 노출하지 않는다. 로그·DEVLOG·스크린샷·에러 메시지에도 실제 값을 남기지 않는다 (마스킹 규칙 준수).
- **노출 발생/의심 시**: 작업을 중단하고 즉시 사용자에게 보고한다. 임의로 재발급·교체하지 않는다 (§P0-A 인증키 조항과 동일 절차).

---

## 8. 절대 하지 말아야 할 행동 목록

```
⛔ 중요 환경변수를 무시하고 테스트 실행
⛔ 안전 장치를 프로그래밍으로 해제하는 코드 추가
⛔ 설정 파라미터를 코드 레벨에서 하드코딩
⛔ DB 모델 수정 후 마이그레이션 없이 배포
⛔ 예외 처리 블록 축소 또는 제거
⛔ 민감 정보(API키, 패스워드)를 로그에 출력
⛔ .env 파일을 Git에 추가하거나 로그에 출력
⛔ V2 전략 엔진 개발 규칙 위반 (AGENT_GUIDELINES.md §13 참조)
```

---

## 9. 트러블슈팅 빠른 참조

| 증상 | 원인 | 확인 위치 |
|------|------|-----------|
| Docker 컨테이너 시작 실패 (`port is already allocated`) | `DB_HOST_PORT` 또는 `GRAFANA_HOST_PORT` 충돌 | `docker ps` 로 점유 중인 포트 확인. `netstat -ano` 로 프로세스 추적 |
| PostgreSQL 컨테이너 반복 재시작 | `POSTGRES_PASSWORD` 미설정 또는 볼륨 권한 문제 | `docker logs <pg-container>` 확인. `POSTGRES_PASSWORD` 환경변수 주입 여부 검증 |
| `DB_URL` 연결 실패 (`connection refused` / `password authentication failed`) | `DB_URL` 형식 오류, 비밀번호 불일치, 컨테이너 미실행 | `docker ps` 로 postgres 컨테이너 상태 확인. `DB_URL`의 user/pass/host/port 일치 여부 검증 |
| Grafana 데이터소스 "Unauthorized" | `GRAFANA_SERVICE_ACCOUNT_TOKEN` 만료 또는 scope 부족 | Grafana UI → Administration → Service Accounts 에서 토큰 재발급. Prometheus 데이터소스 재연결 |
| Telegram Bot "chat not found" / "bot was blocked" | `TELEGRAM_CHAT_ID` 오류 또는 Bot 차단 | `curl https://api.telegram.org/bot<TOKEN>/getUpdates` 로 확인. Bot에게 메시지 보내 활성화 |
| NAS SSH 연결 실패 (`Permission denied` / `Connection timed out`) | `NAS_SSH_PASSWORD` 오류, 방화벽, SSH 서비스 중단 | `ssh -p <NAS_SSH_PORT> <NAS_SSH_USER>@<NAS_SSH_HOST>` 로 수동 접속 테스트. SSH 키 방식 전환 권장 |
| `NAS_MCP_URL` 404 / 인증 실패 | MCP 서버 중단 또는 URL 변경 | 브라우저로 `NAS_MCP_URL` 직접 접속. NAS 관리자에게 MCP 서버 상태 확인 |
| Portainer "Invalid credentials" | `PORTAINER_USER` / `PORTAINER_PASSWORD` 오류 | Portainer 초기화 후 5분 내 비밀번호 설정 필요. 잊어버린 경우 컨테이너 재초기화 |
| LLM API 401 / 429 (rate limit) | `LLM_API_KEY_*` 오류, 만료, quota 초과 | OpenAI/Anthropic 대시보드에서 API 키 상태 및 사용량 확인. 키 rotation |
| `git push` 시 401 Unauthorized | GitHub PAT 만료 또는 scope 부족 | GitHub Settings → Tokens에서 PAT 재발급, `repo` scope 포함 확인 |

---

## 10. 개발 환경 MCP 설정 — AI 에이전트용 참조

> **목적**: 이 섹션을 읽으면 모든 AI 에이전트가 현재 사용 가능한 MCP 서버를 이해하고,
> 어떤 작업에 어떤 서버를 호출해야 할지 판단할 수 있습니다.

### 10-1. MCP 서버 목록

| # | 서버 이름 | 제공 기능 | 소스 |
|---|-----------|----------|:---:|
| 1 | **codegraph** | 코드베이스 구조 분석 및 인덱싱 | 내장 |
| 2 | **context7** | 라이브러리/프레임워크 최신 문서 및 코드 예제 검색 | 내장 |
| 3 | **grep_app** | 100만+ 공개 GitHub 저장소에서 실제 코드 예제 검색 | 내장 |
| 4 | **knowledge** | 시맨틱 메모리 시스템 (recall, remember, forget 등) | 원격 |
| 5 | **lsp** | Language Server Protocol — 진단, 정의 이동, 참조 검색, 이름 변경 | 내장 |
| 6 | **playwright** | 브라우저 자동화 — 네비게이션, 클릭, 스크린샷, 폼 입력 | 로컬 |
| 7 | **sequential-thinking** | 구조적 사고 — 단계적 추론, 세션 관리, 사고 추적 | 로컬 |
| 8 | **websearch** | 웹 검색 및 웹 페이지 콘텐츠 가져오기 | 내장 |
| 9 | **kis-code-assistant** | KIS OpenAPI 문서 검색 + 샘플코드 제공 | npx |

> **KIS Trading MCP** (실제 매매/잔고조회)는 2026년 9월 공개 예정입니다.
> 공개 시 `.opencode/opencode.json`에 추가 등록하십시오.

> 내장 MCP는 별도 설정 없이 자동 연결됩니다.
> knowledge MCP는 `~/.config/opencode/opencode.json` 또는 `.opencode/opencode.json`에 설정합니다.
> playwright MCP는 `.opencode/opencode.json`에 설정되어 `npx @playwright/mcp@latest`로 자동 설치됩니다.
> sequential-thinking MCP는 `tools/mcp-sequential-thinking/`에 `git clone` 후 `uv pip install -e .` 로 설치해야 합니다.
> **GitNexus**는 프로젝트별로 CLI 설치 + 인덱싱 + MCP 등록이 필요합니다. `AGENTS.md` gitnexus 섹션과 `scripts/bootstrap.py` 실행 시 상태 진단을 참조하세요.
> 상세 도구 목록은 `agent_knowledge/wiki/mcp/MCP_INDEX.md` 참조.

---

## 11. 문의 및 승인 절차

이 지침서에 포함되지 않은 작업이나 "금지" 항목에 해당하는 변경이 필요한 경우:

1. **변경 목적 및 기대 효과**를 명시한 제안서 작성
2. **테스트 결과**와 함께 제출
3. **운영팀 사람(human operator)의 명시적 승인** 대기
4. 승인 후 **스테이징/검증 환경에서 충분한 테스트** 진행
5. 검증 완료 후 운영 적용

---

## 13. V2 전략 엔진 개발 규칙 (V2 가이드 §16~§20 적용)

이 규칙은 `docs/plans/새 폴더/AI 에이전트 기반 주식 자동매매 전략 엔진 개발 가이드.md` (이하 V2 가이드)의 AI 에이전트 관련 조항을 프로젝트 규칙으로 공식 적용한 것이다.

> 위반 시 V2 전략 엔진의 실험 결과가 즉시 무효화되며, 해당 변경을 기반으로 한 모든 백테스트 결론이 신뢰성을 잃는다.

### 13.1 임의의 전략 변경 금지 (V2 가이드 §16.1)

다음 변경은 사용자의 **명시적 승인** 없이 절대 금지한다:

```
❌ 진입 조건 추가/변경
❌ 기술적 지표 추가/제거/변경
❌ 전략 파라미터 값 변경
❌ 손절(stop-loss) 조건/값 변경
❌ 익절(take-profit) 조건/값 변경
❌ 포지션 사이징 방식/값 변경
❌ 비용 모델(commission/tax/slippage) 변경
❌ 체결 규칙(fill rule) 변경
❌ 청산 우선순위(exit priority) 변경
```

변경이 필요하다고 판단되면 **반드시 먼저 제안**하고 사용자의 승인을 받은 후에만 진행한다.

### 13.2 금지되는 AI 에이전트 행동 (V2 가이드 §17)

```
❌ 성과 개선을 위해 여러 조건을 한 번에 추가
❌ 백테스트 결과가 나쁘다고 파라미터 자동 조정
❌ 특정 종목만 제거하여 성과 개선
❌ 결과가 좋아질 때까지 반복 최적화
❌ 테스트 기간에 맞춰 조건 변경
❌ 비용 모델을 결과에 맞춰 변경
❌ 실패한 실험을 삭제 (실험 기록은 폐기 여부와 관계없이 보존)
❌ Baseline 덮어쓰기
```

### 13.3 변경 문서화 의무 (V2 가이드 §16.2)

모든 전략 엔진 변경은 다음 정보를 포함하여 문서화한다:

```
변경 파일:
    - 변경된 파일 경로 및 변경 요약

변경 내용:
    - 구체적인 변경 사항 (예: "CCI 조건 추가")

변경하지 않은 항목:
    - 명시적으로 변경하지 않은 레이어 목록 (비용/체결/포지션 사이징/청산 등)

가설:
    - 이 변경이 어떤 가설을 검증하는지 명확히 기술

검증 방법:
    - In-Sample 기간, Out-of-Sample 기간
    - PASS/FAIL 판정 기준
```

### 13.4 작업 루프 (V2 가이드 §16.3, §18)

전략 엔진 작업은 다음 순서를 엄격히 따른다:

```
1. 기존 테스트 실행 → 현재 Baseline 상태 확인
2. Baseline 결과 기록 (모든 지표 저장)
3. 코드 변경 (최소 단위, 한 가지 가설만)
4. 새 테스트 추가 (변경 검증)
5. 실험 실행 (백테스트)
6. 결과 분석 (IS vs OOS 비교)
7. 판정: 개선(PASS) → 보존 / 악화(FAIL) → 폐기
```

### 13.5 전략 개선 판정 기준 (V2 가이드 §15)

PASS (다음 조건 **모두** 충족):
- Out-of-Sample Net Return 개선
- Out-of-Sample Expectancy 개선
- Maximum Drawdown 악화 < 20%

FAIL (다음 중 **하나라도** 해당):
- In-Sample만 개선, Out-of-Sample 악화
- 거래 수 급감
- 특정 단일 종목이 전체 수익의 대부분을 차지

---

> **엔진 교체·튜닝 예외(`ADR-040`, 2026-12-20)**: 사용자 명시 승인에 따라 `trading_engine` V2 기본 엔진을 4계층 CCI 튜닝 엔진(`cci_tuned`)으로 교체·고도화하는 경우, `docs/decisions/ADR-040.md`의 Nested IS(`IS-Train 2016~2020` / `IS-Val 2021~2023`) 유한 Ablation 및 OOS 봉인 규율 하에 CCI 파라미터·실전 최소 확인 지표(`MA60`, `volume_ratio_20`, `close_position`, `ATR` 사이징) 튜닝을 허용한다.

## 12. Session End Trigger (세션 종료 트리거)

사용자가 "세션 종료" 라고 입력하면 아래 절차를 **모두 순서대로** 실행한 후 종료하십시오.

```
[1] save_session.py 실행
    → python scripts/save_session.py --summary "작업 내용 요약"
    → DEVLOG.md 업데이트 + git diff --stat + Wiki "Last Updated" 갱신
    → .env, .opencode-keys.enc, *.lock 자동 제외 → git commit + push

[2] agent_knowledge/wiki/ 갱신
    → 새 지식·결정·패턴이 있으면 해당 wiki 문서에 반영
    → 변경 유형: 새 기능, 아키텍처 변경, 버그 수정, 설정 변경

[3] sessions/session_latest.json 갱신
    → what_was_done, key_decisions(의도와 이유), failures(시도와 결과)
    → current_state: AI 모델·설정·활성 기능, 커밋 상태
    → 다음 AI가 이 파일 하나로 전체 컨텍스트 복원 가능해야 함

[4] git add agent_knowledge/ DEVLOG.md sessions/
    → wiki + DEVLOG + session 파일 추적

[5] git commit + git push
    → 모든 변경 사항 저장 및 원격 동기화

[6] powershell -File scripts/session_end.ps1 실행 (있을 경우)
    → 누락 항목 최종 확인
```

> 명령어 원본: `python scripts/save_session.py --summary "작업 내용 요약"` (1단계)
> 목적: 어떤 AI가 다음 세션을 시작하더라도 `sessions/session_latest.json` → 전체 컨텍스트 복원, `DEVLOG.md` → 작업 이력 파악, `agent_knowledge/wiki/` → 축적된 지식 활용 가능

---

*이 문서는 AutoResearchStock 프로젝트의 살아있는 지침서입니다.*
*시스템 구조가 변경되면 이 파일도 함께 업데이트해야 합니다.*
