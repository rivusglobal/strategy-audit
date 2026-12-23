"""Command-line interface for strategy-audit."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from rich import box
from rich.console import Console
from rich.table import Table

from strategy_audit import RIVUS_LINKS, __version__
from strategy_audit.data import DataFetchError, MarketData, fetch_market_data, load_csv_market_data
from strategy_audit.engine import BacktestError, ExecutionConfig, run_backtest, run_benchmark
from strategy_audit.ledger import append_benchmark_to_ledger, append_run_to_ledger
from strategy_audit.presets import STARTER_SPEC_YAML, get_preset, is_preset, list_presets
from strategy_audit.render import (
    render_benchmark_card,
    render_benchmark_json,
    render_benchmark_markdown,
    render_benchmark_terminal,
    render_run_card,
    render_run_json,
    render_run_markdown,
    render_run_terminal,
)
from strategy_audit.specs import LookaheadError, SpecError, load_strategy_file, required_warmup_bars


def _add_common_backtest_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--symbol",
        default=None,
        help="Ticker symbol (e.g., SPY, QQQ, BTC-USD, ETH-USD). Default: SPY (or CSV filename stem with --data)",
    )
    parser.add_argument(
        "--data",
        default=None,
        help="Path to a local daily OHLCV CSV file (runs offline without Yahoo/Binance)",
    )
    parser.add_argument(
        "--start",
        default=None,
        help="Start date YYYY-MM-DD. Default: 2019-01-01 (or first CSV date with --data)",
    )
    parser.add_argument("--end", default=None, help="Optional end date YYYY-MM-DD (default: latest available)")
    parser.add_argument("--oos-start", default=None, help="Explicit out-of-sample start date YYYY-MM-DD (default: 70/30 split)")
    parser.add_argument(
        "--full-sample",
        action="store_true",
        help="Run full sample without IS/OOS split (explicitly labeled full_sample_unvalidated)",
    )
    parser.add_argument("--slippage-bps", type=float, default=5.0, help="Slippage in bps per side. Default: 5.0")
    parser.add_argument(
        "--fee-bps",
        type=float,
        default=None,
        help="Fee in bps per side (default: 2.0 equities, 5.0 crypto)",
    )
    parser.add_argument("--md", action="store_true", help="Output GitHub-flavored Markdown Receipt Card")
    parser.add_argument("--json", action="store_true", help="Output self-contained JSON (schema_version 1.0)")
    parser.add_argument("--card", default=None, help="Write a 1200x630 PNG Receipt Card to this path")
    parser.add_argument("--no-cache", action="store_true", help="Bypass local ~/.cache/strategy-audit/ cache")
    parser.add_argument("--no-ledger", action="store_true", help="Skip appending run summary to .strategy-audit/ledger.md")


def _load_market_data(args: argparse.Namespace, warmup_bars: int) -> MarketData:
    if args.data:
        return load_csv_market_data(
            csv_path=args.data,
            symbol=args.symbol,
            start=args.start,
            end=args.end,
        )
    return fetch_market_data(
        symbol=args.symbol or "SPY",
        start=args.start or "2019-01-01",
        end=args.end,
        no_cache=args.no_cache,
        warmup_bars=warmup_bars,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="strategy-audit",
        description=(
            "Test any trading hunch on real historical data in 30 seconds — "
            "Bar T+1 open fills, explicit slippage & fees, IS/OOS splits, and Gross-vs-Net Receipt Cards."
        ),
        epilog=(
            f"Live Backtest Playground ($0 Free tier, 5 daily backtests/mo, no CC): {RIVUS_LINKS['playground']} | "
            f"Research: {RIVUS_LINKS['research_hub']} | "
            f"Cloud & Hosted MCP (Basic $39/mo+): {RIVUS_LINKS['app']} · {RIVUS_LINKS['mcp_endpoint']}"
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Audit a built-in preset or custom YAML/JSON strategy spec")
    p_run.add_argument("target", help="Built-in preset slug (e.g., sma-200) or path to a YAML/JSON spec file")
    _add_common_backtest_args(p_run)

    p_bench = sub.add_parser("benchmark", help="Benchmark all 6 classic archetypes against Buy & Hold")
    _add_common_backtest_args(p_bench)

    p_presets = sub.add_parser("presets", help="List built-in strategy archetypes")
    p_presets.add_argument("--json", action="store_true", help="Output presets as JSON")

    p_init = sub.add_parser("init-spec", help="Write a documented starter YAML strategy spec")
    p_init.add_argument("output", help="Destination YAML file path (e.g., my-rule.yaml)")
    p_init.add_argument("--force", action="store_true", help="Overwrite destination file if it exists")

    return parser


def _cmd_presets(args: argparse.Namespace) -> int:
    presets = list_presets()
    if args.json:
        print(json.dumps([p.to_dict() for p in presets], indent=2))
        return 0

    con = Console()
    tbl = Table(title="strategy-audit Built-in Presets", box=box.SIMPLE_HEAVY, header_style="bold cyan")
    tbl.add_column("Slug", style="bold white")
    tbl.add_column("Name", style="cyan")
    tbl.add_column("Description", style="dim")
    for p in presets:
        tbl.add_row(p.slug, p.name, p.description)
    con.print(tbl)
    return 0


def _cmd_init_spec(args: argparse.Namespace) -> int:
    out = Path(args.output)
    if out.exists() and not args.force:
        print(f"Error: '{out}' already exists. Pass --force to overwrite.", file=sys.stderr)
        return 2
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(STARTER_SPEC_YAML, encoding="utf-8")
    print(f"Wrote starter strategy spec to {out}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    target = args.target
    if is_preset(target):
        spec = get_preset(target)
    else:
        spec = load_strategy_file(target)

    market_data = _load_market_data(args, warmup_bars=required_warmup_bars(spec))
    cfg = ExecutionConfig(
        slippage_bps=args.slippage_bps,
        fee_bps=args.fee_bps,
        oos_start=args.oos_start,
        full_sample=args.full_sample,
    )
    result = run_backtest(spec, market_data, cfg)

    if args.card:
        render_run_card(result, args.card)

    if not args.no_ledger:
        append_run_to_ledger(result)

    if args.json:
        print(render_run_json(result))
    elif args.md:
        print(render_run_markdown(result))
    else:
        render_run_terminal(result)
        if args.card:
            print(f"\nSaved PNG Receipt Card: {args.card}")
    return 0


def _cmd_benchmark(args: argparse.Namespace) -> int:
    specs = list_presets()
    warmup_bars = max((required_warmup_bars(s) for s in specs), default=0)
    market_data = _load_market_data(args, warmup_bars=warmup_bars)
    cfg = ExecutionConfig(
        slippage_bps=args.slippage_bps,
        fee_bps=args.fee_bps,
        oos_start=args.oos_start,
        full_sample=args.full_sample,
    )
    result = run_benchmark(specs, market_data, cfg)

    if args.card:
        render_benchmark_card(result, args.card)

    if not args.no_ledger:
        append_benchmark_to_ledger(result)

    if args.json:
        print(render_benchmark_json(result))
    elif args.md:
        print(render_benchmark_markdown(result))
    else:
        render_benchmark_terminal(result)
        if args.card:
            print(f"\nSaved PNG Receipt Card: {args.card}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    want_json = bool(getattr(args, "json", False))

    try:
        if args.command == "presets":
            return _cmd_presets(args)
        if args.command == "init-spec":
            return _cmd_init_spec(args)
        if args.command == "run":
            return _cmd_run(args)
        if args.command == "benchmark":
            return _cmd_benchmark(args)
        parser.print_help()
        return 2
    except LookaheadError as exc:
        if want_json:
            print(json.dumps({"error": exc.code, "message": str(exc)}, indent=2))
        else:
            print(f"Error [{exc.code}]: {exc}", file=sys.stderr)
        return 2
    except (SpecError, BacktestError) as exc:
        if want_json:
            print(json.dumps({"error": "SPEC_ERROR", "message": str(exc)}, indent=2))
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 2
    except DataFetchError as exc:
        if want_json:
            print(json.dumps({"error": "DATA_FETCH_ERROR", "message": str(exc)}, indent=2))
        else:
            print(f"Data Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
