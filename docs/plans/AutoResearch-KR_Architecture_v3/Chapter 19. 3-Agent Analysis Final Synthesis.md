# Chapter 19. 3-Agent Architecture Analysis — Final Synthesis

> **작성일**: 2026-07-15
> **작성자**: Sisyphus (3 Oracle Agents parallel analysis)
> **상태**: Conditional Go — 분석 완료, Phase 0 실행 대기

---

# 19.1 Session Summary

3개의 Oracle 에이전트를 병렬로 실행하여 AutoResearch-KR v3 아키텍처를 다각도로 분석했다.

| 에이전트 | 역할 | 분석 초점 |
|:--:|:----:|:---------|
| **#1 기술 구현** | Technical Implementation Analyst | 컴포넌트 계약, Phase 1 구현 난이도, 성능 병목, 기술 스택 적합성 |
| **#2 도메인 완결성** | Business Domain Completeness Analyst | 도메인 경계, LLM 안전장치, 전략 개선 파이프라인, 한국 시장 특수성 |
| **#3 레드팀** | Red Team Reviewer | 교차 검증, 맹점 발견, 오버엔지니어링 식별, 최종 종합 제안 |

---

# 19.2 Red Team의 가장 중요한 발견

**기존 코드베이스(`src/`)는 "모놀리식 프로토타입"이 아니라 Phase 1의 60-70%가 완성된 상태다.**

Agent #1은 기존 코드를 "모놀리식 프로토타입"으로, Agent #2는 코드 분석을 아예 수행하지 않았다. #3 레드팀이 실제 `src/` 아래 20개 이상의 모듈을 검사한 결과:

| 영역 | Agent #1 (기술) | Agent #2 (도메인) | Red Team (실제 코드 검증) |
|------|----------------|------------------|--------------------------|
| 코드베이스 상태 | "모놀리식 프로토타입, 80% 갭" | 분석 안 함 | **src/ 아래 20+ 모듈, 109개 테스트, 66% 커버리지 — 이미 견고함** |
| 이벤트 버스 | Redis Streams 필수 | 이벤트 필요성 미검토 | **순차 파이프라인에 Pub/Sub 불필요. 기존 Scheduler가 이미 Orchestrator 역할** |
| 한국 시장 특성 | 언급 없음 | P1 과제 (멀티주) | **src/backtest/market.py(293줄)에 상하한가·호가·틱사이즈·슬리피지 이미 구현** |
| ADR | "30개 모두 제목만" | P0: "30개 전부 채워야" | **docs/decisions/에 8개 실제 ADR 이미 존재 (나머지 22개는 인프라 ADR — Phase 1 불필요)** |
| 전략 DSL | "YAML+Pydantic 권장" | P0: "DSL 정의해야" | **CCI9SwingParams frozen dataclass가 이미 타입-세이프한 전략 정의** |
| 다중검증 보정 | 언급 없음 | P0: "Bonferroni/FDR 필요" | **src/backtest/cpvc.py에 Deflated Sharpe Ratio 이미 구현됨** |
| LLM 통합 | "litellm으로 새로 구축" | "Guardrail 메커니즘 정의해야" | **BaseAgent(249줄)에 Pydantic 검증·Abstention·Fallback·감사 추적 이미 완료** |
| Phase 1 일정 | 6주 | 문서 작업만 2-3주 | **8주 현실적 (실제 데이터로 검증 후 통합)** |

---

# 19.3 Cross-Examination Findings

## 19.3.1 Contradictions Between Agent #1 and Agent #2

| # | 주제 | Agent #1 | Agent #2 | Red Team Resolution |
|---|------|----------|----------|-------------------|
| 1 | **Event Bus 필요성** | Redis Streams 필수 | 이벤트 필요성 검토 안 함 | **불필요.** 순차 파이프라인; 기존 Scheduler가 이미 Orchestrator |
| 2 | **Strategy DSL** | "YAML+Pydantic" | "DSL 정의 P0" | **둘 다 틀림.** Dataclass가 이미 최적의 전략 정의 방식 |
| 3 | **Phase 1 일정** | 6주 (낙관적) | 문서만 2-3주 | **8주 현실적** (17일 버퍼 포함) |
| 4 | **한국 시장 특성** | 언급 없음 | P1 과제 | **이미 구현됨.** market.py(293줄), cost.py(51줄) |
| 5 | **백테스트 아키텍처** | Event Bus 미사용 권장 | 분석 안 함 | **이미 올바름.** BacktestEngine은 직접 Feature Store 읽음 |

## 19.3.2 Mutual Blind Spots (Both Agents Missed)

1. **기존 코드베이스는 60-70% 완성** — 어느 에이전트도 실제 소스 코드를 검사하지 않음
2. **8개 실제 ADR 이미 존재** — `docs/decisions/` 디렉토리에 완전히 작성됨
3. **한국 증권사 REST API 부재** — 라이브 트레이딩으로 가는 경로가 근본적으로 막힘 (Kiwoom OpenAPI는 COM 기반, Windows 전용)
4. **팀 규모 가정 누락** — DEVLOG는 단일 AI 에이전트 + 단일 개발자 패턴; v3 아키텍처는 5-10인 팀 기준
5. **Scheduler가 이미 Orchestrator** — `src/scheduler/state.py`가 state machine + retry + resume 구현
6. **LLM 통합 이미 스캐폴딩됨** — BaseAgent(249줄)에 Pydantic 출력 검증, Abstention, Fallback, Audit Trail 완료
7. **다중검증 보정 부분 구현됨** — `cpvc.py`에 Deflated Sharpe Ratio, PBO, Bootstrap CI 이미 존재

## 19.3.3 Over-Engineering Flags (Flags #3 식별)

| # | 항목 | 판정 | 근거 |
|---|------|:----:|------|
| 1 | **Event Bus (Redis Streams)** | ❌ 불필요 | 순차 파이프라인에 Pub/Sub 불필요 |
| 2 | **11 Microservices / 17 Containers** | ❌ 과잉 | ADR-006이 이미 Single Process 결정 |
| 3 | **DDD 8개 Bounded Context** | ❌ 과잉 | Module 분리로 충분 (DDD 의례 불필요) |
| 4 | **CQRS / Saga / Knowledge Graph** | ❌ 과잉 | 동시读写·분산트랜잭션·멀티전략 없는 시스템에 불필요 |
| 5 | **Arq Task Queue** | ❌ 불필요 | Scheduler state machine이 순차 실행+retry 처리 |
| 6 | **Redis Streams Event Bus** | ❌ 불필요 | PostgreSQL 하나로 Phase 1 충분 |

---

# 19.4 Final Architecture Recommendation

## 19.4.1 Core Philosophy

**있는 걸 완성하고, 필요한 것만 만든다.**

기존 코드베이스가 이미 대부분의 핵심 로직을 구현했다. 필요한 것은 새로운 아키텍처가 아니라 **기존 모듈들의 통합 + PostgreSQL 연결 + 실제 데이터 연동**이다.

```
v3 Architecture (North Star)           ← 목표
    ↑ (참조, not 구현)
Existing Codebase (src/)               ← 현재, Phase 1의 60-70%
    ↑
Phase 0: Run with Real Data           ← 지금 당장
```

## 19.4.2 Phase 0 — 지금 당장 (3-5일)

실제 KRX 데이터로 기존 파이프라인을 실행하는 것이 첫 번째이자 가장 중요한 행동이다.

```bash
python -m src.main backtest    # 실제 pykrx 데이터로 실행 → 문제점 발견
python -m src.main run_daily   # 실제 데이터로 데일리 리포트 생성
```

**왜 Phase 0인가?**
- pykrx rate limiting과 안정성 문제가 실제로 드러난다
- 데이터 품질 문제 (missing OHLCV, delisted stocks)가 발견된다
- Indicator 계산 edge case (insufficient history)가 드러난다
- Backtest engine 버그 (position sizing, cost model integration)가 발견된다
- Report generation 갭이 확인된다

**이 작업은 아키텍처 논의 100시간보다 가치 있다.**

## 19.4.3 Phase 1 — Minimum Viable Platform (8주 현실적)

### 포함 (In Scope)

| 주차 | 작업 | 기반 |
|:----:|:----|:----|
| 1-2 | PostgreSQL + Alembic + pykrx 동시 수집 + Parquet 캐시 | `src/data/schema.py` 스키마 이미 정의됨 |
| 3-4 | Scheduler 8개 스텝 등록 + Score 계산 + Execution Simulation 통합 | 모든 모듈은 존재, 배선(wiring)만 필요 |
| 5-6 | Mock `_call_llm` → 실제 httpx → OpenAI/Anthropic + 프롬프트 인젝션 방어 | Agent 프레임워크(249줄) 이미 완료 |
| 7-8 | 전체 백테스트 + CPCV 검증 + 20일 Paper Trading + 통합 테스트 | 엔진 이미 검증됨 (109 tests) |

### 제외 (Anti-Scope)

| 항목 | 제외 사유 |
|:----|:---------|
| ❌ Event Bus (Redis Streams) | 순차 파이프라인에 불필요 |
| ❌ 11개 마이크로서비스 / 17개 컨테이너 | ADR-006이 Single Process로 결정 |
| ❌ Redis / MinIO / Kafka | PostgreSQL이 Phase 1에 충분 |
| ❌ CQRS / Saga / Knowledge Graph | 필요하지 않은 패턴 |
| ❌ 22개 v3 ADR 작성 | 결정하지 않은 인프라 ADR은 불필요 |
| ❌ Dashboard / Web UI | CLI 출력으로 Phase 1 충분 |
| ❌ 라이브 트레이딩 / Broker API | 한국 증권사 REST API 부재 (CRITICAL BLOCKER) |
| ❌ Memory Service / Improvement Service | Phase 2로 이연 |
| ❌ Prometheus + Grafana | structlog + 수동 확인으로 Phase 1 충분 |

---

# 19.5 Open Blockers

| # | Blocker | 심각도 | 영향 |
|---|---------|:------:|:----|
| 1 | **한국 증권사 REST API 없음** — Kiwoom OpenAPI는 COM 기반 Windows 전용 | **CRITICAL** | 라이브 트레이딩 경로가 근본적으로 차단됨. Phase 1(백테스트+Paper Trading)에는 영향 없음 |
| 2 | **팀 규모 불명확** — DEVLOG는 단일 AI Agent + 단일 개발자 패턴 | **HIGH** | v3 아키텍처는 5-10인 팀 기준. 1인이면 5배 과잉 |
| 3 | **pykrx 안정성** — Rate Limit 문서화 안 됨, Silent Fail 가능성 | **MEDIUM** | Phase 0에서 검증 필요 |

---

# 19.6 Final Verdict: CONDITIONAL GO

v3 아키텍처 문서는 **북극성(North Star)** 으로 참조하되, **지금 구현할 청사진이 아니다.**

기존 코드베이스가 이미 Phase 1의 60-70%를 구현했으며, 필요한 것은:

1. **이번 주**: `python -m src.main backtest`를 실제 pykrx 데이터로 실행
2. **2-8주**: 기존 모듈들을 Scheduler에 배선 + PostgreSQL 연동 + 실제 LLM 호출
3. **이연**: Event Bus, Microservices, Redis, CQRS, Saga, 22개 ADR은 필요할 때까지 작성하지 않음

---

# 19.7 Appendix: Agent Output References

| 에이전트 | Session ID |
|:--------:|:----------|
| Agent #1 Technical | `ses_09aec1206ffeQzkm4AVu8x3tQj` |
| Agent #2 Domain | `ses_09aebcddeffe456w7wah7F1hiQ` |
| Agent #3 Red Team | `ses_09ad3317dffeIjCm2SxifMvsIY` |

> Knowledge Memory: `Orchestra-FI-Stock/autoresearch-kr-3agent-analysis-final`
