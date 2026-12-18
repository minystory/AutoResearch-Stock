"""H-020 외인·기관 동반 양매수 + 저변동 압축 Don20 인과 신호 단위 테스트."""

from __future__ import annotations

import pandas as pd

from src.research.g0_checks import prefix_invariance_ok
from src.research.h020_signals import compute_h020_dual_flow_squeeze_stock


def _make_df(closes: list[float], start: str = "2020-01-01") -> pd.DataFrame:
    dates = pd.bdate_range(start=start, periods=len(closes))
    return pd.DataFrame(
        {
            "open": closes,
            "high": [c * 1.01 for c in closes],
            "low": [c * 0.99 for c in closes],
            "close": closes,
            "volume": [300_000.0] * len(closes),
        },
        index=dates,
    )


_SQUEEZE_START = 75
_HIVOL_START = 95


def test_h020_dual_flow_squeeze_gates_and_prefix() -> None:
    """일방 수급 차단, 고변동 차단, 동반+압축 돌파 통과 및 prefix 불변성을 검증한다."""
    n = 120
    # 0..74: 변동 +-2% 박스권 -> 75..118: 완만 (+0.05%/일, 저변동) -> 119일: +4% 돌파
    closes: list[float] = []
    px = 20_000.0
    for i in range(n):
        if i < _SQUEEZE_START:
            px = 20_000.0 * (1.02 if i % 2 == 0 else 0.98)
        elif i < n - 1:
            px = 20_000.0 + (i - _SQUEEZE_START) * 10.0
        else:
            px = 21_500.0
        closes.append(px)
    df = _make_df(closes)
    core_on = pd.Series(True, index=df.index, dtype=bool)

    flow_dual = pd.DataFrame(
        {
            "foreign_net": [5e8] * n,
            "inst_net": [5e8] * n,
            "net_sum": [1e9] * n,
        },
        index=df.index,
    )
    # 순매수 합계는 양수지만 기관은 매도(일방 수급)
    flow_single = pd.DataFrame(
        {
            "foreign_net": [2e9] * n,
            "inst_net": [-5e8] * n,
            "net_sum": [1.5e9] * n,
        },
        index=df.index,
    )

    _, sig_ok, fs_full = compute_h020_dual_flow_squeeze_stock(df, flow_dual, core_on)
    _, sig_single, _ = compute_h020_dual_flow_squeeze_stock(df, flow_single, core_on)
    _, sig_bear, _ = compute_h020_dual_flow_squeeze_stock(
        df, flow_dual, pd.Series(False, index=df.index, dtype=bool)
    )

    assert bool(sig_ok.iloc[-1]) is True
    assert bool(sig_single.iloc[-1]) is False
    assert bool(sig_bear.iloc[-1]) is False

    # 고변동 구간(마지막 25일 고진폭) -> HV20 >= HV60 -> 차단
    hi_vol_closes = [
        20_000.0 if i < _HIVOL_START else (23_000.0 if i % 2 == 0 else 18_000.0)
        for i in range(n)
    ]
    hi_vol_closes[-1] = 24_000.0
    df_hv = _make_df(hi_vol_closes)
    _, sig_hv, _ = compute_h020_dual_flow_squeeze_stock(df_hv, flow_dual, core_on)
    assert bool(sig_hv.iloc[-1]) is False

    # prefix 불변성 (신호 & FlowScore_5)
    def _sig_fn(sub: pd.DataFrame) -> pd.Series:
        _, s, _ = compute_h020_dual_flow_squeeze_stock(
            sub, flow_dual.reindex(sub.index), core_on.reindex(sub.index)
        )
        return s

    cuts = (70, 90, 110)
    ok_sig, reason = prefix_invariance_ok(_sig_fn, df, cuts)
    assert ok_sig, reason

    for cut in cuts:
        mut = df.copy()
        mut.iloc[cut:] = mut.iloc[cut:] * 10.0
        _, _, fs_mut = compute_h020_dual_flow_squeeze_stock(
            mut, flow_dual.iloc[:cut], core_on.iloc[:cut]
        )
        pd.testing.assert_series_equal(fs_full.iloc[:cut], fs_mut.iloc[:cut])
