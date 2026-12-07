"""IS 가드 적용 H-002 CLI 실행기(`scripts/run_h002.py`) 단위·E2E 테스트."""

from __future__ import annotations

import json
from argparse import Namespace
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts.run_h002 import OOS_CUTOFF, _prepare_dataset, compute_flow_coverage, main
from src.research.h002_validation import H002Config

WARMUP_DAYS = 220
BT_DAYS = 280
STOCK_COUNT = 12
PARTIAL_FLOW_KEEP_COUNT = 8
SYNTHETIC_SEED = 77

ETF_PRICE_KRW = 10_000.0
MKT_PRICE_KRW = 30_000.0
STOCK_BASE_PRICE_KRW = 25_000.0
ETF_HIGH_KRW = 10_050.0
ETF_LOW_KRW = 9_950.0
MKT_HIGH_KRW = 30_100.0
MKT_LOW_KRW = 29_900.0
ETF_DRIFT = 0.0001
MKT_DRIFT = 0.00015
STOCK_TOP_DRIFT = 0.0018
STOCK_RANK_DECAY = 0.00025
STOCK_NOISE_SCALE = 0.0015
MKT_NOISE_SCALE = 0.0010
HIGH_BAND = 1.005
LOW_BAND = 0.995
ETF_VOLUME = 2_000_000.0
MKT_VOLUME = 2_000_000.0
STOCK_VOLUME = 1_200_000.0
PIT_OPERATING_INCOME = 1_000_000_000.0
PIT_DEBT_RATIO = 50.0
FLOW_BASE_LEVEL = 400.0
FLOW_RANK_STEP = 25.0
HALF_RATIO = 0.5
MIN_FLOW_COVERAGE_THRESHOLD = 0.98
EXPECTED_ONE_ROW = 1


def _write_synthetic_h002_env(
    root: Path, *, with_flow_for_all: bool = True
) -> dict[str, Path | str]:
    """PIT top-100(ADTV20 >= 100억), DART PIT, 수급 캐시, ETF·시장 합성 환경을 만든다."""
    total = WARMUP_DAYS + BT_DAYS
    idx = pd.bdate_range("2016-01-04", periods=total)
    t_arr = np.arange(total, dtype=float)
    rng = np.random.default_rng(SYNTHETIC_SEED)

    etf_dir = root / "etf"
    etf_dir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        {
            "open": ETF_PRICE_KRW,
            "high": ETF_HIGH_KRW,
            "low": ETF_LOW_KRW,
            "close": np.round(ETF_PRICE_KRW * np.exp(ETF_DRIFT * t_arr)),
            "volume": ETF_VOLUME,
        },
        index=idx,
    ).to_pickle(etf_dir / "130730.pkl")

    mkt = root / "102110.pkl"
    mkt_close = MKT_PRICE_KRW * np.exp(
        MKT_DRIFT * t_arr + np.cumsum(rng.normal(0.0, MKT_NOISE_SCALE, total))
    )
    pd.DataFrame(
        {
            "open": mkt_close,
            "high": mkt_close * HIGH_BAND,
            "low": mkt_close * LOW_BAND,
            "close": mkt_close,
            "volume": MKT_VOLUME,
        },
        index=idx,
    ).to_pickle(mkt)

    stock_dir = root / "stocks"
    flow_dir = root / "flows"
    stock_dir.mkdir(parents=True, exist_ok=True)
    flow_dir.mkdir(parents=True, exist_ok=True)
    pit_rows: list[dict[str, object]] = []
    codes = [f"000{idx_code:02d}0" for idx_code in range(1, STOCK_COUNT + 1)]
    span_start = idx[0].strftime("%Y%m%d")
    span_end = idx[-1].strftime("%Y%m%d")

    for rank, code in enumerate(codes):
        drift = STOCK_TOP_DRIFT - STOCK_RANK_DECAY * rank
        closes = np.round(
            STOCK_BASE_PRICE_KRW
            * np.exp(drift * t_arr + np.cumsum(rng.normal(0.0, STOCK_NOISE_SCALE, total)))
        )
        pd.DataFrame(
            {
                "open": closes,
                "high": closes * HIGH_BAND,
                "low": closes * LOW_BAND,
                "close": closes,
                "volume": STOCK_VOLUME,
            },
            index=idx,
        ).to_pickle(stock_dir / f"{code}.pkl")
        pit_rows.append(
            {
                "code": code,
                "available_date": "2016-03-30",
                "operating_income": PIT_OPERATING_INCOME,
                "debt_ratio": PIT_DEBT_RATIO,
            }
        )
        if with_flow_for_all or rank < PARTIAL_FLOW_KEEP_COUNT:
            base_flow = max(10.0, FLOW_BASE_LEVEL - FLOW_RANK_STEP * rank)
            net = base_flow * (closes / STOCK_BASE_PRICE_KRW)
            pd.DataFrame(
                {
                    "foreign_net": net * HALF_RATIO,
                    "inst_net": net * HALF_RATIO,
                    "net_sum": net,
                },
                index=idx,
            ).to_pickle(flow_dir / f"{code}_{span_start}_{span_end}.pkl")

    pit_path = root / "pit.json"
    pit_path.write_text(json.dumps(pit_rows), encoding="utf-8")
    return {
        "etf": etf_dir,
        "stocks": stock_dir,
        "market": mkt,
        "pit": pit_path,
        "flow": flow_dir,
        "out": root / "report.md",
        "json": root / "report.json",
        "ledger": root / "ledger.jsonl",
        "start": idx[WARMUP_DAYS].date().isoformat(),
        "end": idx[-1].date().isoformat(),
    }


def _cli_args(
    paths: dict[str, Path | str], *, end_override: str | None = None
) -> list[str]:
    """테스트용 `scripts.run_h002.main` 인자 리스트를 구성한다."""
    start_val = str(paths["start"]) if end_override is None else "2020-01-02"
    end_val = end_override if end_override is not None else str(paths["end"])
    return [
        "--etf-data",
        str(paths["etf"]),
        "--stock-data",
        str(paths["stocks"]),
        "--market-file",
        str(paths["market"]),
        "--pit-file",
        str(paths["pit"]),
        "--flow-cache",
        str(paths["flow"]),
        "--start",
        start_val,
        "--end",
        end_val,
        "--out",
        str(paths["out"]),
        "--json-out",
        str(paths["json"]),
        "--ledger",
        str(paths["ledger"]),
    ]


def test_run_h002_blocks_oos_range_without_allow_oos(tmp_path: Path) -> None:
    """`--allow-oos` 없이 2024-01-01 이후 기간 실행 시 원장 기록 전에 SystemExit로 차단해야 한다."""
    paths = _write_synthetic_h002_env(tmp_path)
    ledger_path = Path(paths["ledger"])
    with pytest.raises(SystemExit, match="OOS"):
        main(_cli_args(paths, end_override=OOS_CUTOFF.isoformat()))
    assert not ledger_path.exists()


def test_run_h002_aborts_before_ledger_when_flow_coverage_below_threshold(
    tmp_path: Path,
) -> None:
    """수급 커버리지가 98% 미만이면 백테스트·원장 기록 전에 SystemExit로 중단해야 한다."""
    paths = _write_synthetic_h002_env(tmp_path, with_flow_for_all=False)
    ledger_path = Path(paths["ledger"])
    with pytest.raises(SystemExit, match="coverage"):
        main(_cli_args(paths))
    assert not ledger_path.exists()


def test_run_h002_end_to_end_is_writes_markdown_json_and_single_ledger_row(
    tmp_path: Path,
) -> None:
    """정상 IS 환경에서 E2E 실행 시 Markdown·JSON·단일 원장 행이 생성되어야 한다."""
    paths = _write_synthetic_h002_env(tmp_path, with_flow_for_all=True)
    main(_cli_args(paths))

    json_path = Path(paths["json"])
    md_path = Path(paths["out"])
    ledger_path = Path(paths["ledger"])

    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["hypothesis_id"] == "H-002"
    assert payload["executor_mode"] == "paper_only"
    assert isinstance(payload["stage1_passed"], bool)
    assert payload["flow_coverage"] >= MIN_FLOW_COVERAGE_THRESHOLD
    assert len(ledger_path.read_text(encoding="utf-8").splitlines()) == EXPECTED_ONE_ROW
    assert md_path.exists()


def test_run_h002_masks_dart_rejected_from_ic_and_enforces_20bar_flow_horizon(
    tmp_path: Path,
) -> None:
    """DART 배제 종목은 Rank IC 패널에서 NaN 마스킹되고 20일 수급 결측 시 커버리지가 하락한다."""
    paths = _write_synthetic_h002_env(tmp_path, with_flow_for_all=True)
    idx = pd.bdate_range("2016-01-04", periods=WARMUP_DAYS + BT_DAYS)
    span_start = idx[0].strftime("%Y%m%d")
    span_end = idx[-1].strftime("%Y%m%d")

    # 유동성 상위권(ADTV20 >= 100억)이지만 DART 영업적자인 000990 종목을 추가한다.
    rejected_code = "000990"
    stock_dir = Path(paths["stocks"])
    flow_dir = Path(paths["flow"])
    pd.DataFrame(
        {
            "open": STOCK_BASE_PRICE_KRW,
            "high": STOCK_BASE_PRICE_KRW * HIGH_BAND,
            "low": STOCK_BASE_PRICE_KRW * LOW_BAND,
            "close": STOCK_BASE_PRICE_KRW,
            "volume": STOCK_VOLUME,
        },
        index=idx,
    ).to_pickle(stock_dir / f"{rejected_code}.pkl")
    pd.DataFrame(
        {
            "foreign_net": np.full(len(idx), FLOW_BASE_LEVEL),
            "inst_net": np.full(len(idx), FLOW_BASE_LEVEL),
            "net_sum": np.full(len(idx), FLOW_BASE_LEVEL * 2.0),
        },
        index=idx,
    ).to_pickle(flow_dir / f"{rejected_code}_{span_start}_{span_end}.pkl")

    pit_path = Path(paths["pit"])
    pit_rows = json.loads(pit_path.read_text(encoding="utf-8"))
    pit_rows.append(
        {
            "code": rejected_code,
            "available_date": "2016-03-30",
            "operating_income": -100.0,
            "debt_ratio": 50.0,
        }
    )
    pit_path.write_text(json.dumps(pit_rows), encoding="utf-8")

    # 급락장(BEARISH) 레짐을 구성해 주식 목표 노출이 0.0으로 전환되는지도 함께 검증한다.
    bear_mkt_path = Path(paths["market"])
    bear_mkt = pd.read_pickle(bear_mkt_path)
    bear_mkt.iloc[WARMUP_DAYS:, :] = bear_mkt.iloc[WARMUP_DAYS:, :] * 0.5
    bear_mkt.to_pickle(bear_mkt_path)

    start_d = date.fromisoformat(str(paths["start"]))
    end_d = date.fromisoformat(str(paths["end"]))
    ns = Namespace(
        etf_data=Path(paths["etf"]),
        stock_data=stock_dir,
        market_file=bear_mkt_path,
        pit_file=pit_path,
        flow_cache=flow_dir,
    )
    prepared = _prepare_dataset(ns, start=start_d, end=end_d, cfg=H002Config())
    assert (
        rejected_code not in prepared.dataset.factor_panel.columns
        or bool(prepared.dataset.factor_panel[rejected_code].isna().all())
    )
    assert prepared.dataset.regime_exposure is not None
    assert any(exp == 0.0 for exp in prepared.dataset.regime_exposure.values())

    # 20일 수급 윈도 중간에 1거래일 결측이 생기면 커버리지 1.0 미만이 되어야 한다.
    test_days = [ts.date() for ts in idx[-25:]]
    prices_map = {
        "000010": pd.read_pickle(stock_dir / "000010.pkl"),
    }
    full_flow = pd.read_pickle(flow_dir / f"000010_{span_start}_{span_end}.pkl")
    drop_day = idx[-5]
    broken_flow = full_flow.drop(index=[drop_day])
    cov = compute_flow_coverage(
        {day_key: ["000010"] for day_key in test_days},
        {"000010": broken_flow},
        prices=prices_map,
    )
    assert cov < MIN_FLOW_COVERAGE_THRESHOLD
