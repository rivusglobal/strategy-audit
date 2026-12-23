"""Tests for data parsers, renderers (JSON/Markdown/PNG), ledger logging, and CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from rich.console import Console

from strategy_audit import DISCLOSURE, PASS_VERDICT, RANDOM_PRICE_NOTE
from strategy_audit.cli import build_parser, main as cli_main
from strategy_audit.data import (
    DataFetchError,
    MarketData,
    classify_symbol,
    load_csv_market_data,
    parse_binance_klines_payload,
    parse_yahoo_chart_payload,
)
from strategy_audit.engine import run_backtest, run_benchmark
from strategy_audit.ledger import append_benchmark_to_ledger, append_run_to_ledger
from strategy_audit.presets import get_preset, list_presets
from strategy_audit.render import (
    AMBER_HEX,
    CARD_HEIGHT,
    CARD_WIDTH,
    GREEN_HEX,
    PNG_FOOTER_URL,
    RED_HEX,
    _FontKit,
    _text_width,
    _verdict_color,
    _verdict_rich_style,
    render_benchmark_card,
    render_benchmark_json,
    render_benchmark_markdown,
    render_benchmark_terminal,
    render_run_card,
    render_run_json,
    render_run_markdown,
    render_run_terminal,
)


def test_classify_symbol_equities_and_crypto() -> None:
    assert classify_symbol("spy") == ("SPY", "equity", None)
    assert classify_symbol("BRK-B") == ("BRK-B", "equity", None)
    assert classify_symbol("btc-usd") == ("BTC-USD", "crypto", "BTCUSDT")
    assert classify_symbol("ETHUSDT") == ("ETH-USD", "crypto", "ETHUSDT")
    assert classify_symbol("sol-usdt") == ("SOL-USD", "crypto", "SOLUSDT")


def test_parse_yahoo_chart_payload_applies_adjclose_ratio() -> None:
    payload = {
        "chart": {
            "result": [
                {
                    "timestamp": [1704153600, 1704240000, 1704326400],
                    "indicators": {
                        "quote": [
                            {
                                "open": [200.0, None, 100.0],
                                "high": [210.0, 200.0, 105.0],
                                "low": [190.0, 195.0, 98.0],
                                "close": [200.0, 198.0, 104.0],
                                "volume": [1000, 2000, 3000],
                            }
                        ],
                        "adjclose": [{"adjclose": [100.0, 99.0, 104.0]}],
                    },
                }
            ],
            "error": None,
        }
    }
    bars = parse_yahoo_chart_payload(payload, start_date="2024-01-01", end_date="2024-01-10")
    assert len(bars) == 2  # middle None open skipped
    # First bar scaled by 0.5 (2-for-1 split adjustment)
    assert bars[0].open == pytest.approx(100.0)
    assert bars[0].high == pytest.approx(105.0)
    assert bars[0].low == pytest.approx(95.0)
    assert bars[0].close == pytest.approx(100.0)
    assert bars[1].close == pytest.approx(104.0)


def test_parse_yahoo_error_raises_loudly() -> None:
    with pytest.raises(DataFetchError):
        parse_yahoo_chart_payload({"chart": {"error": {"description": "Not Found"}}}, "2024-01-01", "2024-12-31")


def test_parse_binance_klines_excludes_open_candle() -> None:
    # 2024-01-01 00:00:00 UTC = 1704067200000 ms
    closed_row = [1704067200000, "42000", "43000", "41500", "42500", "100.5", 1704153599999]
    open_row = [1704153600000, "42500", "44000", "42000", "43500", "50.0", 9999999999999]
    bars = parse_binance_klines_payload(
        [closed_row, open_row],
        start_date="2024-01-01",
        end_date="2024-01-05",
        now_ms=1704160000000,
    )
    assert len(bars) == 1
    assert bars[0].date == "2024-01-01"
    assert bars[0].close == 42500.0


def test_json_markdown_terminal_and_links_integrity(equity_market_data: MarketData) -> None:
    res = run_backtest(get_preset("sma-200"), equity_market_data)
    raw_json = render_run_json(res)
    data = json.loads(raw_json)

    assert data["schema_version"] == "1.0"
    assert data["disclosure"] == DISCLOSURE
    assert "Bar T+1 open fills" in data["execution"]["summary"]
    assert data["links"]["playground"] == "https://rivus.global/playground/"
    assert data["links"]["research_hub"] == "https://rivus.global/research/"
    assert data["links"]["app"] == "https://app.rivus.global"
    assert data["links"]["mcp_endpoint"] == "https://mcp.rivus.global/mcp"
    assert "/arena/" not in raw_json
    assert "roster.json" not in raw_json
    assert "mcp.rivus.global/mcp/" not in raw_json

    md = render_run_markdown(res)
    assert DISCLOSURE in md
    assert "Bar T+1 open fills" in md
    assert "https://rivus.global/playground/" in md
    assert "$0 Free tier" in md
    assert "https://rivus.global/research/" in md
    assert "https://app.rivus.global" in md
    assert "https://mcp.rivus.global/mcp" in md
    assert "mcp.rivus.global/mcp/" not in md
    assert "/arena/" not in md

    run_con = Console(record=True, width=140)
    render_run_terminal(res, console=run_con)
    run_term = run_con.export_text()
    assert DISCLOSURE in run_term
    assert "https://rivus.global/playground/" in run_term
    assert "https://rivus.global/research/" in run_term
    assert "https://app.rivus.global" in run_term
    assert "https://mcp.rivus.global/mcp" in run_term

    bench = run_benchmark(list_presets(), equity_market_data)
    bench_json = render_benchmark_json(bench)
    b_data = json.loads(bench_json)
    assert b_data["schema_version"] == "1.0"
    assert len(b_data["rows"]) == 6
    assert b_data["links"]["playground"] == "https://rivus.global/playground/"
    assert b_data["links"]["mcp_endpoint"] == "https://mcp.rivus.global/mcp"

    bench_md = render_benchmark_markdown(bench)
    assert DISCLOSURE in bench_md
    assert "https://rivus.global/playground/" in bench_md
    assert "https://rivus.global/research/" in bench_md
    assert "https://app.rivus.global" in bench_md
    assert "https://mcp.rivus.global/mcp" in bench_md

    bench_con = Console(record=True, width=140)
    render_benchmark_terminal(bench, console=bench_con)
    bench_term = bench_con.export_text()
    assert DISCLOSURE in bench_term
    assert "https://rivus.global/playground/" in bench_term
    assert "https://rivus.global/research/" in bench_term

    help_text = build_parser().format_help()
    assert "https://rivus.global/playground/" in help_text
    assert "https://mcp.rivus.global/mcp" in help_text


def test_png_cards_are_1200x630_under_150kb_and_footer_unclipped(
    equity_market_data: MarketData, tmp_path: Path
) -> None:
    assert PNG_FOOTER_URL == "rivus.global/playground · rivus.global/research"
    fonts = _FontKit()
    probe = Image.new("RGB", (CARD_WIDTH, CARD_HEIGHT))
    draw = ImageDraw.Draw(probe)
    disc_right = 32 + _text_width(draw, DISCLOSURE, fonts.sans(12, bold=True))
    url_left = CARD_WIDTH - 32 - _text_width(draw, PNG_FOOTER_URL, fonts.mono(12, bold=True))
    assert url_left - disc_right >= 40

    res = run_backtest(get_preset("sma-200"), equity_market_data)
    run_png = tmp_path / "run.png"
    render_run_card(res, run_png)
    assert run_png.is_file()
    assert run_png.stat().st_size < 150 * 1024
    with Image.open(run_png) as img:
        assert img.size == (CARD_WIDTH, CARD_HEIGHT)

    bench = run_benchmark(list_presets(), equity_market_data)
    bench_png = tmp_path / "bench.png"
    render_benchmark_card(bench, bench_png)
    assert bench_png.is_file()
    assert bench_png.stat().st_size < 150 * 1024
    with Image.open(bench_png) as img:
        assert img.size == (CARD_WIDTH, CARD_HEIGHT)


def test_ledger_appends_runs_and_benchmarks(equity_market_data: MarketData, tmp_path: Path) -> None:
    ledger = tmp_path / ".strategy-audit" / "ledger.md"
    res = run_backtest(get_preset("sma-200"), equity_market_data)
    append_run_to_ledger(res, ledger_path=ledger)

    bench = run_benchmark(list_presets(), equity_market_data)
    append_benchmark_to_ledger(bench, ledger_path=ledger)

    content = ledger.read_text(encoding="utf-8")
    assert DISCLOSURE in content
    assert "`sma-200`" in content
    assert "`buy-and-hold`" in content


def test_cli_presets_init_spec_and_lookahead_exit_code(tmp_path: Path, capsys) -> None:
    assert cli_main(["presets", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out) == 6

    starter = tmp_path / "starter.yaml"
    assert cli_main(["init-spec", str(starter)]) == 0
    assert starter.is_file()
    capsys.readouterr()  # clear init-spec stdout before checking JSON error output

    bad = tmp_path / "bad.yaml"
    bad.write_text(
        "name: Bad\nindicators:\n  s:\n    type: sma\n    window: 5\n    shift: -1\nentry:\n  gt: [close, s]\n",
        encoding="utf-8",
    )
    code = cli_main(["run", str(bad), "--json"])
    assert code == 2
    err_payload = json.loads(capsys.readouterr().out)
    assert err_payload["error"] == "LOOKAHEAD_FLAGGED"


def test_verdict_colors_and_styles_include_trailed_bh() -> None:
    assert _verdict_color("Beat B&H in this window") == GREEN_HEX
    assert _verdict_color("Trailed B&H") == AMBER_HEX
    assert _verdict_color("Regime-Dependent") == AMBER_HEX
    assert _verdict_color("Bled Out on Fees") == RED_HEX
    assert _verdict_color("Rejected at OOS Gate") == RED_HEX
    assert _verdict_rich_style("Trailed B&H") == "bold yellow"


def _write_csv(path: Path, bars, *, headers: str = "Date,Open,High,Low,Close,Volume", reverse: bool = False, adj_scale: float | None = None) -> None:
    rows = list(reversed(bars)) if reverse else list(bars)
    lines = [headers]
    for b in rows:
        if adj_scale is not None:
            lines.append(f"{b.date},{b.open},{b.high},{b.low},{b.close},{b.close * adj_scale},{b.volume}")
        elif "Volume" in headers or "volume" in headers:
            lines.append(f"{b.date},{b.open},{b.high},{b.low},{b.close},{b.volume}")
        else:
            lines.append(f"{b.date},{b.open},{b.high},{b.low},{b.close}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_csv_data_run_benchmark_optional_symbol_and_warmup(equity_market_data: MarketData, tmp_path: Path, capsys) -> None:
    csv_path = tmp_path / "prices.csv"
    # Descending order + mixed-case headers + no Volume column
    _write_csv(csv_path, equity_market_data.bars, headers="TIMESTAMP,open,HIGH,low,Close", reverse=True)

    # 1. `run` with --data and omitted --symbol / --start / --end
    code = cli_main(["run", "sma-200", "--data", str(csv_path), "--json", "--no-ledger"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["market"]["canonical_symbol"] == "PRICES"
    assert payload["market"]["data_source"] == "csv"
    assert payload["metrics"]["full_sample"]["start_date"] == equity_market_data.bars[0].date
    assert payload["metrics"]["full_sample"]["end_date"] == equity_market_data.bars[-1].date

    # 2. `benchmark` with --data, explicit --symbol, and --start after 260 warmup rows
    eval_start = equity_market_data.bars[260].date
    eval_end = equity_market_data.bars[520].date
    card_path = tmp_path / "csv-bench.png"
    code = cli_main(
        [
            "benchmark",
            "--data",
            str(csv_path),
            "--symbol",
            "MYETF",
            "--start",
            eval_start,
            "--end",
            eval_end,
            "--full-sample",
            "--json",
            "--no-ledger",
            "--card",
            str(card_path),
        ]
    )
    assert code == 0
    b_payload = json.loads(capsys.readouterr().out)
    assert b_payload["market"]["canonical_symbol"] == "MYETF"
    assert b_payload["market"]["data_source"] == "csv"
    assert b_payload["benchmark"]["primary_metrics"]["start_date"] == eval_start
    assert b_payload["benchmark"]["primary_metrics"]["end_date"] == eval_end
    assert b_payload["benchmark"]["primary_metrics"]["bars"] == 261
    # Verify warmup rows enabled dual-momentum (252d ROC) to be active inside the 261-bar window
    dm_row = next(r for r in b_payload["rows"] if r["slug"] == "dual-momentum")
    assert dm_row["primary_metrics"]["time_in_market_pct"] > 20.0
    assert card_path.is_file()
    assert card_path.stat().st_size < 150 * 1024


def test_csv_adj_close_scaling_and_validation_errors(equity_market_data: MarketData, tmp_path: Path, capsys) -> None:
    # Adj Close scaling (2-for-1 split ratio 0.5)
    adj_csv = tmp_path / "split_spy.csv"
    _write_csv(
        adj_csv,
        equity_market_data.bars[:40],
        headers="Date,Open,High,Low,Close,Adj Close,Volume",
        adj_scale=0.5,
    )
    md = load_csv_market_data(adj_csv)
    assert md.source == "csv"
    assert md.canonical_symbol == "SPLIT_SPY"
    assert md.bars[0].close == pytest.approx(equity_market_data.bars[0].close * 0.5)
    assert md.bars[0].open == pytest.approx(equity_market_data.bars[0].open * 0.5)

    # Missing file
    missing = tmp_path / "nope.csv"
    with pytest.raises(DataFetchError, match="not found"):
        load_csv_market_data(missing)
    assert cli_main(["run", "sma-200", "--data", str(missing), "--json", "--no-ledger"]) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "DATA_FETCH_ERROR"

    # Missing required columns
    bad_cols = tmp_path / "bad_cols.csv"
    bad_cols.write_text("Date,Open,Close\n2024-01-01,100,101\n", encoding="utf-8")
    with pytest.raises(DataFetchError, match="missing required column"):
        load_csv_market_data(bad_cols)

    # Duplicate dates
    dup_csv = tmp_path / "dup.csv"
    dup_csv.write_text(
        "Date,Open,High,Low,Close\n2024-01-01,100,101,99,100.5\n2024-01-01,100,102,99,101\n",
        encoding="utf-8",
    )
    with pytest.raises(DataFetchError, match="Duplicate date"):
        load_csv_market_data(dup_csv)

    # Invalid numeric price
    bad_num = tmp_path / "bad_num.csv"
    bad_num.write_text("Date,Open,High,Low,Close\n2024-01-01,abc,101,99,100.5\n", encoding="utf-8")
    with pytest.raises(DataFetchError, match="Invalid open value"):
        load_csv_market_data(bad_num)

    # Empty date range
    with pytest.raises(DataFetchError, match="no bars in requested date range"):
        load_csv_market_data(adj_csv, start="2099-01-01")


def test_pass_label_and_random_price_note(equity_market_data: MarketData) -> None:
    assert PASS_VERDICT == "Beat B&H in this window"
    bench = run_benchmark(list_presets(), equity_market_data)
    md = render_benchmark_markdown(bench).splitlines()
    last_row = max(i for i, line in enumerate(md) if line.startswith("|"))
    assert md[last_row + 2] == RANDOM_PRICE_NOTE
    assert json.loads(render_benchmark_json(bench))["rows_note"] == RANDOM_PRICE_NOTE
    console = Console(width=200, record=True)
    render_benchmark_terminal(bench, console)
    assert RANDOM_PRICE_NOTE in console.export_text()
