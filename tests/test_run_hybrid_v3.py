"""Hybrid Strategy v3 CLI — IS 차단·엔드투엔드 3-way 비교·미검증 모달리티 분리 테스트."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts import run_hybrid_v3 as cli_mod
from scripts.run_hybrid_v3 import OOS_CUTOFF, main
from src.portfolio.hybrid_core import CORE_RISK_ETFS, SAFE_HAVEN_ETFS

_WARMUP_BARS = 220
_BT_BARS = 300
_TOTAL_BARS = _WARMUP_BARS + _BT_BARS
_WINDOW_START = "2022-01-03"
_CAPITAL_50M = 50_000_000
_CAPITAL_10M = 10_000_000
_EXPECTED_LEDGER_LINES = 3
_FINGERPRINT_LEN = 64


def _make_ohlcv_frame(closes: np.ndarray, idx: pd.DatetimeIndex, volume: float) -> pd.DataFrame:
    """영업일 인덱스 기반 합성 OHLCV DataFrame을 생성한다."""
    return pd.DataFrame(
        {
            "open": closes,
            "high": closes * 1.005,
            "low": closes * 0.995,
            "close": closes,
            "volume": np.full(len(closes), volume),
        },
        index=idx,
    )


def _build_synthetic_caches(root: Path) -> tuple[Path, Path, Path, str, str, list[str]]:
    """워밍업과 평가 구간을 포함한 합성 ETF·주식·시장 캐시를 생성한다."""
    bt_idx = pd.bdate_range(_WINDOW_START, periods=_BT_BARS)
    warmup_idx = pd.bdate_range(end=bt_idx[0] - pd.Timedelta(days=1), periods=_WARMUP_BARS)
    idx = warmup_idx.append(bt_idx)
    t = np.arange(_TOTAL_BARS, dtype=float)
    rng = np.random.default_rng(101)

    etf_dir = root / "etf_cache"
    etf_dir.mkdir(parents=True, exist_ok=True)
    for offset, code in enumerate((*CORE_RISK_ETFS, *SAFE_HAVEN_ETFS)):
        drift = 0.0007 if code in CORE_RISK_ETFS else 0.0002
        noise = rng.normal(0.0, 0.002, _TOTAL_BARS)
        closes = np.round(10_000.0 * np.exp(drift * t + 0.001 * offset + np.cumsum(noise)))
        _make_ohlcv_frame(np.maximum(closes, 100.0), idx, 2_000_000.0).to_pickle(
            etf_dir / f"{code}.pkl"
        )

    stock_dir = root / "stock_cache"
    stock_dir.mkdir(parents=True, exist_ok=True)
    stock_specs = [
        ("STK001", 15_000.0, 1_500_000.0, 0.0010),
        ("STK002", 18_000.0, 1_500_000.0, 0.0009),
        ("STK003", 22_000.0, 1_500_000.0, 0.0008),
        ("STK004", 25_000.0, 1_500_000.0, 0.0007),
        ("STK005", 30_000.0, 1_500_000.0, 0.0006),
        ("STK006", 450_000.0, 100_000.0, 0.0005),
    ]
    stock_codes: list[str] = []
    for code, base_px, vol, drift in stock_specs:
        noise = rng.normal(0.0, 0.003, _TOTAL_BARS)
        closes = np.round(base_px * np.exp(drift * t + np.cumsum(noise)))
        _make_ohlcv_frame(np.maximum(closes, 100.0), idx, vol).to_pickle(stock_dir / f"{code}.pkl")
        stock_codes.append(code)

    mkt_noise = rng.normal(0.0, 0.004, _TOTAL_BARS)
    mkt_closes = np.round(30_000.0 * np.exp(0.0005 * t + np.cumsum(mkt_noise)))
    market_path = root / "102110.pkl"
    _make_ohlcv_frame(np.maximum(mkt_closes, 100.0), idx, 3_000_000.0).to_pickle(market_path)

    start_str = bt_idx[0].date().isoformat()
    end_str = bt_idx[-1].date().isoformat()
    return etf_dir, stock_dir, market_path, start_str, end_str, stock_codes


def _build_argv(
    inputs: tuple[Path, Path, Path],
    outputs: tuple[Path, Path, Path],
    *,
    start: str,
    end: str,
    extra: list[str] | None = None,
) -> list[str]:
    """CLI 테스트용 sys.argv 목록을 조립한다."""
    etf_dir, stock_dir, market_path = inputs
    out_md, out_json, ledger = outputs
    argv = [
        "run_hybrid_v3.py",
        "--etf-data",
        str(etf_dir),
        "--stock-data",
        str(stock_dir),
        "--market-file",
        str(market_path),
        "--start",
        start,
        "--end",
        end,
        "--out",
        str(out_md),
        "--json-out",
        str(out_json),
        "--ledger",
        str(ledger),
    ]
    if extra:
        argv.extend(extra)
    return argv


def test_hybrid_v3_blocks_oos_range_by_default(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`--allow-oos` 없이 `OOS_CUTOFF(2024-01-01)` 이상 종료일을 주면 SystemExit으로 차단한다."""
    assert OOS_CUTOFF.isoformat() == "2024-01-01"
    argv = _build_argv(
        (tmp_path / "etf", tmp_path / "stock", tmp_path / "market.pkl"),
        (tmp_path / "report.md", tmp_path / "report.json", tmp_path / "ledger.jsonl"),
        start="2022-01-01",
        end="2024-06-30",
    )
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit):
        main()


def test_hybrid_v3_rejects_etf_tickers_in_stock_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """주식 캐시에 코어/안전자산 ETF 티커가 섞여 있으면 ValueError로 즉시 차단한다."""
    etf_dir, stock_dir, market_path, start_str, end_str, _ = _build_synthetic_caches(tmp_path)
    contaminated_df = pd.read_pickle(etf_dir / f"{CORE_RISK_ETFS[0]}.pkl")
    contaminated_df.to_pickle(stock_dir / f"{CORE_RISK_ETFS[0]}.pkl")

    argv = _build_argv(
        (etf_dir, stock_dir, market_path),
        (tmp_path / "report.md", tmp_path / "report.json", tmp_path / "ledger.jsonl"),
        start=start_str,
        end=end_str,
    )
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(ValueError, match="ETF"):
        main()


def test_hybrid_v3_runs_end_to_end_and_records_missing_modalities(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """PIT·수급 미지정 실행 시 3-way 비교·not_tested 분리·3행 원장 기록·시크릿 비노출을 검증한다."""
    etf_dir, stock_dir, market_path, start_str, end_str, _ = _build_synthetic_caches(tmp_path)
    secrets = {
        "DART_API_KEY": "SENTINEL_DART_SECRET_999",
        "KIS_APP_KEY": "SENTINEL_KIS_KEY_999",
        "KIS_APP_SECRET": "SENTINEL_KIS_SECRET_999",
    }
    for env_key, env_val in secrets.items():
        monkeypatch.setenv(env_key, env_val)

    for capital in (_CAPITAL_50M, _CAPITAL_10M):
        run_dir = tmp_path / f"cap_{capital}"
        run_dir.mkdir(parents=True, exist_ok=True)
        out_md = run_dir / "hybrid_v3.md"
        out_json = run_dir / "hybrid_v3.json"
        ledger = run_dir / "ledger.jsonl"

        argv = _build_argv(
            (etf_dir, stock_dir, market_path),
            (out_md, out_json, ledger),
            start=start_str,
            end=end_str,
            extra=["--capital", str(capital)],
        )
        monkeypatch.setattr(sys, "argv", argv)
        main()

        captured = capsys.readouterr()
        assert out_md.exists() and out_md.stat().st_size > 0
        assert out_json.exists() and out_json.stat().st_size > 0
        assert ledger.exists()

        md_text = out_md.read_text(encoding="utf-8")
        json_text = out_json.read_text(encoding="utf-8")
        ledger_text = ledger.read_text(encoding="utf-8")

        for secret_val in secrets.values():
            assert secret_val not in captured.out
            assert secret_val not in captured.err
            assert secret_val not in md_text
            assert secret_val not in json_text
            assert secret_val not in ledger_text

        payload = json.loads(json_text)
        assert payload["config"]["capital"] == capital
        assert payload["executor_mode"] == "paper_only"

        for arm_key in ("static_core", "defended_core", "hybrid_unified"):
            assert arm_key in payload
            assert payload[arm_key]["executor_mode"] == "paper_only"

        deltas = payload["deltas"]
        assert "defense_sharpe_delta" in deltas
        assert "defense_mdd_delta" in deltas
        assert "satellite_sharpe_delta" in deltas
        assert "satellite_mdd_delta" in deltas

        not_tested = payload["not_tested"]
        assert "pit_quality:skipped_no_data" in not_tested
        assert "flow_persistence_20:skipped_no_data" in not_tested
        assert "fresh_holdout_missing" in not_tested

        ledger_lines = [line for line in ledger_text.splitlines() if line.strip()]
        assert len(ledger_lines) == _EXPECTED_LEDGER_LINES
        records = [json.loads(line) for line in ledger_lines]
        assert [rec["arm"] for rec in records] == [
            "static_core",
            "defended_core",
            "hybrid_unified",
        ]
        for rec in records:
            assert rec["executor_mode"] == "paper_only"
            assert isinstance(rec["config_fingerprint"], str)
            assert len(rec["config_fingerprint"]) == _FINGERPRINT_LEN
            assert rec["config"]["capital"] == capital


def test_hybrid_v3_composite_clears_missing_modalities_when_pit_and_flow_provided(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PIT 파일과 수급 캐시를 제공하면 composite 패널을 조립하고 skipped_no_data를 제거한다."""
    etf_dir, stock_dir, market_path, start_str, end_str, stock_codes = _build_synthetic_caches(
        tmp_path
    )
    pit_path = tmp_path / "pit.json"
    pit_records = [
        {
            "code": code,
            "available_date": "2021-11-15",
            "operating_income": 100_000_000_000.0,
            "debt_ratio": 80.0 + idx * 10.0,
        }
        for idx, code in enumerate(stock_codes)
    ]
    pit_path.write_text(json.dumps(pit_records), encoding="utf-8")

    flow_dir = tmp_path / "flow_cache"
    flow_dir.mkdir(parents=True, exist_ok=True)
    start_tag = start_str.replace("-", "")
    end_tag = end_str.replace("-", "")
    sample_idx = pd.read_pickle(stock_dir / f"{stock_codes[0]}.pkl").index
    for idx, code in enumerate(stock_codes):
        net = np.full(len(sample_idx), float((idx + 1) * 50_000_000.0))
        pd.DataFrame(
            {
                "foreign_net": net * 0.6,
                "inst_net": net * 0.4,
                "net_sum": net,
            },
            index=sample_idx,
        ).to_pickle(flow_dir / f"{code}_{start_tag}_{end_tag}.pkl")

    out_md = tmp_path / "comp.md"
    out_json = tmp_path / "comp.json"
    ledger = tmp_path / "comp_ledger.jsonl"
    argv = _build_argv(
        (etf_dir, stock_dir, market_path),
        (out_md, out_json, ledger),
        start=start_str,
        end=end_str,
        extra=[
            "--satellite-factor",
            "composite",
            "--pit-file",
            str(pit_path),
            "--flow-cache",
            str(flow_dir),
        ],
    )
    monkeypatch.setattr(sys, "argv", argv)
    main()

    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["config"]["satellite_factor"] == "composite"
    assert payload["config"]["pit_records"] == len(stock_codes)
    assert payload["config"]["flow_tickers"] == len(stock_codes)
    assert "pit_quality:skipped_no_data" not in payload["not_tested"]
    assert "flow_persistence_20:skipped_no_data" not in payload["not_tested"]
    assert "fresh_holdout_missing" in payload["not_tested"]


def _build_halted_stock_cache_fixture(
    root: Path,
) -> tuple[Path, Path, Path, pd.DatetimeIndex, pd.Timestamp]:
    """최근 20봉 내 거래정지(open=0) 봉이 포함된 합성 캐시를 생성한다."""
    bt_bars = 15
    total_bars = _WARMUP_BARS + bt_bars
    bt_idx = pd.bdate_range(_WINDOW_START, periods=bt_bars)
    warmup_idx = pd.bdate_range(end=bt_idx[0] - pd.Timedelta(days=1), periods=_WARMUP_BARS)
    idx = warmup_idx.append(bt_idx)
    t = np.arange(total_bars, dtype=float)
    rng = np.random.default_rng(202)

    etf_dir = root / "etf_cache"
    etf_dir.mkdir(parents=True, exist_ok=True)
    for offset, code in enumerate((*CORE_RISK_ETFS, *SAFE_HAVEN_ETFS)):
        drift = 0.0007 if code in CORE_RISK_ETFS else 0.0002
        noise = rng.normal(0.0, 0.002, total_bars)
        closes = np.round(10_000.0 * np.exp(drift * t + 0.001 * offset + np.cumsum(noise)))
        _make_ohlcv_frame(np.maximum(closes, 100.0), idx, 2_000_000.0).to_pickle(
            etf_dir / f"{code}.pkl"
        )

    stock_dir = root / "stock_cache"
    stock_dir.mkdir(parents=True, exist_ok=True)
    for code, drift, noise_sd in (
        ("CLEAN01", 0.0008, 0.004),
        ("CLEAN02", 0.0006, 0.006),
    ):
        noise = rng.normal(0.0, noise_sd, total_bars)
        closes = np.round(20_000.0 * np.exp(drift * t + np.cumsum(noise)))
        _make_ohlcv_frame(np.maximum(closes, 100.0), idx, 1_000_000.0).to_pickle(
            stock_dir / f"{code}.pkl"
        )

    # HALT10D: 고유동성·저변동성이나 D(=bt_idx[0]) 기준 [D-19, D-1] 구간에 open=0 정지봉 존재
    halt_noise = rng.normal(0.0, 0.001, total_bars)
    halt_closes = np.round(20_000.0 * np.exp(0.0005 * t + np.cumsum(halt_noise)))
    halt_df = _make_ohlcv_frame(np.maximum(halt_closes, 100.0), idx, 5_000_000.0)
    halt_ts = warmup_idx[-5]
    halt_df.loc[halt_ts, ["open", "high", "low"]] = 0.0
    halt_df.to_pickle(stock_dir / "HALT10D.pkl")

    mkt_noise = rng.normal(0.0, 0.004, total_bars)
    mkt_closes = np.round(30_000.0 * np.exp(0.0005 * t + np.cumsum(mkt_noise)))
    market_path = root / "102110.pkl"
    _make_ohlcv_frame(np.maximum(mkt_closes, 100.0), idx, 3_000_000.0).to_pickle(market_path)
    return etf_dir, stock_dir, market_path, bt_idx, halt_ts


def test_hybrid_v3_excludes_stock_with_recent_suspension_bar_from_universe_and_entry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """최근 20봉 내 거래정지(open=0) 봉을 보존해 D일 유니버스·위성 진입에서 제외한다."""
    etf_dir, stock_dir, market_path, bt_idx, halt_ts = _build_halted_stock_cache_fixture(tmp_path)
    expected_total_bars = _WARMUP_BARS + len(bt_idx)

    captured: dict[str, object] = {}
    real_eval = cli_mod.evaluate_hybrid_suite

    def _spy_eval(
        etf_prices: dict[str, pd.DataFrame],
        stock_prices: dict[str, pd.DataFrame],
        stock_universe: dict[object, list[str]],
        satellite_panel: pd.DataFrame,
        *args: object,
        **kwargs: object,
    ) -> object:
        captured["stock_prices"] = stock_prices
        captured["stock_universe"] = stock_universe
        captured["satellite_panel"] = satellite_panel
        report = real_eval(
            etf_prices,
            stock_prices,
            stock_universe,
            satellite_panel,
            *args,
            **kwargs,
        )
        captured["report"] = report
        return report

    monkeypatch.setattr(cli_mod, "evaluate_hybrid_suite", _spy_eval)
    argv = _build_argv(
        (etf_dir, stock_dir, market_path),
        (tmp_path / "halt.md", tmp_path / "halt.json", tmp_path / "halt.jsonl"),
        start=bt_idx[0].date().isoformat(),
        end=bt_idx[-1].date().isoformat(),
    )
    monkeypatch.setattr(sys, "argv", argv)
    main()

    loaded_stocks = captured["stock_prices"]
    assert isinstance(loaded_stocks, dict)
    assert len(loaded_stocks["HALT10D"]) == expected_total_bars
    assert float(loaded_stocks["HALT10D"].loc[halt_ts, "open"]) == 0.0

    d_day = bt_idx[0].date()
    stock_universe = captured["stock_universe"]
    assert isinstance(stock_universe, dict)
    assert "HALT10D" not in stock_universe[d_day]
    assert "CLEAN01" in stock_universe[d_day]
    assert "CLEAN02" in stock_universe[d_day]

    sat_panel = captured["satellite_panel"]
    assert isinstance(sat_panel, pd.DataFrame)
    assert pd.isna(sat_panel.loc[pd.Timestamp(d_day), "HALT10D"])

    hybrid_trades = captured["report"].hybrid_unified.output.trades  # type: ignore[attr-defined]
    assert all(trade.code != "HALT10D" for trade in hybrid_trades)
    assert {"CLEAN01", "CLEAN02"}.issubset({trade.code for trade in hybrid_trades})
