# Trading / allocation skills — index

이 디렉터리는 공유 스킬 모음입니다. 각 `<name>/SKILL.md` 가 AI 에이전트에 노출됩니다.
`scripts/sync_template.py`를 통해 모든 템플릿 기반 프로젝트에 자동 동기화됩니다.

## 공통 (주식 · 코인 모두)

| name | 용도 요약 |
|------|------------|
| `kelly-criterion` | 켈리·로그성장·fractional Kelly |
| `atr` | ATR·TR·변동성 스탑 |
| `risk-reward` | 손익비·손익분기 승률·기대값 |
| `fixed-risk` | 트레이드당 고정 R 사이징 |
| `split-orders` | 분할매수·분할매도·슬라이스 실행 |
| `pyramiding` | 피라미딩(승 포지션 증액) |
| `trend-following` | **시스템형** 추세추종 (Donchian, 채널 브레이크아웃, CTA형) |
| `technical-trend` | **지표·구조 기반** 추세 (MA 교차, HH/HL 구조) |
| `mean-reversion` | 역추세·평균회귀 |
| `sideways-filter` | 횡보장 감지·추세 없음 필터 |
| `multi-timeframe` | 멀티 타임프레임 분석·HTF 필터 |
| `momentum-crash-protection` | 모멘텀 크래시·급반전 방어 |
| `liquidity-adjusted-sizing` | 유동성 조정 포지션 사이징 |

## 주식 우선 (ETF · 펀더멘털 · 전통 배분)

| name | 용도 요약 |
|------|------------|
| `factor-quant` | 팩터·퀀트 크로스섹션 (크립토 팩터 포함) |
| `all-weather` | 올웨더형 정적 멀티자산 |
| `dual-momentum` | 듀얼 모멘텀 (크립토 적용 주의사항 포함) |
| `vaa` | VAA 전술 배분 (크립토 적용 주의사항 포함) |
| `stock-crypto-correlation` | 주식-암호화폐 상관관계·매크로 커플링 |

코인 ETF·지수에 같은 로직을 옮기는 것은 가능하나, 스킬 서술은 전통 자산 쪽에 가깝다.

## 코인 우선

| name | 용도 요약 |
|------|------------|
| `dominance` | 도미넌스·시총 비중 |
| `on-chain-metrics` | 온체인 지표·MVRV 등 (레포 연계 포함) |
| `grid-trading` | 그리드·범위 자동화 |
| `funding-rate-strategy` | 펀딩비 전략·시장 심리 |
| `crypto-halving-cycle` | 반감기 사이클·알트시즌 |
| `korean-market-specifics` | 업비트·빗썸·김치프리미엄 |
| `sentiment-analysis` | 시장 심리·공포탐욕지수 |
| `options-implied-volatility` | 내재변동성·VIX·Deribit IV |

주식에도 그리드는 가능하나, 24/7·소수단위·선물/펀딩 맥락에서는 코인에 더 자주 맞는다.

## 리서치·검증

| name | 용도 요약 |
|------|------------|
| `karpathy-auto-researcher` | 가설·근거·실험 설계 |
| `crypto-info-research` | 코인·토큰 정보 조사 |
| `strategy-backtesting` | 백테스팅·WFO·과최적화 (레포 연계) |
| `backtest-results-analysis` | 백테스트 결과 해석·지표 |
| `walk-forward-optimization` | WFO 전용·CPCV·효율비 |

## 빠른 숫자

- **공통**: 13개  
- **주식 우선**: 5개  
- **코인 우선**: 8개  
- **리서치·검증**: 5개  
- **합계**: 31개 (각 폴더에 `SKILL.md` 1개)
