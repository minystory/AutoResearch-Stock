"""
Tests for src.backtest.report — Markdown report generation.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from src.backtest.engine import BacktestOutput, BacktestSummary, CostModel, TradeRecord
from src.backtest.report import generate_report, save_report
from src.rule_engine.exit import ExitReason


@pytest.fixture
def sample_trades() -> list[TradeRecord]:
    return [
        TradeRecord(
            code="005930",
            entry_date=date(2024, 1, 5),
            exit_date=date(2024, 1, 20),
            entry_price=50000,
            exit_price=55000,
            exit_reason=ExitReason.TAKE_PROFIT,
            return_pct=10.0,
            profit_krw=500000,
        ),
        TradeRecord(
            code="000660",
            entry_date=date(2024, 2, 10),
            exit_date=date(2024, 2, 25),
            entry_price=100000,
            exit_price=95000,
            exit_reason=ExitReason.STOP_LOSS,
            return_pct=-5.0,
            profit_krw=-500000,
        ),
        TradeRecord(
            code="005930",
            entry_date=date(2024, 3, 5),
            exit_date=date(2024, 3, 15),
            entry_price=52000,
            exit_price=54000,
            exit_reason=ExitReason.TREND_EXHAUST,
            return_pct=3.85,
            profit_krw=200000,
        ),
    ]


@pytest.fixture
def sample_output(sample_trades: list[TradeRecord]) -> BacktestOutput:
    summary = BacktestSummary(
        net_return_pct=10.5,
        cagr_pct=15.2,
        max_drawdown_pct=-8.3,
        sharpe_ratio=1.4,
        hit_ratio_pct=66.7,
        total_trades=3,
        total_profit_krw=200000,
        total_fees_krw=15000,
        avg_hold_days=12.5,
    )
    dates = pd.date_range(start="2024-01-01", periods=100, freq="D")
    equity = pd.DataFrame({"date": dates, "equity": range(100)}).set_index("date")
    return BacktestOutput(summary=summary, equity_curve=equity, trades=sample_trades)


@pytest.fixture
def empty_output() -> BacktestOutput:
    summary = BacktestSummary(
        net_return_pct=0.0,
        cagr_pct=0.0,
        max_drawdown_pct=0.0,
        sharpe_ratio=0.0,
        hit_ratio_pct=0.0,
        total_trades=0,
        total_profit_krw=0,
        total_fees_krw=0,
        avg_hold_days=0.0,
    )
    return BacktestOutput(
        summary=summary,
        equity_curve=pd.DataFrame({"date": pd.Series(dtype="datetime64[ns]"), "equity": pd.Series(dtype="float64")}),
    )


# ── generate_report ───────────────────────────────────────────────────


class TestGenerateReport:
    """Tests for generate_report function."""

    def test_with_trades_contains_summary_table(self, sample_output: BacktestOutput) -> None:
        """Given output with trades, report contains performance summary table."""
        cost = CostModel()
        report = generate_report(sample_output, cost, date(2024, 1, 1), date(2024, 12, 31))
        assert "## 성능 요약" in report
        assert "+10.50%" in report
        assert "1.40" in report

    def test_with_trades_contains_exit_distribution(self, sample_output: BacktestOutput) -> None:
        """Given trades, report contains exit reason distribution."""
        cost = CostModel()
        report = generate_report(sample_output, cost, date(2024, 1, 1), date(2024, 12, 31))
        assert "## 청산 사유 분포" in report
        assert "take_profit" in report
        assert "stop_loss" in report

    def test_with_trades_contains_top_trades(self, sample_output: BacktestOutput) -> None:
        """Given trades, report contains top trades section."""
        cost = CostModel()
        report = generate_report(sample_output, cost, date(2024, 1, 1), date(2024, 12, 31))
        assert "## 상위 거래" in report
        assert "005930" in report

    def test_with_trades_contains_monthly_returns(self, sample_output: BacktestOutput) -> None:
        """Given trades spanning multiple months, report contains monthly returns."""
        cost = CostModel()
        report = generate_report(sample_output, cost, date(2024, 1, 1), date(2024, 12, 31))
        assert "## 월별 손익" in report
        assert "2024-01" in report
        assert "2024-02" in report

    def test_no_trades_shows_message(self, empty_output: BacktestOutput) -> None:
        """Given no trades, report shows appropriate message."""
        cost = CostModel()
        report = generate_report(empty_output, cost, date(2024, 1, 1), date(2024, 12, 31))
        assert "거래가 발생하지 않았습니다" in report

    def test_custom_strategy_name(self, sample_output: BacktestOutput) -> None:
        """Given a custom strategy name, it appears in the header."""
        cost = CostModel()
        report = generate_report(
            sample_output, cost, date(2024, 1, 1), date(2024, 12, 31), strategy_name="TestStrategy"
        )
        assert "TestStrategy" in report

    def test_cost_model_section(self, sample_output: BacktestOutput) -> None:
        """Given a cost model, report contains the cost parameters."""
        cost = CostModel()
        report = generate_report(sample_output, cost, date(2024, 1, 1), date(2024, 12, 31))
        assert "## 비용 모델" in report
        assert "0.015%" in report


# ── save_report ───────────────────────────────────────────────────────


class TestSaveReport:
    """Tests for save_report function."""

    def test_creates_file(self, sample_output: BacktestOutput, tmp_path: Path) -> None:
        """Given valid output, save_report creates a Markdown file."""
        cost = CostModel()
        filepath = save_report(
            sample_output,
            cost,
            date(2024, 1, 1),
            date(2024, 12, 31),
            output_dir=tmp_path,
        )
        assert filepath.exists()
        assert filepath.suffix == ".md"
        assert "backtest_v0.1_20240101_20241231" in filepath.name

    def test_file_contains_report(self, sample_output: BacktestOutput, tmp_path: Path) -> None:
        """Given valid output, saved file contains the report content."""
        cost = CostModel()
        filepath = save_report(
            sample_output,
            cost,
            date(2024, 1, 1),
            date(2024, 12, 31),
            output_dir=tmp_path,
        )
        content = filepath.read_text(encoding="utf-8")
        assert "백테스트 리포트" in content
        assert "## 성능 요약" in content
