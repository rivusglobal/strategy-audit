"""Persistent local audit ledger (.strategy-audit/ledger.md)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from strategy_audit import DISCLOSURE
from strategy_audit.engine import AuditResult, BenchmarkResult

DEFAULT_LEDGER_PATH = Path(".strategy-audit") / "ledger.md"

LEDGER_HEADER = f"""# Strategy Audit Research Ledger

> {DISCLOSURE}

Each entry below records a reproducible local `strategy-audit` run (spec, IS/OOS window, execution friction, metrics, and verdict).

| UTC Timestamp | Mode | Strategy | Symbol | Window | Gross Ret | Net Ret | Drag | Net Sharpe | Max DD | vs B&H | Verdict |
| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
"""


def _ensure_ledger(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.is_file() or path.stat().st_size == 0:
        path.write_text(LEDGER_HEADER, encoding="utf-8")


def append_run_to_ledger(
    result: AuditResult,
    ledger_path: str | Path = DEFAULT_LEDGER_PATH,
) -> Path:
    path = Path(ledger_path)
    _ensure_ledger(path)
    ts = dt.datetime.now(tz=dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    p = result.primary_metrics
    win = f"{p.label} {p.start_date}..{p.end_date}"
    line = (
        f"| {ts} | `run` | `{result.spec.slug}` | `{result.canonical_symbol}` | {win} | "
        f"{p.gross_return_pct:+.1f}% | {p.net_return_pct:+.1f}% | {p.fill_cost_drag_pp:+.1f} pp | "
        f"{p.net_sharpe:.2f} | {p.max_drawdown_pct:.1f}% | {p.vs_benchmark_pp:+.1f} pp | **{result.verdict}** |\n"
    )
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line)
    return path


def append_benchmark_to_ledger(
    result: BenchmarkResult,
    ledger_path: str | Path = DEFAULT_LEDGER_PATH,
) -> Path:
    path = Path(ledger_path)
    _ensure_ledger(path)
    ts = dt.datetime.now(tz=dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    lines: list[str] = []
    for row in list(result.rows) + [result.benchmark_row]:
        p = row.primary
        win = f"{p.label} {p.start_date}..{p.end_date}"
        drag = "—" if row.is_benchmark else f"{p.fill_cost_drag_pp:+.1f} pp"
        vs = "—" if row.is_benchmark else f"{p.vs_benchmark_pp:+.1f} pp"
        lines.append(
            f"| {ts} | `benchmark` | `{row.slug}` | `{result.canonical_symbol}` | {win} | "
            f"{p.gross_return_pct:+.1f}% | {p.net_return_pct:+.1f}% | {drag} | "
            f"{p.net_sharpe:.2f} | {p.max_drawdown_pct:.1f}% | {vs} | **{row.verdict}** |\n"
        )
    with path.open("a", encoding="utf-8") as fh:
        fh.writelines(lines)
    return path
