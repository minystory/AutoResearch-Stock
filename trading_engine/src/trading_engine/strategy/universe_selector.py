"""실제 투자자 관점 동적 유니버스 선정기 (Layer 1 Hygiene + Layer 2 CCI Qualification)."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Protocol

import numpy as np
import pandas as pd

from trading_engine.strategy.candidate_ranker import CandidateRanker
from trading_engine.strategy_def.schemas import RankingDefinition, UniverseDefinition

_KRX_CODE_LEN = 6

# 명시적으로 알려진 KRX ETF/인버스/단기자금 코드 집합 (코드 접두사 오탐 방지용).
DEFAULT_KNOWN_ETF_CODES: frozenset[str] = frozenset(
    {
        "069500",
        "102110",
        "114800",
        "122630",
        "130730",
        "132030",
        "138230",
        "139220",
        "139230",
        "139240",
        "139250",
        "139260",
        "139270",
        "139280",
        "139290",
        "140700",
        "140710",
        "143850",
        "152380",
        "227540",
        "227550",
        "227560",
        "229200",
        "233740",
        "252670",
    }
)


@dataclass(frozen=True)
class InstrumentMetadata:
    """종목 속성 메타데이터 (보통주/ETF/우선주/관리종목 구분)."""

    symbol: str
    is_etf: bool = False
    is_preferred: bool = False
    is_managed: bool = False
    is_spac: bool = False


@dataclass(frozen=True)
class FundamentalSnapshot:
    """종목 펀더멘털/신용 메타데이터 스냅샷 (v2.0 펀더멘털 및 우량 필터용)."""

    symbol: str
    operating_income_ttm: float | None = None
    credit_ratio: float | None = None
    net_income_ttm: float | None = None
    equity: float | None = None
    debt_ratio: float | None = None
    roa_op: float | None = None
    d_roa_op: float | None = None
    roe: float | None = None
    asof_date: date | datetime | None = None


@dataclass(frozen=True)
class SelectionResult:
    """단계별 유니버스·우량우상향 필터·횡단면 랭킹 감사 결과."""

    timestamp: datetime
    stage1_symbols: list[str]
    stage2_symbols: list[str]
    ranked_symbols: list[str]
    scores: dict[str, float] = field(default_factory=dict)
    rejection_counts: dict[str, int] = field(default_factory=dict)


class UniverseSelector(Protocol):
    """특정 시점 ts의 투자 가능 유니버스 종목 코드 목록을 반환하는 프로토콜."""

    def select(self, ts: datetime) -> list[str]: ...


def is_krx_common_stock_code(
    symbol: str,
    *,
    known_etf_codes: frozenset[str] = DEFAULT_KNOWN_ETF_CODES,
    exclude_preferred: bool = True,
    exclude_etf: bool = True,
) -> bool:
    """종목 코드 규칙으로 KRX 보통주 여부를 판별한다(접두사 오탐 없이 끝자리 0 확인)."""
    if len(symbol) != _KRX_CODE_LEN or not symbol.isdigit():
        return False
    if exclude_etf and symbol in known_etf_codes:
        return False
    return not (exclude_preferred and not symbol.endswith("0"))


def _cci_col_name(period: int) -> str:
    return f"cci_{period}"


@dataclass
class SelectorPanelCache:
    """유니버스 선정기 고속 조회를 위한 사전 인덱싱 NumPy 패널 캐시."""

    row_index: dict[str, dict[datetime, int]]
    date_to_symbols: dict[datetime, list[str]]
    price_arrays: dict[str, dict[str, np.ndarray]]
    feature_arrays: dict[str, dict[str, np.ndarray]]
    feature_lengths: dict[str, int]

    @classmethod
    def from_frames(
        cls,
        prices: Mapping[str, pd.DataFrame],
        features: Mapping[str, pd.DataFrame],
    ) -> SelectorPanelCache:
        """종목별 OHLCV 및 Feature DataFrame에서 NumPy 배열 캐시를 구축한다."""
        row_index: dict[str, dict[datetime, int]] = {}
        date_to_symbols: dict[datetime, list[str]] = {}
        price_arrays: dict[str, dict[str, np.ndarray]] = {}
        feature_arrays: dict[str, dict[str, np.ndarray]] = {}
        feature_lengths: dict[str, int] = {}

        for sym, p_df in prices.items():
            if p_df.empty:
                continue
            ts_arr = pd.to_datetime(p_df["timestamp"]).dt.tz_localize(None).dt.to_pydatetime()
            sym_idx: dict[datetime, int] = {}
            for i, dt_val in enumerate(ts_arr):
                sym_idx[dt_val] = i
                date_to_symbols.setdefault(dt_val, []).append(sym)
            row_index[sym] = sym_idx
            price_arrays[sym] = {
                col: pd.to_numeric(p_df[col], errors="coerce").to_numpy(dtype=float)
                for col in ("open", "high", "low", "close", "volume")
            }
            f_df = features.get(sym)
            if f_df is not None:
                feature_lengths[sym] = len(f_df)
                feature_arrays[sym] = {
                    col: pd.to_numeric(f_df[col], errors="coerce").to_numpy(dtype=float)
                    for col in f_df.columns
                    if col not in ("timestamp", "symbol")
                }

        for syms in date_to_symbols.values():
            syms.sort()

        return cls(
            row_index=row_index,
            date_to_symbols=date_to_symbols,
            price_arrays=price_arrays,
            feature_arrays=feature_arrays,
            feature_lengths=feature_lengths,
        )


def _array_val(arrays: dict[str, np.ndarray], col: str, idx: int) -> float | None:
    arr = arrays.get(col)
    if arr is None or idx < 0 or idx >= len(arr):
        return None
    val = float(arr[idx])
    return val if math.isfinite(val) else None


def _is_positive_finite(raw: float | None) -> bool:
    if raw is None:
        return False
    val = float(raw)
    return math.isfinite(val) and val > 0.0


def _is_in_unit_range(raw: float | None, upper: float) -> bool:
    if raw is None:
        return False
    val = float(raw)
    return math.isfinite(val) and 0.0 <= val <= upper


def _is_positive_val(arrays: dict[str, np.ndarray], col: str, idx: int) -> bool:
    val = _array_val(arrays, col, idx)
    return val is not None and val > 0.0


class CciTunedUniverseSelector:
    """Layer 1(실행 hygiene) + Layer 2(다중 기간 CCI 눌림 관찰군) 유니버스 선정기."""

    def __init__(  # noqa: PLR0913
        self,
        definition: UniverseDefinition,
        *,
        prices: Mapping[str, pd.DataFrame] | SelectorPanelCache,
        features: Mapping[str, pd.DataFrame] | None = None,
        metadata: Mapping[str, InstrumentMetadata] | None = None,
        fundamentals: (
            Mapping[str, FundamentalSnapshot]
            | Callable[[str, datetime], FundamentalSnapshot | None]
            | None
        ) = None,
        pit_universe: (
            AbstractSet[str]
            | Mapping[datetime, AbstractSet[str]]
            | Callable[[datetime], AbstractSet[str]]
            | None
        ) = None,
    ) -> None:
        cache = (
            prices
            if isinstance(prices, SelectorPanelCache)
            else SelectorPanelCache.from_frames(prices, features or {})
        )
        self._init_with_cache(
            definition=definition,
            cache=cache,
            metadata=metadata,
            fundamentals=fundamentals,
            pit_universe=pit_universe,
        )

    @classmethod
    def from_cache(
        cls,
        definition: UniverseDefinition,
        cache: SelectorPanelCache,
        *,
        metadata: Mapping[str, InstrumentMetadata] | None = None,
        fundamentals: (
            Mapping[str, FundamentalSnapshot]
            | Callable[[str, datetime], FundamentalSnapshot | None]
            | None
        ) = None,
        pit_universe: (
            AbstractSet[str]
            | Mapping[datetime, AbstractSet[str]]
            | Callable[[datetime], AbstractSet[str]]
            | None
        ) = None,
    ) -> CciTunedUniverseSelector:
        """사전 구축된 SelectorPanelCache를 재사용해 선정기 인스턴스를 생성한다."""
        return cls(
            definition,
            prices=cache,
            metadata=metadata,
            fundamentals=fundamentals,
            pit_universe=pit_universe,
        )

    def _init_with_cache(
        self,
        *,
        definition: UniverseDefinition,
        cache: SelectorPanelCache,
        metadata: Mapping[str, InstrumentMetadata] | None,
        fundamentals: (
            Mapping[str, FundamentalSnapshot]
            | Callable[[str, datetime], FundamentalSnapshot | None]
            | None
        ),
        pit_universe: (
            AbstractSet[str]
            | Mapping[datetime, AbstractSet[str]]
            | Callable[[datetime], AbstractSet[str]]
            | None
        ) = None,
    ) -> None:
        self._def = definition
        self._cache = cache
        self._metadata = metadata or {}
        self._known_etf_codes = DEFAULT_KNOWN_ETF_CODES
        self._fundamentals = fundamentals
        self._pit_universe = pit_universe

    def _passes_metadata(self, symbol: str) -> bool:
        meta = self._metadata.get(symbol)
        if meta is not None:
            if self._def.exclude_etf and meta.is_etf:
                return False
            if self._def.exclude_preferred and meta.is_preferred:
                return False
            if self._def.exclude_managed and meta.is_managed:
                return False
            return not meta.is_spac
        return is_krx_common_stock_code(
            symbol,
            known_etf_codes=self._known_etf_codes,
            exclude_preferred=self._def.exclude_preferred,
            exclude_etf=self._def.exclude_etf,
        )

    def _resolve_fundamental(self, symbol: str, ts: datetime) -> FundamentalSnapshot | None:
        if self._fundamentals is None:
            return None
        if callable(self._fundamentals):
            return self._fundamentals(symbol, ts)
        return self._fundamentals.get(symbol)

    def _passes_overheat_guard(self, f_arr: dict[str, np.ndarray], idx: int) -> bool:
        if not self._def.use_overheat_guard:
            return True
        atr_val = _array_val(f_arr, "atr_pct", idx)
        rvol_val = _array_val(f_arr, "rvol_med_20", idx)
        if atr_val is None or rvol_val is None:
            return False
        return atr_val <= self._def.max_atr_pct and rvol_val <= self._def.max_rvol_med20

    def _is_fresh_fundamental(self, snap: FundamentalSnapshot, ts: datetime) -> bool:
        max_stale = self._def.max_fundamental_stale_days
        if max_stale is None:
            return True
        if snap.asof_date is None:
            return False
        asof_day = snap.asof_date.date() if isinstance(snap.asof_date, datetime) else snap.asof_date
        age_days = (ts.date() - asof_day).days
        return 0 <= age_days <= max_stale

    def _passes_debt_and_credit(self, snap: FundamentalSnapshot) -> bool:
        debt_ok = self._def.max_debt_ratio is None or (
            _is_positive_finite(snap.equity)
            and _is_in_unit_range(snap.debt_ratio, self._def.max_debt_ratio)
        )
        credit_ok = self._def.max_credit_ratio is None or _is_in_unit_range(
            snap.credit_ratio, self._def.max_credit_ratio
        )
        return debt_ok and credit_ok

    def _passes_fundamental_guard(self, symbol: str, ts: datetime) -> bool:
        if not self._def.use_fundamental_guard:
            return True
        snap = self._resolve_fundamental(symbol, ts)
        if snap is None or not self._is_fresh_fundamental(snap, ts):
            return False
        if not _is_positive_finite(snap.operating_income_ttm):
            return False
        if self._def.require_positive_net_income and not _is_positive_finite(snap.net_income_ttm):
            return False
        return self._passes_debt_and_credit(snap)

    def _resolve_pit_universe(self, ts: datetime) -> AbstractSet[str] | None:
        if self._pit_universe is None:
            return None
        if callable(self._pit_universe):
            return self._pit_universe(ts)
        if isinstance(self._pit_universe, Mapping):
            return self._pit_universe.get(ts, frozenset())
        return self._pit_universe

    def _valid_positive_ohlcv_idx(self, p_arr: dict[str, np.ndarray], idx: int) -> float | None:
        o_px = float(p_arr["open"][idx])
        h_px = float(p_arr["high"][idx])
        l_px = float(p_arr["low"][idx])
        c_px = float(p_arr["close"][idx])
        vol = float(p_arr["volume"][idx])
        if (
            math.isfinite(o_px)
            and math.isfinite(h_px)
            and math.isfinite(l_px)
            and math.isfinite(c_px)
            and math.isfinite(vol)
            and o_px > 0.0
            and h_px > 0.0
            and l_px > 0.0
            and c_px > 0.0
            and vol > 0.0
        ):
            return c_px
        return None

    def _check_price_and_guards(
        self, symbol: str, ts: datetime, idx: int
    ) -> str | None:
        close_px = self._valid_positive_ohlcv_idx(self._cache.price_arrays[symbol], idx)
        if close_px is None:
            return "UNTRADABLE"
        if (self._def.min_price is not None and close_px < self._def.min_price) or (
            self._def.max_price is not None and close_px > self._def.max_price
        ):
            return "PRICE_BOUNDS"
        f_arr = self._cache.feature_arrays[symbol]
        if not self._passes_liquidity(f_arr, idx):
            return "ILLIQUID"
        if not self._passes_overheat_guard(f_arr, idx):
            return "OVERHEAT"
        if not self._passes_fundamental_guard(symbol, ts):
            return "FUND_FAILED"
        return None

    def _evaluate_stage1_with_reason(
        self,
        symbol: str,
        ts: datetime,
        pit_members: AbstractSet[str] | None,
    ) -> tuple[int | None, str | None]:
        if not self._passes_metadata(symbol):
            return None, "NON_COMMON"
        if pit_members is not None and symbol not in pit_members:
            return None, "NOT_IN_PIT_TOP_N"
        idx = self._cache.row_index.get(symbol, {}).get(ts)
        f_len = self._cache.feature_lengths.get(symbol, 0)
        if idx is None or idx + 1 < self._def.min_history_bars or idx < 1 or idx >= f_len:
            return None, "WARMUP"
        err = self._check_price_and_guards(symbol, ts, idx)
        return (None, err) if err is not None else (idx, None)

    def _evaluate_stage1(self, symbol: str, ts: datetime) -> int | None:
        pit_members = self._resolve_pit_universe(ts)
        idx, _ = self._evaluate_stage1_with_reason(symbol, ts, pit_members)
        return idx

    def _passes_liquidity(self, f_arr: dict[str, np.ndarray], idx: int) -> bool:
        if self._def.min_adtv20 is not None:
            adtv_val = _array_val(f_arr, "adtv_20", idx)
            if adtv_val is None or adtv_val < self._def.min_adtv20:
                return False
        return True

    def _passes_pullback_depth(self, f_arr: dict[str, np.ndarray], idx: int) -> bool:
        if self._def.pullback_atr_min is None and self._def.pullback_atr_max is None:
            return True
        pb_atr = _array_val(f_arr, "pullback_depth_atr", idx)
        if pb_atr is None:
            return False
        min_ok = self._def.pullback_atr_min is None or pb_atr >= self._def.pullback_atr_min
        max_ok = self._def.pullback_atr_max is None or pb_atr <= self._def.pullback_atr_max
        return min_ok and max_ok

    def _passes_vol_guard(
        self, p_arr: dict[str, np.ndarray], f_arr: dict[str, np.ndarray], idx: int
    ) -> bool:
        if not self._def.use_vol_guard:
            return True
        # 고가==저가 바는 CLV가 정의되지 않으므로 거래량 확인 가드에서 제외
        if float(p_arr["high"][idx]) <= float(p_arr["low"][idx]):
            return False
        clv_val = _array_val(f_arr, "close_position", idx)
        rvol_val = _array_val(f_arr, "rvol_med_20", idx)
        return (
            clv_val is not None
            and rvol_val is not None
            and clv_val >= self._def.min_clv
            and rvol_val >= self._def.min_rvol_med20
        )

    def _uptrend_rejection_reason(self, f_arr: dict[str, np.ndarray], idx: int) -> str | None:
        if self._def.require_above_ma60 and not _is_positive_val(f_arr, "close_ma60", idx):
            return "BELOW_MA60"
        if self._def.require_above_ma120 and not _is_positive_val(f_arr, "close_ma120", idx):
            return "BELOW_MA120"
        if self._def.require_ma20_slope:
            slope_20 = _array_val(f_arr, "ma20_slope_5d", idx)
            min_slope = self._def.min_ma20_slope_pct
            if slope_20 is None or (slope_20 <= 0.0 if min_slope == 0.0 else slope_20 < min_slope):
                return "MA20_SLOPE"
        if self._def.min_signed_er_60 is not None:
            s_er = _array_val(f_arr, "signed_er_60", idx)
            if s_er is None or s_er < self._def.min_signed_er_60:
                return "SIGNED_ER_BELOW_MIN"
        if self._def.min_high_252_ratio is not None:
            h_ratio = _array_val(f_arr, "high_252_ratio", idx)
            if h_ratio is None or h_ratio < self._def.min_high_252_ratio:
                return "HIGH_252_BELOW_MIN"
        return None

    def _stage2_rejection_reason(self, symbol: str, idx: int) -> str | None:
        p_arr = self._cache.price_arrays[symbol]
        f_arr = self._cache.feature_arrays[symbol]
        trend_err = self._uptrend_rejection_reason(f_arr, idx)
        if trend_err is not None:
            return trend_err
        if not self._passes_pullback_depth(f_arr, idx):
            return "PULLBACK_RANGE"
        if not self._passes_vol_guard(p_arr, f_arr, idx):
            return "VOL_GUARD"
        if self._def.mode == "quality_uptrend":
            return None
        return None if self._passes_cci_qualification(f_arr, idx) else "CCI_QUALIFICATION"

    def _passes_stage2_structure(self, symbol: str, idx: int) -> bool:
        return self._stage2_rejection_reason(symbol, idx) is None

    def _passes_cci_qualification(self, f_arr: dict[str, np.ndarray], idx: int) -> bool:
        fast_col = _cci_col_name(self._def.cci_pullback_period)
        slow_col = _cci_col_name(self._def.cci_trend_period)
        fast_arr = f_arr.get(fast_col)
        if fast_arr is None:
            return False

        if self._def.mode == "cci9_pullback":
            prev_val = _array_val(f_arr, fast_col, idx - 1)
            return prev_val is not None and prev_val <= self._def.cci_oversold_level

        if self._def.cci_trend_min is not None:
            slow_val = _array_val(f_arr, slow_col, idx)
            if slow_val is None or slow_val < self._def.cci_trend_min:
                return False

        lookback = max(1, self._def.oversold_lookback_bars)
        start_pos = max(0, idx - lookback)
        prev_slice = fast_arr[start_pos:idx]
        valid_prev = prev_slice[np.isfinite(prev_slice)]
        return len(valid_prev) > 0 and float(np.min(valid_prev)) <= self._def.cci_oversold_level

    def extract_factor_features(
        self,
        ts: datetime,
        symbols: Sequence[str],
    ) -> dict[str, dict[str, Any]]:
        """종목별 기술적 피처와 PIT 펀더멘털 필드를 횡단면 랭킹용 딕셔너리로 결합한다."""
        out: dict[str, dict[str, Any]] = {}
        for sym in symbols:
            idx = self._cache.row_index.get(sym, {}).get(ts)
            if idx is None:
                continue
            f_arr = self._cache.feature_arrays[sym]
            feat_map: dict[str, Any] = {
                col: _array_val(f_arr, col, idx) for col in f_arr
            }
            snap = self._resolve_fundamental(sym, ts)
            if snap is not None:
                feat_map.update(
                    {
                        "operating_income_ttm": snap.operating_income_ttm,
                        "credit_ratio": snap.credit_ratio,
                        "net_income_ttm": snap.net_income_ttm,
                        "equity": snap.equity,
                        "debt_ratio": snap.debt_ratio,
                        "roa_op": snap.roa_op,
                        "d_roa_op": snap.d_roa_op,
                        "roe": snap.roe,
                    }
                )
            out[sym] = feat_map
        return out

    def _collect_staged_with_counts(
        self, ts: datetime
    ) -> tuple[list[str], list[str], dict[str, int]]:
        counts: Counter[str] = Counter()
        if self._def.mode == "fixed":
            fixed_stage1: list[str] = []
            for sym in self._def.symbols:
                if self._passes_metadata(sym):
                    fixed_stage1.append(sym)
                else:
                    counts["NON_COMMON"] += 1
            return fixed_stage1, list(fixed_stage1), dict(counts)

        pit_members = self._resolve_pit_universe(ts)
        stage1: list[str] = []
        stage2: list[str] = []
        for sym in self._cache.date_to_symbols.get(ts, ()):
            idx, s1_reason = self._evaluate_stage1_with_reason(sym, ts, pit_members)
            if idx is None:
                if s1_reason is not None:
                    counts[s1_reason] += 1
                continue
            stage1.append(sym)
            s2_reason = self._stage2_rejection_reason(sym, idx)
            if s2_reason is None:
                stage2.append(sym)
            else:
                counts[s2_reason] += 1
        return stage1, stage2, dict(counts)

    def _apply_ranking(
        self,
        ts: datetime,
        staged: tuple[list[str], list[str]],
        candidates: list[str],
        *,
        ranker: CandidateRanker | None,
        ranking_def: RankingDefinition | None,
    ) -> tuple[list[str], dict[str, float]]:
        stage1_symbols, stage2_symbols = staged
        active_def = ranking_def or (ranker.definition if ranker is not None else None)
        if active_def is None or not candidates:
            limit = active_def.max_candidates if active_def is not None else None
            return (candidates[:limit] if limit is not None else candidates), {}

        effective_ranker = ranker or CandidateRanker(active_def)
        ref_symbols = stage2_symbols if active_def.rank_reference == "stage2" else stage1_symbols
        if active_def.score_factors:
            ref_feats = self.extract_factor_features(ts, ref_symbols)
            scored = effective_ranker.score_weighted_factors(
                ref_feats,
                candidates,
                active_def.score_factors,
                max_candidates=active_def.max_candidates,
            )
            return [sym for sym, _ in scored], dict(scored)
        if active_def.factor_weights is not None:
            s1_factors, _ = self.extract_ranking_features(ts, ref_symbols, candidates)
            scored = effective_ranker.score_quality_cross_sectional(
                s1_factors, candidates, weights=active_def.factor_weights
            )
            return [sym for sym, _ in scored], dict(scored)
        _, s2_cands = self.extract_ranking_features(ts, ref_symbols, candidates)
        return effective_ranker.rank(s2_cands), {}

    def select_with_details(
        self,
        ts: datetime,
        ranker: CandidateRanker | None = None,
        *,
        ranking_def: RankingDefinition | None = None,
        entry_filter: Callable[[str], bool] | None = None,
    ) -> SelectionResult:
        """Stage 1 -> Stage 2 -> Stage 3 횡단면 랭킹과 탈락 사유 통계를 반환한다."""
        stage1_symbols, stage2_symbols, rejection_counts = self._collect_staged_with_counts(ts)
        candidates = (
            [sym for sym in stage2_symbols if entry_filter(sym)]
            if entry_filter is not None
            else list(stage2_symbols)
        )
        ranked_symbols, scores_map = self._apply_ranking(
            ts,
            (stage1_symbols, stage2_symbols),
            candidates,
            ranker=ranker,
            ranking_def=ranking_def,
        )
        return SelectionResult(
            timestamp=ts,
            stage1_symbols=stage1_symbols,
            stage2_symbols=stage2_symbols,
            ranked_symbols=ranked_symbols,
            scores=scores_map,
            rejection_counts=rejection_counts,
        )

    def select_staged(self, ts: datetime) -> tuple[list[str], list[str]]:
        """ts 시점 Stage 1 통과 전체 모수와 Stage 2 구조 필터 통과 후보를 분리 반환한다."""
        if self._def.mode == "fixed":
            fixed = [s for s in self._def.symbols if self._passes_metadata(s)]
            return fixed, list(fixed)
        pit_members = self._resolve_pit_universe(ts)
        stage1_symbols: list[str] = []
        stage2_symbols: list[str] = []
        for sym in self._cache.date_to_symbols.get(ts, ()):
            idx, _ = self._evaluate_stage1_with_reason(sym, ts, pit_members)
            if idx is None:
                continue
            stage1_symbols.append(sym)
            if self._passes_stage2_structure(sym, idx):
                stage2_symbols.append(sym)
        return stage1_symbols, stage2_symbols

    def select(self, ts: datetime) -> list[str]:
        """ts 이하 확정 데이터만 사용해 Stage 2까지 통과한 종목 코드 리스트를 반환한다."""
        _, stage2_symbols = self.select_staged(ts)
        return stage2_symbols

    def extract_ranking_features(
        self,
        ts: datetime,
        stage1_symbols: Sequence[str],
        stage2_symbols: Sequence[str],
        *,
        cci_fast_period: int | None = None,
        cci_slow_period: int | None = None,
    ) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
        """Stage 1 모수 팩터와 Stage 2 후보 랭킹용 피처 딕셔너리를 추출한다."""
        fast_col = _cci_col_name(cci_fast_period or self._def.cci_pullback_period)
        slow_col = _cci_col_name(cci_slow_period or self._def.cci_trend_period)
        stage1_factors: dict[str, dict[str, Any]] = {}
        stage2_candidates: dict[str, dict[str, Any]] = {}

        for sym in stage1_symbols:
            idx = self._cache.row_index.get(sym, {}).get(ts)
            if idx is None:
                continue
            f_arr = self._cache.feature_arrays[sym]
            stage1_factors[sym] = {
                "return_60d": _array_val(f_arr, "return_60d", idx),
                "flow_score_5": _array_val(f_arr, "flow_score_5", idx),
                "buy_pressure": _array_val(f_arr, "buy_pressure", idx),
                "er_60": _array_val(f_arr, "er_60", idx),
            }

        for sym in stage2_symbols:
            idx = self._cache.row_index.get(sym, {}).get(ts)
            if idx is None or idx < 1:
                continue
            f_arr = self._cache.feature_arrays[sym]
            cur_fast = _array_val(f_arr, fast_col, idx)
            prev_fast = _array_val(f_arr, fast_col, idx - 1)
            vr20 = _array_val(f_arr, "volume_ratio_20", idx)
            if cur_fast is None or prev_fast is None or vr20 is None:
                continue
            slow_val = _array_val(f_arr, slow_col, idx)
            spread_val = (slow_val - prev_fast) if slow_val is not None else -prev_fast
            stage2_candidates[sym] = {
                "symbol": sym,
                "cci_spread": spread_val,
                "cci_momentum": cur_fast - prev_fast,
                "cci_fast": cur_fast,
                "cci_fast_prev": prev_fast,
                "cci_slow": slow_val,
                "cci_9": _array_val(f_arr, "cci_9", idx),
                "cci_9_prev": _array_val(f_arr, "cci_9", idx - 1),
                "volume_ratio_20": vr20,
                "atr_pct": _array_val(f_arr, "atr_pct", idx),
                "return_60d": _array_val(f_arr, "return_60d", idx),
                "pullback_depth_atr": _array_val(f_arr, "pullback_depth_atr", idx),
                "rvol_med_20": _array_val(f_arr, "rvol_med_20", idx),
                "log_vol_z_20": _array_val(f_arr, "log_vol_z_20", idx),
                "buy_pressure": _array_val(f_arr, "buy_pressure", idx),
                "er_60": _array_val(f_arr, "er_60", idx),
            }
        return stage1_factors, stage2_candidates
