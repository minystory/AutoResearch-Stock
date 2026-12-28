"""실제 투자자 관점 횡단면 후보 랭킹기 (Cross-Sectional Candidate Ranker)."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import pandas as pd

from trading_engine.strategy_def.schemas import (
    RankingDefinition,
    RankingRule,
    WeightedFactorRule,
)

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

    @property
    def definition(self) -> RankingDefinition:
        """랭킹 정의 설정을 반환한다."""
        return self._def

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
        specs = [
            (_FACTOR_ALIASES[idx], w / total_w, True)
            for idx, w in enumerate(w_vals)
            if w > 0.0
        ]
        return _score_rank_pct_specs(
            stage1_features,
            stage2_symbols,
            specs,
            max_candidates=self._def.max_candidates,
        )

    def score_weighted_factors(
        self,
        reference_features: Mapping[str, Mapping[str, Any]],
        candidate_symbols: Iterable[str],
        factor_rules: Sequence[WeightedFactorRule] | None = None,
        *,
        max_candidates: int | None = None,
    ) -> list[tuple[str, float]]:
        """임의의 가중 팩터 규칙(higher_is_better 포함)으로 RankPct 점수를 계산한다."""
        rules = list(factor_rules) if factor_rules is not None else list(self._def.score_factors)
        if not rules:
            raise ValueError("factor_rules 또는 RankingDefinition.score_factors가 필요합니다.")
        active: list[tuple[tuple[str, ...], float, bool]] = []
        total_w = 0.0
        for r in rules:
            w = float(r.weight)
            if not math.isfinite(w) or w < 0.0:
                raise ValueError(f"팩터 가중치는 0 이상의 유한 숫자여야 합니다: {r}")
            if w > 0.0:
                total_w += w
                active.append(((r.feature,), w, r.higher_is_better))
        if total_w <= 0.0:
            raise ValueError("최소 1개 이상의 팩터 weight가 양수여야 합니다.")
        norm_specs = [(aliases, w / total_w, hib) for aliases, w, hib in active]
        limit = max_candidates if max_candidates is not None else self._def.max_candidates
        return _score_rank_pct_specs(
            reference_features,
            candidate_symbols,
            norm_specs,
            max_candidates=limit,
        )


def _score_rank_pct_specs(
    reference_features: Mapping[str, Mapping[str, Any]],
    candidate_symbols: Iterable[str],
    specs: Sequence[tuple[tuple[str, ...], float, bool]],
    *,
    max_candidates: int | None,
) -> list[tuple[str, float]]:
    valid_symbols: list[str] = []
    columns: list[list[float]] = [[] for _ in specs]
    for sym in sorted(reference_features):
        feat_map = reference_features[sym]
        row_vals = [_extract_finite_factor(feat_map, aliases) for aliases, _, _ in specs]
        if any(val is None for val in row_vals):
            continue
        valid_symbols.append(sym)
        for pos, val in enumerate(row_vals):
            assert val is not None
            columns[pos].append(val)

    n_valid = len(valid_symbols)
    if n_valid == 0:
        return []

    scores = [0.0] * n_valid
    for pos, (_, norm_w, higher_is_better) in enumerate(specs):
        rank_pct = (
            pd.Series(columns[pos], dtype=float).rank(
                ascending=higher_is_better, method="average"
            )
            / n_valid
        )
        for idx, rp in enumerate(rank_pct.to_numpy(dtype=float)):
            scores[idx] += norm_w * float(rp)

    score_by_symbol = dict(zip(valid_symbols, scores, strict=True))
    scored = [
        (sym, float(score_by_symbol[sym]))
        for sym in set(candidate_symbols)
        if sym in score_by_symbol
    ]
    scored.sort(key=lambda item: (-item[1], item[0]))
    if max_candidates is not None:
        return scored[:max_candidates]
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
