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

이 시스템은 한국 시장(KOSPI/KOSDAQ + 한국 암호화폐 거래소)을 대상으로 AI 기반 정량 트레이딩 전략을 자동 실행하는 시스템입니다. 핵심 구성:

- **데이터 소스**: 한국투자증권(KIS) OPEN API, Upbit/Bithumb API, DART 전자공시
- **전략 라이브러리**: `agent_knowledge/shared/skills/` 내 30+ 트레이딩 스킬 (추세추종, 평균회귀, 듀얼모멘텀, 켈리 기준, 변동성 돌파 등)
- **리스크 관리**: 포지션 사이징, 손절, 일일 손실 한도, KILL_SWITCH
- **모니터링**: Prometheus 메트릭 + Telegram/Slack 알림
- **실행 모드**: `KIS_IS_PAPER_TRADING=True`로 모의투자, `False`로 실전투자

---

## 5. 주요 설정 파라미터 현황 및 수정 가이드

### 5-1. 현재 운영값

| 변수명 | 기본값 | 설명 |
|--------|--------|------|
| `APP_ENV` | `development` | 실행 환경 (development/staging/production) |
| `DEBUG` | `False` | 디버그 모드 (production에서는 반드시 False) |
| `LOG_LEVEL` | `INFO` | 로그 레벨 (DEBUG/INFO/WARNING/ERROR) |
| `DATABASE_URL` | `postgresql+asyncpg://...` | PostgreSQL 연결 URL (asyncpg 비동기 드라이버) |
| `DB_POOL_SIZE` | `10` | DB 연결 풀 크기 |
| `KIS_APP_KEY` | (필수) | 한국투자증권 OPEN API AppKey |
| `KIS_APP_SECRET` | (필수) | 한국투자증권 OPEN API AppSecret |
| `KIS_IS_PAPER_TRADING` | `True` | 모의투자 모드 (True=모의, False=실전) |
| `MAX_ORDER_AMOUNT` | `1000000` | 1회 주문 최대 금액 (KRW) |
| `MAX_DAILY_LOSS` | `2000000` | 일일 최대 손실 (KRW), 초과 시 자동 SAFE_MODE 전환 |
| `SAFE_MODE` | `False` | 안전 모드 (True=신규매수 금지, 청산만 허용) |
| `KILL_SWITCH` | `False` | 긴급 중단 (True=모든 주문 즉시 중단) |

> **규칙**: 설정 파라미터는 **소스 코드가 아닌 `.env` 파일로만** 조정합니다.
> `settings.py`의 기본값은 "코드 안전망"이며 운영은 항상 `.env`가 우선합니다.

### 5-2. 파라미터 수정 시 사이드 이펙트 체크리스트

- `APP_ENV` 변경 시: 로깅 레벨(DEBUG/INFO), DB 연결 풀 크기, 에러 핸들링 verbosity 변경
- `DATABASE_URL` 변경 시: 모든 DB 작업 대상 변경. 기존 DB의 스키마가 호환되지 않으면 alembic 마이그레이션 필요
- `KIS_IS_PAPER_TRADING` 변경 시: 모의↔실전 전환. **False로 변경 시 실제 자금 거래 발생 — 신중히 결정**
- `SAFE_MODE=True` 시: 신규 매수 주문 전부 거부, 청산 주문만 허용
- `KILL_SWITCH=True` 시: 모든 주문(매수/매도 포함) 즉시 중단. 운영팀 승인 없이 해제 금지
- `MAX_DAILY_LOSS` 초과 시: 자동으로 `SAFE_MODE=True`로 전환되며 Telegram/Slack 알림 발송
- `DB_POOL_SIZE` 증가 시: PostgreSQL `max_connections` 한도 확인 필요 (기본 100)

---

## 6. 서브시스템 이해

## 서브시스템 A: Data Ingestion (시세/데이터 수집)

### 역할
- 한국투자증권(KIS) OPEN API를 통한 실시간 시세 수집 (KOSPI/KOSDAQ/ETFs)
- Upbit/Bithumb API를 통한 암호화폐 시세 수집
- DART 전자공시 시스템에서 공시 정보 수집
- 수집 데이터는 PostgreSQL의 `market_data` 테이블에 저장
- 데이터 정합성 검증 및 누락 보정

## 서브시스템 B: Strategy Engine (전략 엔진)

### 역할
- `agent_knowledge/shared/skills/`의 트레이딩 전략 구현 (추세추종, 평균회귀, 듀얼모멘텀, 켈리 기준, 변동성 돌파 등 30+ 스킬)
- 시세/지표 데이터를 기반으로 매수/매도 시그널 생성
- 시그널은 주문 관리 서브시스템으로 전달
- 각 전략은 feature flag로 개별 활성화/비활성화

## 서브시스템 C: Order Management (주문 관리)

### 역할
- KIS API를 통한 주문 접수/수정/취소
- 모의투자/실전투자 모드 전환 처리
- 주문 체결 결과 추적 및 DB 저장
- `SAFE_MODE`/`KILL_SWITCH` 안전장치 연동
- 슬리피지 추적 및 리포팅

## 서브시스템 D: Risk Management (리스크 관리)

### 역할
- 포지션 사이징 계산 (켈리 기준, 고정 리스크, 유동성 조정 등)
- 일일 손실 한도 모니터링 (`MAX_DAILY_LOSS`)
- 손절/익절 자동 실행
- 이상 거래 탐지 및 알림
- 일일 거래 횟수 제한 (`MAX_DAILY_TRADES`)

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
| KIS API 401 Unauthorized 응답 | AppKey/Secret 오류 또는 토큰 만료 | `.env`의 `KIS_APP_KEY`, `KIS_APP_SECRET` 재확인. `KIS_IS_PAPER_TRADING`과 `KIS_BASE_URL`이 일치하는지 확인 |
| 주문이 "한도 초과"로 거부됨 | `MAX_ORDER_AMOUNT` 또는 계좌 잔고 부족 | `.env`의 `MAX_ORDER_AMOUNT` 값, 계좌 잔고, 포지션 크기 확인 |
| DB 연결 오류 (`asyncpg.exceptions.TooManyConnectionsError`) | DB 연결 풀 고갈 | `.env`의 `DB_POOL_SIZE` 감소, 장기 실행 쿼리 최적화, PostgreSQL `max_connections` 확인 |
| `MAX_DAILY_LOSS` 자동 발동 | 일일 손실 한도 초과 | `DEVLOG.md`에서 발동 시각 확인, 손실 원인 분석 후 `SAFE_MODE` 해제 여부 결정 |
| Telegram/Slack 알림 미수신 | 봇 토큰 오류 또는 Chat ID 미설정 | `.env`의 `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `SLACK_WEBHOOK_URL` 재확인. `*_ENABLED=True`인지 확인 |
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
