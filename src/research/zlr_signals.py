"""H-015 ZLR(Zero Line Reject) 진입 판정 순수 함수.

CCI 기반 ZLR 규칙을 부작용 없이 계산한다. 모든 계산은 현재 봉까지의
과거 봉만 참조하므로 인과적이며, 동일 입력에는 항상 동일 출력을 돌려준다.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

# 클래식 CCI 스케일 상수(0.015).
CCI_SCALE = 0.015
# T1 추세 기준선: 20봉 탐색창 안에서 CCI가 한 번이라도 이 값 이상이어야 한다.
TREND_LEVEL = 100.0
# T4 후크 상한: 후크 봉 CCI는 이 값 미만이어야 한다.
HOOK_MAX = 150.0
# T1 탐색창 길이(현재 봉 포함 20봉).
TREND_WINDOW = 20
# T2 유지창 길이(현재 봉 포함 6봉).
SUSTAIN_WINDOW = 6
# 최소 봉 위치: D-5 구간과 20봉 탐색창이 모두 존재해야 한다.
MIN_POSITION = 25


def classic_cci(tp: pd.Series, period: int) -> pd.Series:
    """클래식 SMA 기반 CCI를 계산한다.

    수식::

        CCI_t = (TP_t - SMA_t) / (0.015 * MD_t)
        MD_t  = (1 / period) * sum_{j in window_t} |TP_j - SMA_t|

    ``MD_t``는 **현재 창의 SMA 하나**를 기준으로 창 안 모든 봉의 절대편차를
    평균한 클래식 평균편차(mean deviation)다. 봉마다 자기 SMA 기준 편차를
    따로 구해 다시 이동평균하는 변형이 아니다.

    Args:
        tp: 전형가격(typical price) Series.
        period: CCI 기간.

    Returns:
        CCI Series. 워밍업 ``period - 1``봉은 NaN이고, 창이 상수라
        ``MD == 0``인 봉은 0.0으로 채운다.
    """
    values = tp.astype(float)
    sma = values.rolling(period, min_periods=period).mean()
    mean_deviation = values.rolling(period, min_periods=period).apply(
        lambda window: float(np.mean(np.abs(window - window.mean()))), raw=True
    )
    denominator = CCI_SCALE * mean_deviation
    raw = (values - sma) / denominator
    return raw.mask(denominator == 0.0, 0.0)


def _finite_window_all(finite: pd.Series, window: int) -> pd.Series:
    """창 안의 모든 봉이 유한값인지 여부를 돌려준다(창 미충족 시 False)."""
    flags = finite.astype(float)
    return flags.rolling(window, min_periods=window).min() >= 1.0


def zlr_entry_bars(cci: pd.Series) -> pd.Series:
    """ZLR 진입 신호가 성립하는 봉을 bool Series로 표시한다.

    인덱스 위치 ``i``마다 아래 조건을 모두 만족해야 True이다.

    * ``i >= 25`` (D-5 구간과 20봉 탐색창이 모두 존재)
    * ``cci[i]``, ``cci[i-1]``이 유한값
    * T1 추세: ``j in [i-19, i]`` 중 ``cci[j] >= 100.0``인 봉이 1개 이상
    * T2 유지: ``j in [i-5, i]`` 6봉 모두 ``cci[j] > 0.0``이고 유한
    * T3 눌림: ``0.0 < cci[i-1] < 100.0``
    * T4 후크: ``cci[i] > cci[i-1]`` 이고 ``cci[i] < 150.0``

    Args:
        cci: CCI Series(보통 :func:`classic_cci` 결과).

    Returns:
        입력과 같은 인덱스를 갖는 bool Series. 조건 미충족 또는 NaN 입력
        봉은 False이다.
    """
    values = cci.astype(float)
    raw = values.to_numpy(dtype=float)
    finite = pd.Series(np.isfinite(raw), index=values.index)

    # 위치 기반 워밍업 조건(라벨이 아닌 봉 순서 기준).
    warmup = pd.Series(np.arange(len(values)) >= MIN_POSITION, index=values.index)

    # T1: 현재 봉 포함 과거 20봉 최대값이 +100 이상(터치 이력).
    trend_touch = values.rolling(TREND_WINDOW, min_periods=1).max() >= TREND_LEVEL

    # T2: 현재 봉 포함 최근 6봉 모두 양수이고 유한.
    sustain_positive = values.rolling(SUSTAIN_WINDOW, min_periods=SUSTAIN_WINDOW).min() > 0.0
    sustain_finite = _finite_window_all(finite, SUSTAIN_WINDOW)

    # 직전 봉만 참조한다(미래 봉 참조 금지).
    prev = values.shift(1)
    prev_finite = pd.Series(np.isfinite(prev.to_numpy(dtype=float)), index=values.index)

    # T3: 눌림 구간.
    pullback = (prev > 0.0) & (prev < TREND_LEVEL)
    # T4: 후크 상승.
    hook = (values > prev) & (values < HOOK_MAX)

    signal = (
        warmup
        & finite
        & prev_finite
        & trend_touch
        & sustain_positive
        & sustain_finite
        & pullback
        & hook
    )
    return signal.astype(bool)
