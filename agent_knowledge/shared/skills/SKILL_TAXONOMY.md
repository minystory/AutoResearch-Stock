# Skills 분류 (SKILL_TAXONOMY.md)

공유 스킬 분류 체계다. 에이전트는 주제에 맞는 **대분류**를 먼저 고른 뒤 해당 스킬을 로드한다.

## 대분류 정의

| ID | 한글 | 포함 역할 |
|----|------|-----------|
| `market-structure` | 시장 구조·맥락 | 도미넌스, 온체인, 펀딩비, 반감기, 국면·레짐, 심리, 내재변동성 등 |
| `strategy-style` | 전략 스타일 | 추세추종(CTA), 역추세, 그리드, 기술적 추세(MA/구조), 횡보 필터, 멀티 타임프레임 등 |
| `allocation-rotation` | 배분·로테이션 | 올웨더, 듀얼 모멘텀, VAA, 멀티팩터, 상관관계 등 |
| `risk-execution` | 리스크·체결 | 고정 R, 켈리, ATR, 손익비, 피라미딩, 분할 체결, 크래시 방어, 유동성 사이징 등 |
| `research-process` | 연구·프레이밍 | 가설·근거·실험 계획, 백테스팅, WFO, 결과 분석 등 |

## 스킬 → 대분류 매핑 (32개)

> **구현 상태 범례**: ✅ 구현됨 | 🔧 부분 구현/Phase 2 예정 | 📝 참조 문서만

| 스킬 폴더 (`name`) | 대분류 ID | 구현 상태 | 관련 ADR | 비고 |
|--------------------|-----------|----------|---------|------|
| `market-regime-assessment` | `market-structure` | 🔧 | ADR-005 | Phase 1: `check_market_regime()` 구현. Phase 2: RegimeDetector 예정 |
| `dominance` | `market-structure` | 🔧 | — | `check_dominance()` stub (외부 데이터 미연결) |
| `on-chain-metrics` | `market-structure` | 📝 | — | 참조 문서만 |
| `funding-rate-strategy` | `market-structure` | 📝 | — | 참조 문서만 |
| `crypto-halving-cycle` | `market-structure` | 📝 | — | 참조 문서만 |
| `korean-market-specifics` | `market-structure` | ✅ | — | Upbit/Bithumb 어댑터 구현됨 |
| `sentiment-analysis` | `market-structure` | 📝 | — | 참조 문서만 |
| `options-implied-volatility` | `market-structure` | 📝 | — | 참조 문서만 |
| `trend-following` | `strategy-style` | ✅ | ADR-001 | SMA20/60 정배열 전략 구현 |
| `technical-trend` | `strategy-style` | ✅ | ADR-001 | SMA 기반 추세 신호 |
| `mean-reversion` | `strategy-style` | 📝 | — | 참조 문서만 |
| `grid-trading` | `strategy-style` | 📝 | — | 참조 문서만 |
| `sideways-filter` | `strategy-style` | ✅ | ADR-004 | `_is_sideways()` + `check_bb_width()` + `check_hurst()` |
| `multi-timeframe` | `strategy-style` | 📝 | — | 설계 문서: `docs/mtf_filter_design.md` |
| `all-weather` | `allocation-rotation` | 📝 | — | 참조 문서만 |
| `dual-momentum` | `allocation-rotation` | ✅ | — | `check_dual_momentum()` 구현 |
| `vaa` | `allocation-rotation` | 📝 | — | 참조 문서만 |
| `factor-quant` | `allocation-rotation` | 📝 | — | 참조 문서만 |
| `stock-crypto-correlation` | `allocation-rotation` | 📝 | — | 참조 문서만 |
| `fixed-risk` | `risk-execution` | ✅ | — | `check_fixed_risk()` 구현 |
| `kelly-criterion` | `risk-execution` | ✅ | — | `check_kelly()` 구현 |
| `atr` | `risk-execution` | ✅ | ADR-002 | ATR 포지션 사이징 + Hard/Trailing Stop |
| `risk-reward` | `risk-execution` | ✅ | — | `MIN_RR_RATIO` 강제 |
| `pyramiding` | `risk-execution` | ✅ | — | `PYRAMID_ENABLED` + `PYRAMID_WEIGHT_MULT` |
| `split-orders` | `risk-execution` | ✅ | — | `BUY_SPLIT_RATIO` / `SELL_STAGE_RATIOS` |
| `momentum-crash-protection` | `risk-execution` | ✅ | — | `check_momentum_crash()` 구현 |
| `liquidity-adjusted-sizing` | `risk-execution` | 🔧 | — | `check_liquidity()` stub (외부 데이터 미연결) |
| `karpathy-auto-researcher` | `research-process` | ✅ | — | `scripts/run_auto_researcher.py` |
| `crypto-info-research` | `research-process` | ✅ | — | `apps/research_agent/` |
| `strategy-backtesting` | `research-process` | ✅ | — | `scripts/backtest_daily_signals.py` + 4단계 검증 파이프라인 |
| `backtest-results-analysis` | `research-process` | ✅ | — | Ablation/Sweep/Counterfactual/Permutation |
| `walk-forward-optimization` | `research-process` | 🔧 | ADR-005 | 설계 완료, Phase 2에서 구현 예정 |

## 통계 요약

| 구현 상태 | 개수 |
|----------|------|
| ✅ 구현됨 | 19 |
| 🔧 부분 구현 | 4 |
| 📝 참조만 | 9 |

## 유지보수

- 새 스킬 추가 시 본 파일 표에 **한 줄** 추가하고, 해당 `SKILL.md`에 `## 스킬 분류` 블록을 맞춘다.
- 폴더명(`name`)은 소문자, 케밥 케이스(`kebab-case`)를 사용한다.
- 스킬 구현 완료 시 **구현 상태** 컬럼을 업데이트한다.
