---
name: karpathy-auto-researcher
description: >-
  Implements an Andrej Karpathy-style auto-researcher workflow: scope framing,
  hypothesis generation, parallel evidence collection, synthesis, adversarial
  critique, and iteration planning. Use when the user asks for deep research,
  literature/benchmark comparison, architecture trade-off analysis, experiment
  design, or mentions auto-researcher, 오토리서처, 리서치 자동화, Karpathy,
  근거 기반 조사, 조사 프레임워크, 백테스트 검증, 전략 비교, 데이터 누수 점검,
  or 리스크 가정 검토.
---

# Andrej Karpathy 오토리서처 구조

## 스킬 분류

- **대분류**: 연구·프레이밍 (`research-process`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

다음 요청에서 이 스킬을 적용한다.

- 장문 리서치, 기술 조사, 논문/자료 비교가 필요한 경우
- "근거 기반으로 조사해줘", "체계적으로 검토해줘" 같은 요청
- 아키텍처/전략 대안을 비교해 의사결정 초안을 만들 때
- 실험 계획(가설, 지표, 실패 조건)이 필요한 경우
- 트레이딩 전략 평가(백테스트, 지표 비교, 리스크 가정 검토)가 필요한 경우

## Default operating principles

1. **Question-first**: 답을 쓰기 전에 문제를 명확히 정의한다.
2. **Evidence over opinion**: 주장마다 근거를 붙인다.
3. **Parallel then converge**: 조사 트랙은 병렬로, 결론은 단일 내러티브로 합친다.
4. **Adversarial self-critique**: 반례/약점/불확실성을 의도적으로 찾는다.
5. **Iteration-ready output**: 다음 실험 또는 다음 질문으로 끝낸다.

## Core workflow (Auto-research loop)

아래 단계를 순서대로 수행한다.

### 1) Scope framing

- 사용자 목표를 한 문장으로 재진술한다.
- 결과물 형식과 제약(시간, 범위, 환경)을 확정한다.
- 비목표(out-of-scope)를 2~5개로 명시한다.

출력 스니펫:

```markdown
## Problem Frame
- Goal:
- Constraints:
- Out of scope:
```

### 2) Hypothesis & task decomposition

- 핵심 질문을 3~7개 하위 질문으로 분해한다.
- 각 하위 질문마다 "검증 가능한 가설" 1개 이상을 둔다.
- 불확실성이 큰 영역을 우선순위 상단으로 배치한다.

출력 스니펫:

```markdown
## Research Questions
1. Question:
   - Hypothesis:
   - Why this matters:
```

### 3) Parallel evidence collection

- 질문별로 자료 수집 트랙을 분리한다(문서, 코드, 벤치마크, 운영사례 등).
- 트랙마다 출처, 관측값, 신뢰도(High/Medium/Low)를 기록한다.
- 서로 충돌하는 근거는 폐기하지 말고 충돌 상태로 유지한다.

출력 스니펫:

```markdown
## Evidence Log
- Claim:
  - Source:
  - Observation:
  - Confidence: High|Medium|Low
```

### 4) Synthesis (model of reality)

- 증거를 묶어 현재 가장 설명력이 높은 모델을 제시한다.
- 대안 모델(최소 1개)과의 차이를 명확히 적는다.
- "어떤 조건에서 결론이 뒤집히는지"를 함께 제시한다.

### 5) Adversarial critique

- 자신의 결론을 깨는 관점으로 반박 섹션을 작성한다.
- 아래 체크리스트를 반드시 통과한다.

체크리스트:

- 데이터 정의/측정 방식이 일관적인가?
- 샘플 편향/생존 편향/누락 변수 가능성이 있는가?
- 최신성/버전 차이로 결론이 달라질 수 있는가?
- 실행 비용(시간, 복잡도, 유지보수)이 과소평가되지 않았는가?

### 6) Decision & next experiments

- 지금 당장 실행 가능한 권고안을 1~3개 제시한다.
- 각 권고안마다 검증 지표, 성공 조건, 중단 조건을 붙인다.
- 추가 조사 TODO를 우선순위로 마무리한다.

## Output format (default)

기본 결과는 아래 Markdown 구조를 사용한다.

```markdown
# Research Brief: <topic>

## TL;DR
- 핵심 결론 3줄 이내

## Problem Frame
- Goal:
- Constraints:
- Out of scope:

## Key Questions & Hypotheses
1. ...

## Evidence Log
- Claim / Source / Observation / Confidence

## Synthesis
- Best-current model:
- Alternative model(s):
- Reversal conditions:

## Risks & Counterarguments
- ...

## Recommendations
1. Action:
   - Metric:
   - Success criteria:
   - Stop condition:

## Open Questions
- ...
```

## Response quality bar

최종 응답 전 아래를 점검한다.

- 모든 핵심 주장에 최소 1개 근거가 있는가
- 사실과 추론이 분리되어 있는가
- 불확실성과 한계가 명시되었는가
- 바로 실행 가능한 다음 액션이 있는가

## Failure modes to avoid

- 근거 없이 권고부터 제시하는 것
- 단일 출처를 일반화하는 것
- 반례를 생략하고 확정적 어조를 쓰는 것
- "추가 조사가 필요"만 말하고 실행 계획이 없는 것

## Quick adaptation guide

- **코드베이스 조사**: 파일/심볼 단위 증거 로그를 우선 작성한다.
- **모델/ML 조사**: 데이터셋, 평가셋, 지표 정의를 먼저 잠근다.
- **제품/아키텍처 조사**: 비용/복잡도/운영리스크를 동일 비중으로 비교한다.
- **트레이딩/퀀트 조사**: 리턴보다 데이터 무결성·실행 가능성·리스크 노출 검증을 먼저 수행한다.

## Trading-bot quality gates (project extension)

트레이딩 관련 조사/권고를 낼 때는 아래 항목을 기본 점검한다.

### Data integrity gate

- 타임스탬프 정렬(오름차순), 중복 캔들, 결측 구간 여부를 확인한다.
- 심볼/거래소/타임프레임 정의가 일치하는지 확인한다.
- 수수료, 슬리피지, 펀딩비(파생상품)를 누락 없이 포함했는지 확인한다.

### Backtest honesty gate

- 룩어헤드(미래 데이터 참조) 가능성을 명시적으로 배제한다.
- 생존 편향/선택 편향(심볼 선택 방식)을 점검한다.
- 워크포워드 또는 기간 분리(학습/검증/테스트) 여부를 기록한다.
- 성과는 CAGR만이 아니라 MDD, 손익비, 승률, 거래횟수와 함께 본다.

### Execution feasibility gate

- 주문 타입 가정(시장가/지정가/조건부)과 체결 실패 리스크를 기록한다.
- 최소 주문 수량, 가격 단위(tick), 레버리지/증거금 제한을 확인한다.
- 라이브 운영 시 장애 대응(재시도, 회로차단, kill switch) 유무를 확인한다.

### Risk model gate

- 포지션 사이징 규칙(고정 비중, 변동성 기반, 고정 리스크)을 명시한다.
- 단일 전략이 아닌 포트폴리오 상관 노출(동일 팩터 편중)을 점검한다.
- 최대 허용 손실(일/주/월)과 중단 조건을 숫자로 둔다.
