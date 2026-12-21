"""실제 투자자 관점 횡단면 후보 랭킹기 (Cross-Sectional Candidate Ranker)."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import pandas as pd

from trading_engine.strategy_def.schemas import RankingDefinition, RankingRule

_FACTOR_COUNT = 4
_FACTOR_ALIASES: tuple[tuple[str, ...], ...] = (
    ("return_60d", "rs_60"),
    ("flow_score_5", "flow5"),
    ("buy_pressure",),
    ("er_60",),
)


def _default_rules() -> list[RankingRule]:
    return [
        RankingRule(feature="cci_spread", ascending=False),
        RankingRule(feature="cci_momentum", ascending=False),
        RankingRule(feature="volume_ratio_20", ascending=False),
        RankingRule(feature="symbol", ascending=True),
    ]


class CandidateRanker:
    """선언형 RankingDefinition에 따라 후보 종목 우선순위를 결정론적으로 정렬한다."""

    def __init__(self, definition: RankingDefinition | None = None) -> None:
        self._def = definition or RankingDefinition()
        self._rules = list(self._def.rules) if self._def.rules else _default_rules()

    def rank(self, candidates_features: Mapping[str, Mapping[str, Any]]) -> list[str]:
        """후보별 feature 딕셔너리를 받아 결측 없는 후보만 규칙 순서대로 정렬한다."""
        valid_rows: list[tuple[str, dict[str, float | str]]] = []
        numeric_features = [r.feature for r in self._rules if r.feature != "symbol"]

        for symbol, feat_map in candidates_features.items():
            parsed: dict[str, float | str] = {"symbol": symbol}
            ok = True
            for fname in numeric_features:
                raw = feat_map.get(fname)
                if raw is None:
                    ok = False
                    break
                try:
                    val = float(raw)
                except (TypeError, ValueError):
                    ok = False
                    break
                if not math.isfinite(val):
                    ok = False
                    break
                parsed[fname] = val
            if ok:
                valid_rows.append((symbol, parsed))

        # Python Timsort의 안정성을 이용해 하위 우선순위 규칙부터 역순 정렬
        ordered = list(valid_rows)
        has_symbol_rule = any(r.feature == "symbol" for r in self._rules)
        if not has_symbol_rule:
            ordered.sort(key=lambda item: item[0])

        for rule in reversed(self._rules):
            if rule.feature == "symbol":
                ordered.sort(key=lambda item: item[0], reverse=not rule.ascending)
            else:
                feat_key = rule.feature

                def _feature_sort_key(
                    item: tuple[str, dict[str, float | str]],
                    key_name: str = feat_key,
                ) -> float:
                    return float(item[1][key_name])

                ordered.sort(
                    key=_feature_sort_key,
                    reverse=not rule.ascending,
                )

        ranked_symbols = [sym for sym, _ in ordered]
        if self._def.max_candidates is not None:
            return ranked_symbols[: self._def.max_candidates]
        return ranked_symbols

    def score_quality_cross_sectional(
        self,
        stage1_features: Mapping[str, Mapping[str, Any]],
        stage2_symbols: Iterable[str],
        weights: Sequence[float] | None = None,
    ) -> list[tuple[str, float]]:
        """Stage 1 전체 유효 모수 기준으로 4-팩터 RankPct(0, 1] 품질 점수를 계산한다.

        가중치(w_rs60, w_flow5, w_buy_pressure, w_er60) 중 w_i > 0인 활성 팩터에 대해
        하나라도 None/NaN/Inf가 포함된 종목은 0 또는 0.5로 대체하지 않고 명시적으로 제외한다.
        """
        w_vals, total_w = _resolve_factor_weights(weights, self._def.factor_weights)
        active_indices = [idx for idx, w in enumerate(w_vals) if w > 0.0]
        valid_symbols, factor_columns = _collect_valid_stage1_factors(
            stage1_features, active_indices
        )
        n_valid = len(valid_symbols)
        if n_valid == 0:
            return []

        scores = [0.0] * n_valid
        for idx in active_indices:
            rank_pct = (
                pd.Series(factor_columns[idx], dtype=float).rank(ascending=True, method="average")
                / n_valid
            )
            w_norm = w_vals[idx] / total_w
            for pos, rp in enumerate(rank_pct.to_numpy(dtype=float)):
                scores[pos] += w_norm * float(rp)

        score_by_symbol = dict(zip(valid_symbols, scores, strict=True))
        scored = [
            (sym, float(score_by_symbol[sym]))
            for sym in set(stage2_symbols)
            if sym in score_by_symbol
        ]
        scored.sort(key=lambda item: (-item[1], item[0]))
        if self._def.max_candidates is not None:
            return scored[: self._def.max_candidates]
        return scored


def _resolve_factor_weights(
    weights: Sequence[float] | None,
    default_weights: tuple[float, float, float, float] | None,
) -> tuple[list[float], float]:
    resolved = weights if weights is not None else default_weights
    if resolved is None:
        raise ValueError("weights 또는 RankingDefinition.factor_weights가 필요합니다.")
    if len(resolved) != _FACTOR_COUNT:
        raise ValueError("factor_weights는 길이 4의 시퀀스여야 합니다.")
    w_vals = [float(w) for w in resolved]
    if any(not math.isfinite(w) or w < 0.0 for w in w_vals):
        raise ValueError("factor_weights 각 원소는 0 이상의 유한 숫자여야 합니다.")
    total_w = sum(w_vals)
    if total_w <= 0.0:
        raise ValueError("factor_weights 중 최소 1개 이상은 양수여야 합니다.")
    return w_vals, total_w


def _collect_valid_stage1_factors(
    stage1_features: Mapping[str, Mapping[str, Any]],
    active_indices: list[int],
) -> tuple[list[str], dict[int, list[float]]]:
    valid_symbols: list[str] = []
    factor_columns: dict[int, list[float]] = {idx: [] for idx in active_indices}
    for sym in sorted(stage1_features):
        feat_map = stage1_features[sym]
        row_vals = [
            _extract_finite_factor(feat_map, _FACTOR_ALIASES[idx])
            for idx in active_indices
        ]
        if any(val is None for val in row_vals):
            continue
        valid_symbols.append(sym)
        for idx, val in zip(active_indices, row_vals, strict=True):
            assert val is not None
            factor_columns[idx].append(val)
    return valid_symbols, factor_columns


def _extract_finite_factor(feat_map: Mapping[str, Any], aliases: tuple[str, ...]) -> float | None:
    for key in aliases:
        if key not in feat_map:
            continue
        raw = feat_map[key]
        if raw is None or isinstance(raw, bool):
            return None
        try:
            val = float(raw)
        except (TypeError, ValueError):
            return None
        return val if math.isfinite(val) else None
    return None
