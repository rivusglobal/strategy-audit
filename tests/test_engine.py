"""Tests for deterministic daily backtest engine: Bar T+1 open fills, cost drag, IS/OOS splits, presets."""

from __future__ import annotations

import datetime as dt

import pytest

from strategy_audit.data import Bar, MarketData
from strategy_audit.engine import BacktestError, ExecutionConfig, run_backtest, run_benchmark
from strategy_audit.presets import list_presets
from strategy_audit.specs import parse_strategy_dict


def _make_overnight_gap_series() -> MarketData:
    """Bar 0..24 flat at 100. Bar 25 closes at 102 (triggers close > sma5).
    Bar 26 opens at 112.2 (+10% overnight gap!) and closes flat intraday at 112.2.
    Bars 27..49 stay flat at 112.2.
    """
    d0 = dt.date(2023, 1, 1)
    bars: list[Bar] = []
    for i in range(50):
        d = (d0 + dt.timedelta(days=i)).isoformat()
        if i < 25:
            o = h = l = c = 100.0
        elif i == 25:
            o, h, l, c = 100.0, 102.0, 100.0, 102.0
        elif i == 26:
            # +10% overnight gap from 102.0 -> 112.2, zero intraday move
            o, h, l, c = 112.2, 112.2, 112.2, 112.2
        else:
            o = h = l = c = 112.2
        bars.append(Bar(date=d, open=o, high=h, low=l, close=c, volume=1000.0))
    return MarketData(
        symbol="GAP",
        canonical_symbol="GAP",
        asset_class="equity",
        source="yahoo",
        bars=tuple(bars),
    )


def test_bar_t_plus_1_open_fill_misses_overnight_gap_unlike_gross_illusion() -> None:
    md = _make_overnight_gap_series()
    spec = parse_strategy_dict(
        {
            "name": "Simple 5d SMA",
            "indicators": {"s5": {"type": "sma", "window": 5}},
            "entry": {"gt": ["close", "s5"]},
        }
    )
    res = run_backtest(
        spec,
        md,
        ExecutionConfig(slippage_bps=0.0, fee_bps=0.0, full_sample=True),
    )
    # Gross Illusion filled at Bar 25 close (102.0) -> captures full +10% overnight gap to 112.2
    assert res.full_metrics.gross_return_pct == pytest.approx(10.0, abs=1e-6)
    # Net Realistic filled at Bar 26 open (112.2) -> misses the overnight gap completely (0.0% return)
    assert res.full_metrics.net_return_pct == pytest.approx(0.0, abs=1e-6)
    assert res.full_metrics.fill_cost_drag_pp == pytest.approx(-10.0, abs=1e-6)


def test_explicit_slippage_and_fee_cost_drag_exact_math() -> None:
    """Alternating flat/long bars with zero overnight gap isolate exact per-side friction math."""
    d0 = dt.date(2023, 1, 1)
    bars: list[Bar] = []
    # Flat prices except gentle +0.1% intraday on odd days, zero overnight gap
    price = 100.0
    for i in range(60):
        d = (d0 + dt.timedelta(days=i)).isoformat()
        o = price
        c = price * (1.002 if i % 2 == 1 else 0.999)
        bars.append(Bar(date=d, open=o, high=max(o, c), low=min(o, c), close=c, volume=1000.0))
        price = c

    md = MarketData(symbol="CHOP", canonical_symbol="CHOP", asset_class="equity", source="yahoo", bars=tuple(bars))
    spec = parse_strategy_dict(
        {
            "name": "High churn 2d SMA",
            "indicators": {"s2": {"type": "sma", "window": 2}},
            "entry": {"gt": ["close", "s2"]},
        }
    )
    res_zero = run_backtest(spec, md, ExecutionConfig(slippage_bps=0.0, fee_bps=0.0, full_sample=True))
    res_cost = run_backtest(spec, md, ExecutionConfig(slippage_bps=50.0, fee_bps=25.0, full_sample=True))

    # Zero overnight gap => 0-cost Net equals Gross identically
    assert res_zero.full_metrics.net_return_pct == pytest.approx(res_zero.full_metrics.gross_return_pct, abs=1e-6)
    # High friction produces strictly negative drag
    assert res_cost.full_metrics.net_return_pct < res_zero.full_metrics.net_return_pct
    assert res_cost.full_metrics.fill_cost_drag_pp == pytest.approx(
        res_cost.full_metrics.net_return_pct - res_cost.full_metrics.gross_return_pct,
        abs=1e-9,
    )


def test_bled_out_on_fees_verdict_triggers_when_friction_flips_gross_profit() -> None:
    """Strategy with positive OOS gross return flipped negative by fees gets 'Bled Out on Fees'."""
    d0 = dt.date(2022, 1, 1)
    bars: list[Bar] = []
    price = 100.0
    for i in range(200):
        d = (d0 + dt.timedelta(days=i)).isoformat()
        o = price
        # Gently upward choppy series: up 0.6% on even bars, down 0.2% on odd bars
        c = price * (1.006 if i % 2 == 0 else 0.998)
        bars.append(Bar(date=d, open=o, high=max(o, c), low=min(o, c), close=c, volume=1000.0))
        price = c
    md = MarketData(symbol="FEE", canonical_symbol="FEE", asset_class="equity", source="yahoo", bars=tuple(bars))
    spec = parse_strategy_dict(
        {
            "name": "Alternating churn",
            "indicators": {"s2": {"type": "sma", "window": 2}},
            "entry": {"lt": ["close", "s2"]},
        }
    )
    res = run_backtest(spec, md, ExecutionConfig(slippage_bps=40.0, fee_bps=20.0))
    assert res.oos_metrics is not None
    assert res.oos_metrics.gross_return_pct > 0.0
    assert res.oos_metrics.net_return_pct <= 0.0
    assert res.verdict == "Bled Out on Fees"


def test_is_oos_split_compounding_and_full_sample_label(equity_market_data: MarketData) -> None:
    spec = list_presets()[0]  # sma-200

    res_split = run_backtest(spec, equity_market_data, ExecutionConfig())
    assert res_split.split_mode == "is_oos"
    assert res_split.is_metrics is not None
    assert res_split.oos_metrics is not None
    # Verify exact IS * OOS compounding equals Full-Sample for Buy & Hold and Net
    is_bh = 1.0 + res_split.is_metrics.benchmark_return_pct / 100.0
    oos_bh = 1.0 + res_split.oos_metrics.benchmark_return_pct / 100.0
    full_bh = 1.0 + res_split.full_metrics.benchmark_return_pct / 100.0
    assert is_bh * oos_bh == pytest.approx(full_bh, rel=1e-6)

    is_net = 1.0 + res_split.is_metrics.net_return_pct / 100.0
    oos_net = 1.0 + res_split.oos_metrics.net_return_pct / 100.0
    full_net = 1.0 + res_split.full_metrics.net_return_pct / 100.0
    assert is_net * oos_net == pytest.approx(full_net, rel=1e-6)

    # Explicit oos_start
    oos_date = equity_market_data.bars[400].date
    res_explicit = run_backtest(spec, equity_market_data, ExecutionConfig(oos_start=oos_date))
    assert res_explicit.oos_metrics is not None
    assert res_explicit.oos_metrics.start_date == oos_date

    # Full-sample mode
    res_full = run_backtest(spec, equity_market_data, ExecutionConfig(full_sample=True))
    assert res_full.split_mode == "full_sample_unvalidated"
    assert res_full.is_metrics is None
    assert res_full.oos_metrics is None
    assert res_full.verdict == "Full-Sample Unvalidated"


def test_invalid_oos_start_raises_backtest_error(equity_market_data: MarketData) -> None:
    spec = list_presets()[0]
    with pytest.raises(BacktestError):
        run_backtest(spec, equity_market_data, ExecutionConfig(oos_start="2099-01-01"))


def test_all_six_presets_and_benchmark(crypto_market_data: MarketData) -> None:
    presets = list_presets()
    bench = run_benchmark(presets, crypto_market_data)
    assert bench.fee_bps == 5.0  # crypto default fee
    assert bench.slippage_bps == 5.0
    assert len(bench.rows) == 6
    assert bench.benchmark_row.verdict == "Benchmark"
    assert bench.benchmark_row.is_benchmark is True

    valid_verdicts = {
        "Passed OOS",
        "Rejected at OOS Gate",
        "Regime-Dependent",
        "Bled Out on Fees",
        "Full-Sample Unvalidated",
    }
    for row in bench.rows:
        assert row.verdict in valid_verdicts
        assert row.result is not None
        assert row.result.scorecard.pitch
        assert row.result.scorecard.quant_auditor
        assert row.result.scorecard.risk_manager
