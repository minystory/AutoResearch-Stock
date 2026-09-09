---
name: on-chain-metrics
description: >-
  Guides crypto on-chain indicator strategies: common metric families (flows,
  holder cohorts, network activity, valuation ratios), vendor definition drift,
  labeling uncertainty, lag versus price, and prudent use as slow factors or
  regime filters. Use when the user mentions on-chain data, on-chain analytics,
  exchange flows, MVRV, NVT, realized cap, active addresses, or Korean terms
  온체인, 온체인 지표, 온체인 전략, 블록체인 지표, 거래소 유입 유출.
---

# On-chain indicator strategies (온체인 지표)

## 스킬 분류

- **대분류**: 시장 구조·맥락 (`market-structure`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user ties **trading or portfolio rules** to **blockchain-derived** series (not pure order-book TA or traditional fundamentals unless combined).

## Metric families (conceptual)

1. **Exchange flows**: deposits/withdrawals, net flow—interpret as **potential** sell/buy pressure; **heuristic address labels** differ by vendor.
2. **Holder / supply structure**: age bands, long-term holder supply, accumulation trends—slow moving; watch **definition** of cohorts.
3. **Network usage**: active/real addresses, fees, mempool—**activity** proxy; not identical to "value."
4. **Valuation / thermometers**: MVRV, NVT variants, realized price—mean-reversion **narratives** are common; distributions shift across cycles.
5. **Stablecoin / liquidity**: aggregate supply, exchange stable balances—**liquidity** context, not a lone trigger.

Always cite **provider + metric version + asset + chain** (e.g. BTC mainnet vs wrapped elsewhere).

## Strategy use (typical)

- Treat most on-chain signals as **low frequency**: filters, **position sizing tilt**, or **research** overlays—not sub-minute alpha without proven fill model.
- Combine with **risk limits** and **price-based** exits; on-chain rarely defines tight stops alone.

## Pitfalls (state explicitly when relevant)

- **Labeling error**: "exchange wallet" lists are incomplete; large entities use **custody** and **internal** transfers that look like unknowns.
- **Revisions**: historical series can **backfill** when clustering improves—breaks naive backtests unless using **point-in-time** vendor snapshots.
- **Lookahead and publication lag**: metric timestamp vs **availability** to API consumers.
- **Ecology change**: Lightning, batching, Taproot, L2s, and CEX internal netting change **interpretation** of raw counts over years.
- **Spurious correlation**: many published edges decay; **multiple testing** and **regime shifts**.

## Implementation notes

- Store **raw + transformed** values with **schema version** from the API.
- Align bars to **UTC** and the vendor's **aggregation window**; do not mix daily metrics with intraday price without **as-of** rules.
- For bots: **rate limits**, **idempotent** ingestion, and **staleness** alerts if the feed stops.

## How to respond

1. Ask or restate **which metric, chain, asset, and vendor definition**.
2. Separate **thesis** (what should move price) from **evidence** (out-of-sample, costs).
3. Flag **labeling, lag, and revision** risk before recommending live sizing.

## 프로젝트 연계

온체인 데이터를 이 시스템에 통합할 때 고려해야 할 구체적인 방법:

### MarketSnapshot 확장 방법

온체인 지표를 `MarketSnapshot`에 추가하려면:

```python
# src/bot/data/market.py — MarketSnapshot 확장 예시
@dataclass
class MarketSnapshot:
    # 기존 필드
    symbol: str
    close: float
    sma20: float
    sma60: float
    atr14: float
    rsi14: float
    volume: float
    vol_ma20: float
    day_return: float
    # 온체인 필드 (선택적 확장)
    exchange_netflow: float | None = None   # 거래소 순유입 (음수=유출)
    mvrv_z_score: float | None = None       # MVRV Z-Score (>7=과열, <0=저평가)
    stablecoin_supply_delta: float | None = None  # 스테이블코인 공급 변화율
```

### 데이터 수집 연계

`services/market_data_ingest/`에 온체인 수집 로직 추가 시:
- **Glassnode API** (유료): MVRV, NVT, 거래소 유입/유출
- **CryptoQuant API** (유료): 거래소별 순유입, 고래 지갑 모니터링
- **Dune Analytics** (무료 쿼리): 커스텀 온체인 집계

### Feature Flag 패턴

```python
# settings.py에 추가
onchain_filter_enabled: bool = Field(default=False, alias="ONCHAIN_FILTER_ENABLED")
mvrv_overbought_threshold: float = Field(default=7.0, alias="MVRV_OVERBOUGHT_THRESHOLD")
```

### 권장 활용 방식 (현물 일봉 시스템 기준)

온체인 지표는 **일봉 전략의 보조 필터**로만 사용:
- `MVRV Z-Score > 7`: 신규 매수 억제 (과열 구간)
- `Exchange NetFlow > 0` (연속 3일): 매도 압력 경고 → 포지션 축소 고려
- `Stablecoin Supply ↑ > 5%/주`: 유동성 유입 → 긍정적 선행 신호

**절대 금지**: 온체인 신호만으로 진입/청산 결정 (지연 및 revision 위험)
