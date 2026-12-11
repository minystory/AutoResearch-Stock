"""MTF 얼라이너: 완성된 주봉만 일봉에 매핑한다 (인과 보장)."""

from __future__ import annotations

import pandas as pd


def to_completed_weeks(daily: pd.DataFrame) -> pd.DataFrame:
    """일봉을 실제 마지막 거래일 기준 주봉으로 변환한다.

    `W-FRI` 같은 가짜 날짜를 쓰지 않고, 각 주에 실제 존재하는 마지막
    거래일을 인덱스로 사용한다. 주중 하루만 있어도 해당 주로 인정한다.
    """
    if daily.empty:
        return daily.iloc[0:0].copy()
    weeks: dict[tuple[int, int], pd.Timestamp] = {}
    for day in daily.index:
        key = (int(day.isocalendar().year), int(day.isocalendar().week))
        weeks[key] = day
    rows = []
    idx = []
    for _key in sorted(weeks):
        day = weeks[_key]
        week = daily.loc[:day].tail(5)
        idx.append(day)
        rows.append(
            {
                "open": float(week["open"].iloc[0]),
                "high": float(week["high"].max()),
                "low": float(week["low"].min()),
                "close": float(week["close"].iloc[-1]),
                "volume": float(week["volume"].sum()),
            }
        )
    return pd.DataFrame(rows, index=pd.DatetimeIndex(idx))


def map_prev_completed_week(
    daily_index: pd.DatetimeIndex, weekly: pd.DataFrame, column: str
) -> pd.Series:
    """각 일봉에 '해당 일이 속한 주 이전에 완료된 주'의 값을 매핑한다.

    월요일 장중에도 아직 끝나지 않은 이번 주 봉을 참조하지 않는다.
    주간 값이 존재하지 않는 초반 구간은 NaN이다.
    """
    week_ends = weekly.index.sort_values()
    mondays = daily_index - pd.to_timedelta(daily_index.day_of_week, unit="D")
    positions = week_ends.searchsorted(mondays.normalize(), side="left") - 1
    values = [
        float(weekly.loc[week_ends[pos], column]) if pos >= 0 else float("nan")
        for pos in positions
    ]
    return pd.Series(values, index=daily_index)
