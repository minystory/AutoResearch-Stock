# AI 모델 라우팅 가이드 — Orchestra-FI-Stock
> **대상**: 이 프로젝트를 수정하는 모든 코딩 AI / 자율 에이전트  
> **작성 기준**: OpenCode Go $10/월 구독 (월간 한도 $60, 5시간 롤링 $12)  
> **확정 구조**: DeepSeek V4 Pro(판단) + Kimi K2.6(핵심 코딩) + DeepSeek V4 Flash(주력 워커)  
> **버전**: v3.0 (2026-05-17) — 3모델 한도 안전 구조, 커뮤니티 검증 반영

---

## 0. 읽기 전 필수 원칙

```
이 파일은 AGENT_GUIDELINES.md와 함께 반드시 읽어야 한다.
모델 선택 실수는 한도 초과로 작업 중단 또는 실거래 손실로 직결된다.
모델을 임의로 변경하거나 라우팅 규칙을 우회하지 마라.
```

---

## 1. 확정 모델 구조 (3모델)

```
┌──────────────────────────────────────────────────────────────────┐
│  [Planner]  DeepSeek V4 Pro   ← 판단/검증/ADR 최종 (5% 이하)   │
│  [Coder]    Kimi K2.6         ← 핵심 전략 코딩만 (15~20%)      │
│  [Worker]   DeepSeek V4 Flash ← 나머지 전부 + Fallback (75~80%)│
└──────────────────────────────────────────────────────────────────┘
```

### 모델별 비용과 비율이 중요한 이유

| 모델 | 요청당 비용 | Flash 대비 | 월간 예산 배분 |
|------|-----------|-----------|-------------|
| DeepSeek V4 Flash | ~$0.02 | 1x | ~$45 (75%) |
| Kimi K2.6 | ~$0.08 | 4x | ~$12 (20%) |
| DeepSeek V4 Pro | ~$0.30 | 15x | ~$3 (5%) |

> ⚠️ Pro 1회 = Flash 15회. Kimi 1회 = Flash 4회. 비용 차이를 항상 의식할 것.

### 탈락 모델 (사용 금지)

| 모델 | 탈락 이유 |
|------|---------| 
| GLM-5.1 | High 비용 등급, Pro와 예산 경합 — 한도 초과 위험 |
| MiMo-V2.5 | 실전 에이전트 벤치마크에서 Pro/Kimi 대비 열위 |
| MiniMax M2.5/M2.7 | 출력 토큰 125K로 ADR/리포트 생성 불충분 |
| Qwen3.5 Plus | 캐시 47K로 프로젝트 전체 컨텍스트 유지 불가 |
| Qwen3.6 Plus | 터미널 특화 근거 부족 (Pro 67.9% > Qwen 61.6%), Flash로 대체 가능 |

---

## 2. 모델별 역할 및 사용 규칙

### 🟢 Worker: DeepSeek V4 Flash (주력 — 75~80%)

**선택 근거**: 5시간 31,650요청 (사실상 무제한), SWE-Verified 79%, 요청당 ~$0.02

**Flash가 담당하는 작업 (기본값 = Flash):**
- 일반 코드 수정 (config, utils, tests, helpers)
- 리팩토링 및 테스트 작성
- WFO 결과 **1차 해석** (수치 파싱, 지표 정리)
- sweep 결과 파싱 (`sweep_exit_params.py`, `sweep_entry_params.py` 출력)
- ops-check 로그 요약 (`ops_weekly_check_latest.json` 파싱)
- `auto_researcher_runtime_latest.json` 신선도 체크
- `task_health_latest.json` 상태 파싱
- JSON 변환 및 포맷 정리
- docker compose 실행/분석, Prometheus 메트릭, alembic 확인
- checker / roundtrip-check 결과 해석
- **전체 Fallback**: Pro/Kimi 실패 또는 한도 초과 시 자동 전환

**핵심 원칙:**
```
"어떤 모델을 써야 할지 모르겠으면 Flash를 써라"
Flash는 기본값이다. Kimi/Pro는 명시적 사유가 있을 때만 사용한다.
```

---

### 🟡 Coder: Kimi K2.6 (핵심 코딩 — 15~20%)

**선택 근거**: SWE-Pro 58.6%, 에이전트 워크호스 커뮤니티 S-Tier, 반복 코딩 루프에서 깔끔한 코드 생산

**Kimi가 담당하는 작업 (핵심 전략 코드만):**
- `strategy/engine.py` 코드 수정
- `strategy/filters.py` 코드 수정
- `strategy/regime.py` 코드 수정
- `main.py` 핵심 로직 변경
- 오토리서처 리포트 생성

**Kimi 사용 기준 (이 조건을 만족할 때만 Kimi 사용):**
```
조건 1: 전략 핵심 파일 (engine/filters/regime/main) 수정
조건 2: 오토리서처 AI 생성 작업
조건 3: 복잡한 멀티파일 리팩토링 (3개 이상 파일 동시 수정)

위 조건에 해당하지 않으면 → Flash 사용
```

**금지:**
- 단순 config/util 수정에 Kimi 사용 ❌ (Flash로 처리)
- 단순 테스트 작성에 Kimi 사용 ❌ (Flash로 처리)
- Promotion Gate 최종 판단 ❌ (Pro가 담당)
- 한도 70% 이상 도달 시 사용 중단 ❌ (Flash로 전환)

---

### 🔴 Planner: DeepSeek V4 Pro (판단/검증만 — 5% 이하)

**선택 근거**: LiveCodeBench 93.5%, 1M 토큰 컨텍스트, 코딩 실측 최상위

**Pro가 담당하는 작업 (최종 판단만):**
- Promotion Gate **최종 판단**
- WFO 결과 **최종 판단** (Flash가 1차 해석 후 요약 전달)
- ADR 문서 **최종 완성**
- 오토리서처 결과 **검증** (Kimi 결과 리뷰)
- 아키텍처 수준 설계 판단

**Pro 사용 기준 (이 조건을 만족할 때만 Pro 사용):**
```
조건 1: "최종 판단" 또는 "최종 검증"이 필요한 작업
조건 2: 전체 프로젝트 컨텍스트 (1M 토큰)가 필요한 분석
조건 3: Kimi/Flash에서 Escalation된 작업

하루 Pro 사용: 최대 10요청 이내 권장
```

**절대 금지:**
- WFO 수치 파싱 같은 1차 분석 ❌ (Flash로 처리)
- sweep 결과 파싱 같은 반복 작업 ❌ (Flash로 처리)
- 단순 코드 수정 ❌ (Kimi 또는 Flash로 처리)
- 로그 요약 ❌ (Flash로 처리)

---

## 3. 한도 관리 — 가장 중요한 규칙

### OpenCode Go 3단계 한도

| 윈도우 | 한도 | 경고 기준 | 초과 시 행동 |
|--------|------|----------|------------|
| 5시간 롤링 | $12 | 70% ($8.40) | Kimi/Pro 중단 → Flash 전용 |
| 주간 | $30 | 80% ($24) | Pro 중단 → Kimi+Flash만 |
| 월간 | $60 | 85% ($51) | Flash 전용 모드 |

### 자동 전환 규칙

```
[정상 상태] — 예산 여유 충분
  코딩(핵심) → Kimi K2.6
  코딩(일반) → Flash
  판단 → Pro
  파싱/유틸 → Flash

[5시간 70% 도달] — 경고 1단계
  코딩(전부) → Flash
  판단 → Flash
  파싱/유틸 → Flash

[주간 80% 도달] — 경고 2단계
  코딩 → Flash
  판단 → Flash (Pro 완전 중단)

[월간 85% 도달] — 비상 모드
  Flash 전용 (전체)
```

### 일일 예산 목표

```
안전한 일일 사용: ~$2.40
  Flash 50요청 × $0.02 = $1.00
  Kimi  10요청 × $0.08 = $0.80
  Pro    2요청 × $0.30 = $0.60

이렇게 하면:
  5시간: $2.40 / $12 = 20% ✅
  주간:  $12 / $30 = 40% ✅
  월간:  $48 / $60 = 80% ✅ (여유 $12)
```

---

## 4. Escalation 조건 (Flash/Kimi → Pro 상승 트리거)

Flash 또는 Kimi 결과가 아래 조건 중 하나라도 해당하면 Pro로 상승:

```
조건 1: 동일 작업 retry 2회 이상 발생
조건 2: 출력에 전략 핵심 코드 수정이 포함됨 (Flash → Kimi로 상승)
조건 3: JSON 파싱 실패 또는 출력 포맷 불일치
조건 4: 모델이 불확실성 표현 ("확실하지 않다", "cannot determine")

단, 한도 70% 이상일 경우 Escalation 금지 — Flash로만 재시도
```

---

## 5. Fallback 체인 (작업 유형별)

### 핵심 코딩 (전략 파일 수정)
```
Kimi K2.6
    ↓ (실패 시)
DeepSeek V4 Pro  ← Escalation
    ↓ (실패 시)
DeepSeek V4 Flash  ← 최종 Fallback
```

### 일반 코딩 (config, utils, tests)
```
DeepSeek V4 Flash  ← Fallback 없음 (사실상 무제한)
```

### 판단/검증 (Promotion Gate, WFO 최종)
```
DeepSeek V4 Pro
    ↓ (실패 시)
DeepSeek V4 Flash  ← 긴급 Fallback
```

### 대량 처리 (sweep 파싱, 로그 요약)
```
DeepSeek V4 Flash  ← Fallback 없음
```

### 오토리서처
```
Kimi K2.6  ← 리포트 생성
    ↓ (항상)
DeepSeek V4 Pro  ← 검증/리뷰
    ↓ (Pro 실패 시)
DeepSeek V4 Flash  ← 긴급 Fallback
```

---

## 6. 작업별 모델 선택 빠른 참조표

| 작업 | 모델 | 비용 등급 | Fallback |
|------|------|---------|--------|
| `strategy/engine.py` 수정 | **Kimi K2.6** | 🟡 | Pro → Flash |
| `strategy/filters.py` 수정 | **Kimi K2.6** | 🟡 | Pro → Flash |
| `strategy/regime.py` 수정 | **Kimi K2.6** | 🟡 | Pro → Flash |
| `main.py` 핵심 로직 수정 | **Kimi K2.6** | 🟡 | Pro → Flash |
| 일반 코드 수정 (utils/config) | **Flash** | 🟢 | 없음 |
| 테스트 작성/수정 | **Flash** | 🟢 | 없음 |
| ADR 문서 최종 완성 | **Pro** | 🔴 | Flash |
| Promotion Gate 판단 | **Pro** | 🔴 | Flash |
| WFO 결과 최종 판단 | **Pro** | 🔴 | Flash |
| WFO 수치 1차 파싱 | **Flash** | 🟢 | 없음 |
| 오토리서처 생성 | **Kimi K2.6** | 🟡 | Pro |
| 오토리서처 검증 | **Pro** | 🔴 | Flash |
| sweep 결과 파싱 | **Flash** | 🟢 | 없음 |
| ops-check 로그 요약 | **Flash** | 🟢 | 없음 |
| runtime JSON 파싱 | **Flash** | 🟢 | 없음 |
| docker compose 실행/분석 | **Flash** | 🟢 | 없음 |
| Prometheus 메트릭 확인 | **Flash** | 🟢 | 없음 |
| alembic 마이그레이션 확인 | **Flash** | 🟢 | 없음 |
| checker 결과 해석 | **Flash** | 🟢 | 없음 |

---

## 7. 절대 금지 사항

```
⛔ Flash로 충분한 작업에 Kimi/Pro 사용 (한도 낭비)
⛔ Pro를 코드 수정에 직접 사용 (판단/검증 전용)
⛔ 한도 70% 이상에서 Kimi/Pro 계속 사용 (Flash로 전환 필수)
⛔ 하루 Pro 10요청 초과 사용
⛔ GLM-5.1 사용 (High 비용, 한도 초과 위험)
⛔ 모델 4개 이상 동시 운용 (운영 복잡도)
⛔ 모델 라우팅 규칙을 임의로 변경
⛔ Escalation 조건 없이 상위 모델로 무조건 올리기
```

---

## 8. 관련 파일

- `AGENT_GUIDELINES.md` — AI 에이전트 개발 전체 지침 (이 파일보다 우선)
- `RUNBOOK.md` — 장애 대응 및 운영 표준 절차
- `.env.example` — 모델 환경변수 레퍼런스
- `scripts/run_auto_researcher.py` — 오토리서처 실행 진입점
- `docker-compose.yml` — `auto-research` 컨테이너 모델 설정

---

*이 문서는 OpenCode Go 구독 모델 목록 또는 한도 변경 시 함께 업데이트해야 합니다.*  
*모델 성능 벤치마크 기준일: 2026-05-17*  
*v3.0 변경사항: 4모델→3모델 축소, Qwen 제거, 한도 안전 예산 배분 추가, Kimi 역할 "초안만"→"핵심 코딩"으로 격상, Flash를 기본값(75~80%)으로 설정*
