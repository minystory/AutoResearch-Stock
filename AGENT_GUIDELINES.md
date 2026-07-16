# AutoResearchStock — AI 에이전트 개발 지침서

> **대상 독자**: 이 프로젝트를 수정하는 모든 코딩 AI / 자율 에이전트
> **작성 기준일**: 2026-07-17
> **최우선 원칙**: 이 문서에 명시된 설계 원칙과 경계를 지키지 않으면 **운영 중인 시스템에 직접 장애/손실이 발생할 수 있습니다.**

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


## 12. Session End Trigger (세션 종료 트리거)

사용자가 "세션 종료" 라고 입력하면 아래 명령어를 실행하십시오:

```bash
python scripts/save_session.py --summary "작업 내용 요약"
```

This single command performs:
1. DEVLOG.md update
2. git diff --stat analysis
3. Wiki documents "Last Updated" auto-update
4. .env, .opencode-keys.enc, *.lock auto-excluded
5. git commit + git push

---
*이 문서는 AutoResearchStock 프로젝트의 살아있는 지침서입니다.*
*시스템 구조가 변경되면 이 파일도 함께 업데이트해야 합니다.*
