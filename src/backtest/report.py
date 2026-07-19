"""
AutoResearchStock — Backtest report generator.

Produces a Markdown report from BacktestOutput containing:
  1. Performance summary table
  2. Cost model parameters
  3. Exit reason distribution
  4. Top trades by profit
  5. Monthly return breakdown
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from pathlib import Path

from src.backtest.engine import CostModel
from src.backtest.summary import BacktestOutput, TradeRecord
from src.rule_engine.exit import ExitReason


def generate_report(
    output: BacktestOutput,
    cost: CostModel,
    start_date: date,
    end_date: date,
    strategy_name: str = "CCI(9) Swing",
) -> str:
    """Render a BacktestOutput as a Markdown string.

    Args:
        output: BacktestOutput from run_backtest.
        cost: The CostModel used during backtest.
        start_date: Backtest period start.
        end_date: Backtest period end.
        strategy_name: Human-readable strategy label.

    Returns:
        Complete Markdown document string.
    """
    s = output.summary
    lines = [
        f"# 백테스트 리포트 — {strategy_name}",
        "",
        f"- 기간: `{start_date.isoformat()}` ~ `{end_date.isoformat()}`",
        f"- 거래 횟수: {s.total_trades}",
        f"- 평균 보유일: {s.avg_hold_days:.1f}일",
        "",
        "---",
        "",
        "## 성능 요약",
        "",
        "| 지표 | 값 |",
        "|------|-----|",
        f"| 순수익률 (Net Return) | **{s.net_return_pct:+.2f}%** |",
        f"| 연환산수익률 (CAGR) | {s.cagr_pct:+.2f}% |",
        f"| 최대 낙폭 (MDD) | {s.max_drawdown_pct:.2f}% |",
        f"| 샤프 비율 (Sharpe) | {s.sharpe_ratio:.2f} |",
        f"| 승률 (Hit Ratio) | {s.hit_ratio_pct:.1f}% |",
        "",
        f"- 총 손익: {s.total_profit_krw:,}원",
        f"- 총 수수료: {s.total_fees_krw:,}원",
        "",
        "---",
        "",
        "## 비용 모델",
        "",
        "| 항목 | 비율 |",
        "|------|------|",
        f"| 매수 수수료 (Commission) | {cost.commission_rate * 100:.3f}% |",
        f"| 매도 세금 (Tax) | {cost.tax_rate_sell * 100:.3f}% |",
        f"| 슬리피지 (Slippage) | {cost.slippage_rate * 100:.3f}% |",
        "",
        "---",
        "",
    ]

    if output.trades:
        lines.extend(_exit_distribution_section(output.trades))
        lines.extend(_top_trades_section(output.trades))
        lines.extend(_monthly_returns_section(output.trades))
    else:
        lines.append("*거래가 발생하지 않았습니다.*")
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("*AutoResearchStock Backtest Engine v0.1*")
    lines.append("")
    return "\n".join(lines)


def save_report(  # noqa: PLR0913
    output: BacktestOutput,
    cost: CostModel,
    start_date: date,
    end_date: date,
    output_dir: str | Path = "output",
    strategy_name: str = "CCI(9) Swing",
) -> Path:
    """Generate and save the report to a Markdown file.

    Returns:
        Path to the saved file.
    """
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    filename = f"backtest_v0.1_{start_date.strftime('%Y%m%d')}_{end_date.strftime('%Y%m%d')}.md"
    filepath = output_path / filename

    content = generate_report(output, cost, start_date, end_date, strategy_name)
    filepath.write_text(content, encoding="utf-8")
    return filepath


# ── Section builders ─────────────────────────────────────────────────


def _exit_distribution_section(trades: list[TradeRecord]) -> list[str]:
    """Build the exit reason distribution table."""
    counts: dict[str, int] = defaultdict(int)
    profits: dict[str, int] = defaultdict(int)
    for t in trades:
        name = t.exit_reason.value
        counts[name] += 1
        profits[name] += t.profit_krw

    total = len(trades)
    lines = [
        "## 청산 사유 분포",
        "",
        "| 사유 | 횟수 | 비중 | 총 손익 |",
        "|------|------|------|---------|",
    ]
    for reason in ExitReason:
        name = reason.value
        c = counts.get(name, 0)
        pct = c / total * 100 if total else 0
        p = profits.get(name, 0)
        lines.append(f"| {name} | {c} | {pct:.1f}% | {p:+,}원 |")

    lines.append("")
    lines.append("---")
    lines.append("")
    return lines


def _top_trades_section(trades: list[TradeRecord], limit: int = 10) -> list[str]:
    """Build the top N best and worst trades table."""
    sorted_trades = sorted(trades, key=lambda t: t.profit_krw, reverse=True)
    top = sorted_trades[:limit]
    bottom = sorted_trades[-limit:] if len(sorted_trades) > limit else []

    lines = [
        "## 상위 거래 (Top 10)",
        "",
        "| 종목 | 진입일 | 청산일 | 수익률 | 손익 | 사유 |",
        "|------|--------|--------|--------|------|------|",
    ]
    for t in top:
        lines.append(
            f"| {t.code} | {t.entry_date} | {t.exit_date} "
            f"| {t.return_pct:+.2f}% | {t.profit_krw:+,}원 | {t.exit_reason.value} |"
        )

    if bottom:
        lines.append("")
        lines.append("## 하위 거래 (Bottom 10)")
        lines.append("")
        lines.append("| 종목 | 진입일 | 청산일 | 수익률 | 손익 | 사유 |")
        lines.append("|------|--------|--------|--------|------|------|")
        for t in bottom:
            lines.append(
                f"| {t.code} | {t.entry_date} | {t.exit_date} "
                f"| {t.return_pct:+.2f}% | {t.profit_krw:+,}원 | {t.exit_reason.value} |"
            )

    lines.append("")
    lines.append("---")
    lines.append("")
    return lines


def _monthly_returns_section(trades: list[TradeRecord]) -> list[str]:
    """Build a monthly return summary from closed trades."""
    monthly: dict[str, float] = defaultdict(float)
    for t in trades:
        key = t.exit_date.strftime("%Y-%m")
        monthly[key] += t.profit_krw

    if not monthly:
        return []

    lines = [
        "## 월별 손익",
        "",
        "| 월 | 손익 (원) |",
        "|----|-----------|",
    ]
    for month in sorted(monthly.keys()):
        pnl = monthly[month]
        lines.append(f"| {month} | {pnl:+,}원 |")

    lines.append("")
    lines.append("---")
    lines.append("")
    return lines
