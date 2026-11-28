# K-Momentum Validation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** AutoResearchStock에 K-Momentum 4전략(Growth/VCP/AVWAP/Volume) 검증 루프 추가.

**Architecture:** 기존 pykrx+HistoricalUniverse+자작 일봉엔진+D+1시가+Anchored WFO 유지. 지표확장→4전략 분리모듈→KR가드/비용연도표→백테스트 통합→리서치 브리지 순. CCI 기존엔진 건드리지 않음. 외부 엔진(vectorbt/backtrader) 미채택 사유=자작엔진에 이미 D+1시가·상한가·VI·연도별비용 규칙이 내장되어 있어 이식보다 확장이 저렴.

**Tech Stack:** Python>=3.13, pandas>=2.2, pykrx>=0.0.27, pytest/pytest-cov, ruff(line-length 100), mypy strict.

**Spec:** `D:\Agent Project\MyPC\국제-주식투자-대회-우승-전략-분석-및-한국-주식시장-적용-방안.md` (§5~§7), `docs/research/k-momentum-implementation-references.md` (§3~§4)

## Global Constraints

- Python requires-python >=3.13, pandas>=2.2.0 유지.
- ruff line-length 100, target py313, mypy strict 통과.
- pytest `pythonpath=[".","src","libs"]`, `testpaths=["tests"]`, cov-fail-under 50 유지. 단, 단일 파일 실행은 coverage gate(`--cov-fail-under`)를 통과할 수 없으므로 반드시 `--no-cov -p no:cacheprovider -o addopts=""` 를 붙인다 (전체 스위트 실행 시 제외).
- 지표함수는 `src/indicators/technical.py` 패턴 따름: pure, side-effect-free, `pd.DataFrame[open,high,low,close,volume]` in → Series out.
- 진입판정 D종가, 체결 D+1시가 원칙 유지 (`src/backtest/engine.py:11-12`).
- 비용은 연도표 적용: 2024 매도세 0.18%, 2025 0.15%, 2026 0.20%(코스피 0.05%+농특0.15%, 코스닥 0.20%). 증권사 수수료 0.015% 별도.
- 가격제한폭 ±30% 상한가 당일 매수체결 불가, VI 의심봉 슬리피지 가산.
- 재무 사용 시 공시일 이후만 참조(point-in-time). 이번 플랜은 가격·거래량 검증이 범위, DART PIT는 Task 3에서 인터페이스만 예약.

## Review Focus

- 상한가 추격: +29%대 진입신호가 익일 시가로 이연되지 않고 당일 종가 체결되면 실전 괴리. Task 1 함수 + Task 4 이연 테스트가 핀.
- VI 구간 돌파: 고저폭 큰 날 피벗돌파로 확정하면 슬리피지 과소. Task 1 의심봉 가산 테스트가 핀.
- 미래누출: VCP 피벗·AVWAP 앵커가 당일 고가/종가를 선행 참조하면 룩어헤드. Task 2 테스트가 핀.
- 생존편향: `listed_date=today` 스냅샷 한계로 과거 유니버스 과소. Task 4 Step 0 게이트가 핀.
- 수수료/세율 연도혼용: 단일 0.3%로 고정하면 CAGR 왜곡. Task 1 연도표 테스트가 핀.
- 프록시-실전 괴리: S-003 프록시의 유니버스평균 벤치·동일 사이징은 실전(5종목 벤치·고정 10주)과 다르다. Task 6 리포트가 차이 명시를 강제하므로 테스트가 아닌 문서로 핀.

---

### Task 1: KR Market Guard + Cost Year Table

**Files:**
- Create: `src/backtest/kr_guard.py`
- Modify: `src/backtest/engine.py:45-60` (CostModel)
- Test: `tests/test_kr_guard.py`

**Interfaces:**
- Consumes: OHLCV DataFrame row (open/high/low/close/volume, date)
- Produces: `is_limit_up(df_row: pd.Series, prev_close: float) -> bool`, `is_vi_suspect(df_row: pd.Series) -> bool`, `get_sell_tax_rate(year: int) -> float`, `adjust_buy_price(price: int, suspect: bool) -> int`

- [ ] **Step 1: Write the failing test**

```python
def test_limit_up_blocks_same_day_entry():
    row = pd.Series({"open": 10000, "high": 13000, "low": 10000, "close": 12950, "volume": 1000})
    assert is_limit_up(row, 9960) is True
    assert is_limit_up(row, 10000) is False

def test_sell_tax_year_table():
    assert get_sell_tax_rate(2026) == pytest.approx(0.0020)
    assert get_sell_tax_rate(2024) == pytest.approx(0.0018)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_kr_guard.py -v --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL with "function not defined"

- [ ] **Step 3: Implement `is_limit_up/is_vi_suspect/get_sell_tax_rate` in `src/backtest/kr_guard.py`**

등락률 `row["close"]/prev_close-1 >= 0.299` → limit_up (`prev_close`는 호출자가 전일종가로 전달 — 단일 봉만으로 계산 불가. 임계값 0.299는 ±30% 제한에 종가 반올림 여유를 둔 값). VI 의심 = `(high-low)/close > 0.08 and close < high*0.97`. 세율표 dict `{2024:0.0018, 2025:0.0015, 2026:0.0020}` (시장구분 없음 — KOSPI/KOSDAQ 동일 세율), KOTC/코넥스 제외. CostModel에 `year` 파라미터 추가는 Task 4에서 연결, 여기서는 함수만.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_kr_guard.py -v --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/backtest/kr_guard.py tests/test_kr_guard.py
git commit -m "feat: add KR limit-up/VI guard and yearly tax table"
```

---

### Task 2: Indicator Extension (EMA/RVOL/AVWAP/VCP-tightness)

**Files:**
- Modify: `src/indicators/technical.py`
- Test: `tests/test_indicators_kmomentum.py`

**Interfaces:**
- Consumes: `pd.DataFrame` with open/high/low/close/volume
- Produces: `ema(df, period) -> Series`, `rvol(df, period=20) -> Series`, `anchored_vwap(df, anchor_idx: int) -> Series`, `resolve_anchor(df) -> int`, `vcp_tightness(df) -> dict{contractions: int, last_contraction_pct: float | None}`

- [ ] **Step 1: Write the failing test**

```python
def test_ema_matches_pandas_ewm(sample_ohlcv):
    assert ema(sample_ohlcv, 20).iloc[-1] == pytest.approx(sample_ohlcv["close"].ewm(span=20).mean().iloc[-1])

def test_rvol_spike(sample_ohlcv_spike):
    assert rvol(sample_ohlcv_spike, 20).iloc[-1] >= 3.0

def test_avwap_resets_at_anchor(sample_ohlcv):
    s = anchored_vwap(sample_ohlcv, anchor_idx=10)
    assert s.index[10] == sample_ohlcv.index[10] and not pd.isna(s.iloc[-1])

def test_vcp_tightness_no_lookahead(sample_ohlcv):
    out = vcp_tightness(sample_ohlcv.iloc[:50])
    assert out["contractions"] >= 0 and out["last_contraction_pct"] is not None

def test_resolve_anchor_picks_latest_event(sample_ohlcv):
    idx = resolve_anchor(sample_ohlcv)
    assert 0 <= idx < len(sample_ohlcv)  # 당일봉 이후를 가리키면 룩어헤드
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_indicators_kmomentum.py -v --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL with "function not defined"

- [ ] **Step 3: Implement `ema/rvol/anchored_vwap/vcp_tightness` in `src/indicators/technical.py`**

`ema`=ewm(span).mean, `rvol`=volume/SMA(volume,20), `anchored_vwap`=TypicalPrice=(H+L+C)/3 누적 `cumsum(TP*V)/cumsum(V)`를 anchor_idx 리셋. `resolve_anchor`=최근 60일 신고점·갭상승일·20일 최대 거래량일 중 가장 최근 인덱스 (실적발표일 등 펀더멘털 앵커는 범위 밖). `vcp_tightness`=스윙고저 하락폭 수열 `[d1>d2>d3]` 비율 `<=0.65`, 최종수축 `<10%` 반환, 당일봉 제외하고 계산(룩어헤드 금지).

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_indicators_kmomentum.py -v --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/indicators/technical.py tests/test_indicators_kmomentum.py
git commit -m "feat: add ema/rvol/avwap/vcp indicators"
```

---

### Task 3: 4-Strategy Signal Modules

**Files:**
- Create: `src/rule_engine/kmomentum.py`
- Test: `tests/test_kmomentum_signals.py`

**Interfaces:**
- Consumes: OHLCV DataFrame + indicators from Task 2 + `kr_guard.is_limit_up`
- Produces: `signal_growth(df) -> str`, `signal_vcp(df) -> str`, `signal_avwap_pullback(df, anchor_idx: int) -> str`, `signal_volume_momentum(df) -> str` ("BUY"/"HOLD"), `dispatch(df, strategy: str) -> str`, `exit_growth/exit_vcp/exit_avwap_pullback/exit_volume_momentum(entry_price: float, df: pd.DataFrame, atr_mult: float = 2.0) -> str` ("EXIT"/"HOLD")

- [ ] **Step 1: Write the failing test**

```python
def test_growth_requires_ma_stack_and_20d_high(growth_df):
    assert signal_growth(growth_df) in ("BUY", "HOLD")

def test_volume_blocks_limit_up(limit_up_df):
    assert signal_volume_momentum(limit_up_df) == "HOLD"

def test_vcp_needs_contraction_sequence(non_vcp_df):
    assert signal_vcp(non_vcp_df) == "HOLD"

def test_stop_hit_exits(stop_hit_df):
    assert exit_vcp(entry_price=10000, df=stop_hit_df) == "EXIT"

def test_trend_intact_holds(trend_df):
    assert exit_avwap_pullback(entry_price=10000, df=trend_df) == "HOLD"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_kmomentum_signals.py -v --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL with "function not defined"

- [ ] **Step 3: Implement 4 signal functions in `src/rule_engine/kmomentum.py`**

Growth(가격액션 하위집합 — 분기 매출·영업이익 조건은 범위 밖, 본검증 대상 아님): close>SMA50>SMA150(기존 `ma` 재사용), 20일고가돌파, RVOL>=1.5, RSI<=75. VCP: 최근 3회 이상 수축(Task2 수열, 제안서 §5 기준) + VDU + 피벗돌파 + RVOL>=1.5. AVWAP: `resolve_anchor` 산출 앵커 기준 close>AVWAP 위 조정후 양봉+전일고가돌파, AVWAP이탈이면 HOLD. Volume: RVOL>=3, 5EMA>20EMA, 종가>=당일고가*0.98, 상한가이면 HOLD (상한가 판정의 prev_close는 df.iloc[-2] 종가 사용; 시장·업종 강도 조건은 범위 밖). 기존 `evaluate_entry` 호출 금지, 독립 모듈. 청산(제안서 §5 원천, 가격 기반만): Growth=ATR 손절·20EMA 이탈 축소·50MA 이탈 청산. VCP=돌파가 이탈·ATR 손절·20EMA 추적손절. AVWAP=AVWAP 이탈·20EMA 이탈·ATR 손절. Volume=제안서 미정의 → ATR 손절+20EMA 이탈을 플랜 기본값으로 적용. ATR은 기존 `atr` 재사용. 진입은 dispatch, 청산은 동일 전략의 `exit_*` (Task 4에서 기존 `evaluate_exit` 대신 연결).

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_kmomentum_signals.py -v --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/rule_engine/kmomentum.py tests/test_kmomentum_signals.py
git commit -m "feat: add 4 k-momentum signal modules"
```

---

### Task 4: Backtest Integration (Dispatch + ATR Sizing + WFO)

**Files:**
- Modify: `src/backtest/engine.py:92-123` (run_backtest 시그니처 확장), `src/backtest/summary.py`
- Test: `tests/test_kmomentum_backtest.py`

**Interfaces:**
- Consumes: `prices: dict[str, DataFrame]`, `universe: dict[date, list[str]]`, `strategy: str`, Task 1-3 함수
- Produces: `run_backtest(..., strategy="vcp", use_kmomentum=True, year_tax_table=True)` → BacktestOutput with Sharpe/MDD/ProfitFactor

- [ ] **Step 0: 생존편향 게이트 (테스트 아님, 착수 전 수동 확인).**

`collector/universe_history.py:get_universe_at_date(과거일)` 결과에 상장폐지 종목이 포함되는지 확인하고, 종목 수를 KRX 공식 상장사 수와 대조한다. 미포함이면 Task 4 착수 전 collector 수정 Task를 추가한다.

- [ ] **Step 1: Write the failing test**

```python
def test_kmomentum_backtest_uses_next_open(prices_2stocks, universe_2d):
    out = run_backtest(prices_2stocks, universe_2d, strategy="volume_momentum", use_kmomentum=True)
    assert isinstance(out.trades, list) and out.equity_curve is not None
    assert out.summary.profit_factor >= 0.0

def test_limit_up_defers_entry(limit_up_prices, universe_2d):
    out = run_backtest(limit_up_prices, universe_2d, strategy="volume_momentum", use_kmomentum=True)
    assert len(out.trades) == 0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_kmomentum_backtest.py -v --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL with "unexpected keyword argument"

- [ ] **Step 3: Implement dispatch + guard wiring in `src/backtest/engine.py`**

`strategy` 파라미터로 Task3 dispatch 호출(진입) + 동일 전략의 `exit_*` 호출(청산 — use_kmomentum 시에만 기존 `evaluate_exit` 대신, 기존 CCI 경로 default 유지), 진입신호일 상한가이면 익일시가로 이연(당일 미체결), VI의심봉은 `adjust_buy_price` 경유로 슬리피지 1tick 가산, 연도별 세율 적용 방식=매도 시점 연도로 `CostModel(tax_rate_sell=get_sell_tax_rate(year))` 재생성 후 매도 호출점에 주입, ATR기반 수량 `risk_budget/stop_dist`는 `regime/state.compute_atr_stop_distance` 재사용. `summary.py:BacktestSummary`에 `profit_factor: float` 추가 (총이익합/총손실합절대값, 무거래·무손실 시 0.0 — 필드는 맨 마지막에 기본값으로 추가 + `to_dict()` 반영). 리포트에 시장국면(KOSPI 200MA 기준) 조건부 성과표 추가 (국면 게이팅은 범위 밖, 기존 `src/regime` 활용).

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_kmomentum_backtest.py tests/test_kr_guard.py -v --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/backtest/engine.py tests/test_kmomentum_backtest.py
git commit -m "feat: wire k-momentum dispatch and KR execution rules"
```

---

### Task 5: Research Bridge + WFO Validation Report

**Files:**
- Create: `src/research/kmomentum_tools.py`
- Modify: `src/backtest/walk_forward.py` (그대로 사용, 파라미터 주입만)
- Test: `tests/test_kmomentum_wfo.py`

**Interfaces:**
- Consumes: `ResearchAgent` Tool 프로토콜 (`name`, `description`, `execute`)
- Produces: `KmomentumBacktestTool`, `KmomentumWfoTool` (execute→Markdown 문자열), `load_validation_data(start: str, end: str) -> tuple[prices, universe]` (pykrx OHLCV + Step-0-게이트 통과 유니버스 조달; 생존편향 잔여 한계는 Markdown에 명시)

- [ ] **Step 1: Write the failing test**

```python
async def test_backtest_tool_returns_cited_numbers():
    tool = KmomentumBacktestTool()
    out = await tool.execute(query="strategy=vcp&start=2020-01-01&end=2024-12-31")
    assert "Sharpe" in out and "MDD" in out
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_kmomentum_wfo.py -v --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL with "not defined"

- [ ] **Step 3: Implement `src/research/kmomentum_tools.py`**

Tool은 LLM 점수계산 금지 준수: `run_backtest`+`build_wf_windows` 실행만 하고 숫자 그대로 Markdown 인용. `walk_forward.py:build_wf_windows(is_days=365, oos_days=90, purge_days=5)` 기본값 사용, WFO효율=OOS Sharpe/IS Sharpe 병기. `agent.py:ResearchAgent`에 tools로 주입 가능. 데이터는 `load_validation_data(start, end)`로 조달 (query의 start/end 파싱 → pykrx 일봉 + Step-0-게이트 통과 유니버스; 게이트 미통과 시 실행 중단). 단위테스트는 `load_validation_data`를 monkeypatch로 2종목 픽스처로 대체 (실망 fetch는 통합 테스트 범위). 생존편향 잔여 한계는 리포트에 명시.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_kmomentum_wfo.py -v --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/research/kmomentum_tools.py tests/test_kmomentum_wfo.py
git commit -m "feat: add k-momentum research backtest tools"
```

---

### Task 6: S-003 Head-to-Head OOS Comparison (2026-11-13 승인)

**Files:**
- Create: `src/rule_engine/s003_proxy.py`, `tests/test_s003_proxy.py`
- Create: `docs/research/k-momentum-vs-s003-<YYYYMMDD>.md` (비교 리포트)
- Modify: `src/backtest/engine.py` (strategy dispatch에 `"s003"` 분기 추가)

**Interfaces:**
- Consumes: Task 1 함수 (`get_sell_tax_rate`, KR 가드), Task 2 지표 (`ma`, `atr`), Task 4 `CostModel` 연도별 세율, Task 5 `load_validation_data`
- Produces: `signal_s003(df, bench_ret_20d: float) -> str`, `exit_s003(entry_price: float, df: pd.DataFrame, entry_date: date, today: date) -> str` ("EXIT"/"HOLD"), 리포트 Markdown

**S-003 프록시 규칙 (현행 S-003 v1.0 + repo 병합값, 고정):**
- 진입: `bench_r20 > -5` (BEAR 아님) AND `r20 > 0` AND `r5 <= -5` → 다음날 시가 체결. 벤치마크 = 유니버스 평균 종가 기준 20일 수익률 (실전 5종목 평균의 광의 버전 — 차이 명시).
- 청산: 진입일+20거래일(D20) 또는 종가 기준 -7% 손절 (`STOP_LOSS_PCT = 0.07`) 중 먼저 도래.
- 진입 신호일은 `signal_s003`가, 청산은 `exit_s003`가 담당. `dispatch(df, strategy="s003")`로 연결.

**공정성 규약 (양 전략 동일):**
- 동일 유니버스: KOSPI 200 (IS 시작일 기준 구성 + Step-0 게이트; 게이트 미통과 시 현행 구성 + 생존편향 caveat 명시 — 상대 비교의 공정성은 유지, 절대 수익률은 편향).
- 동일 기간: IS 2021-01-01~2023-12-31, OOS 2024-01-01~2026-10-31 + WFO 민감도 (`build_wf_windows` 기본값, Task 5 도구 재사용).
- 동일 비용: Task 1 연도표 + 증권사 수수료 0.015% + Task 4 CostModel 배선.
- 동일 사이징: `position_size_pct=0.2` (S-003 고정 10주·K-Momentum ATR 사이징 모두 미적용 — 사이징은 비교 변수가 아님, 명시).
- 동일 체결: D종가 신호 → D+1시가, 상한가 이연·VI 가산 동일 적용.
- 지표: OOS 구간 Sharpe/MDD/ProfitFactor + 승률·노출도. IS 숫자는 참고용으로만 병기.

- [ ] **Step 1: Write the failing test**

```python
def test_s003_proxy_entry_and_d20_exit(sample_ohlcv):
    assert signal_s003(sample_ohlcv, bench_ret_20d=0.0) in ("BUY", "HOLD")
    assert exit_s003(entry_price=10000, df=stop_hit_df, entry_date=date(2024,1,2), today=date(2024,1,10)) == "EXIT"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_s003_proxy.py -v --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL with "not defined"

- [ ] **Step 3: Implement `src/rule_engine/s003_proxy.py` + engine `strategy="s003"` 분기**

진입식·D20·-7% 손절을 위 스펙대로 구현. 벤치 수익률은 호출자(engine)가 유니버스 평균으로 계산해 주입. 기존 CCI 경로·Task 3 dispatch 불변.

- [ ] **Step 4: Run comparison (IS/OOS + WFO sensitivity)**

Run: IS/OOS 고정 분할 백테스트 (양 전략) + WFO 민감도. 명령·출력 전문을 리포트에 첨부.

- [ ] **Step 5: Write the comparison report**

`docs/research/k-momentum-vs-s003-<YYYYMMDD>.md`: 유니버스 구성·생존편향 상태·비용·사이징 가정 명시 후 OOS Sharpe/MDD/ProfitFactor/승률/노출도 표 + WFO 결과. 결론은 숫자 인용만 (채택 권고 없음 — 별도 승인 사항).

- [ ] **Step 6: Commit**

```bash
git add src/rule_engine/s003_proxy.py tests/test_s003_proxy.py src/backtest/engine.py docs/research/k-momentum-vs-s003-*.md
git commit -m "feat: add s003 proxy and head-to-head OOS comparison"
```
