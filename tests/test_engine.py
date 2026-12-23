"""Tests for deterministic daily backtest engine: Bar T+1 open fills, cost drag, IS/OOS splits, presets."""

from __future__ import annotations

import datetime as dt

import pytest

from strategy_audit.data import Bar, MarketData, compute_warmup_calendar_days
from strategy_audit.engine import (
    BacktestError,
    EquitySeries,
    ExecutionConfig,
    WindowMetrics,
    _build_scorecard,
    _determine_verdict,
    run_backtest,
    run_benchmark,
)
from strategy_audit.presets import get_preset, list_presets
from strategy_audit.specs import parse_strategy_dict, required_warmup_bars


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
        "Beat B&H in this window",
        "Trailed B&H",
        "Rejected at OOS Gate",
        "Regime-Dependent",
        "Bled Out on Fees",
        "Full-Sample Unvalidated",
    }
    for row in bench.rows:
        assert row.verdict in valid_verdicts
        if row.primary.net_return_pct < row.primary.benchmark_return_pct:
            assert row.verdict != "Beat B&H in this window"
        assert row.result is not None
        assert row.result.scorecard.pitch
        assert row.result.scorecard.quant_auditor
        assert row.result.scorecard.risk_manager


def _make_window_metrics(
    *,
    label: str = "OOS",
    gross_ret: float = 20.0,
    net_ret: float = 19.0,
    net_sharpe: float = 0.70,
    max_dd: float = -10.0,
    trades: int = 5,
    time_in_mkt: float = 75.0,
    bh_ret: float = 30.0,
    bh_sharpe: float = 0.80,
    bh_dd: float = -18.0,
) -> WindowMetrics:
    return WindowMetrics(
        label=label,
        start_date="2024-01-02",
        end_date="2026-12-01",
        bars=500,
        gross_return_pct=gross_ret,
        net_return_pct=net_ret,
        fill_cost_drag_pp=net_ret - gross_ret,
        gross_sharpe=net_sharpe + 0.05,
        net_sharpe=net_sharpe,
        max_drawdown_pct=max_dd,
        gross_max_drawdown_pct=max_dd,
        annualized_turnover=4.0,
        round_trip_trades=trades,
        time_in_market_pct=time_in_mkt,
        benchmark_return_pct=bh_ret,
        benchmark_sharpe=bh_sharpe,
        benchmark_max_drawdown_pct=bh_dd,
        vs_benchmark_pp=net_ret - bh_ret,
        beat_benchmark=net_ret > bh_ret,
        equity_curve=EquitySeries(dates=("2024-01-02", "2026-12-01"), gross=(1.0, 1.2), net=(1.0, 1.19), benchmark=(1.0, 1.3)),
    )


def test_verdict_never_passes_when_trailing_buy_and_hold_and_handles_edge_cases() -> None:
    is_solid = _make_window_metrics(label="IS", net_ret=40.0, net_sharpe=0.80, bh_ret=35.0)

    # 1. Trailing B&H with strong Sharpe and lower DD must NEVER read as "Beat B&H in this window" -> "Trailed B&H"
    oos_trailed = _make_window_metrics(
        gross_ret=22.0, net_ret=21.0, net_sharpe=0.70, max_dd=-10.9, trades=5, bh_ret=38.2, bh_sharpe=0.87, bh_dd=-18.8
    )
    assert _determine_verdict("is_oos", is_solid, oos_trailed) == "Trailed B&H"

    # 2. Trailing B&H with <= 1 round-trip trade stays "Regime-Dependent"
    oos_low_trade = _make_window_metrics(
        gross_ret=27.3, net_ret=26.9, net_sharpe=0.71, max_dd=-22.8, trades=1, bh_ret=38.2, bh_sharpe=0.87
    )
    assert _determine_verdict("is_oos", is_solid, oos_low_trade) == "Regime-Dependent"

    # 3. Trailing B&H with severe IS->OOS Sharpe collapse stays "Regime-Dependent"
    is_huge = _make_window_metrics(label="IS", net_ret=120.0, net_sharpe=1.50, bh_ret=80.0)
    oos_collapsed = _make_window_metrics(gross_ret=12.0, net_ret=10.0, net_sharpe=0.40, trades=10, bh_ret=30.0)
    assert _determine_verdict("is_oos", is_huge, oos_collapsed) == "Regime-Dependent"

    # 4. Trailing B&H with weak IS and OOS Sharpe -> "Rejected at OOS Gate"
    is_weak = _make_window_metrics(label="IS", net_ret=5.0, net_sharpe=0.20, bh_ret=10.0)
    oos_weak = _make_window_metrics(gross_ret=3.0, net_ret=2.0, net_sharpe=0.15, trades=8, bh_ret=20.0)
    assert _determine_verdict("is_oos", is_weak, oos_weak) == "Rejected at OOS Gate"

    # 5. Strictly beating B&H with strong OOS Sharpe and no collapse -> "Beat B&H in this window"
    oos_beat = _make_window_metrics(gross_ret=45.0, net_ret=42.0, net_sharpe=0.95, trades=6, bh_ret=30.0, bh_sharpe=0.75)
    assert _determine_verdict("is_oos", is_solid, oos_beat) == "Beat B&H in this window"

    # 6. Beating B&H but with weak OOS Sharpe after strong IS -> "Regime-Dependent" (e.g. BTC sma-200)
    oos_beat_soft = _make_window_metrics(gross_ret=7.1, net_ret=4.3, net_sharpe=0.21, trades=14, bh_ret=-27.2, bh_sharpe=-0.35)
    assert _determine_verdict("is_oos", is_solid, oos_beat_soft) == "Regime-Dependent"

    # 7. Equal to B&H (0.0 pp alpha) -> neither "Beat B&H in this window" nor "Trailed B&H"
    oos_equal = _make_window_metrics(gross_ret=31.0, net_ret=30.0, net_sharpe=0.80, trades=5, bh_ret=30.0, bh_sharpe=0.80)
    equal_verdict = _determine_verdict("is_oos", is_solid, oos_equal)
    assert equal_verdict == "Regime-Dependent"
    assert equal_verdict != "Beat B&H in this window"
    assert equal_verdict != "Trailed B&H"

    oos_equal_weak = _make_window_metrics(gross_ret=2.0, net_ret=2.0, net_sharpe=0.15, trades=5, bh_ret=2.0, bh_sharpe=0.15)
    assert _determine_verdict("is_oos", is_weak, oos_equal_weak) == "Rejected at OOS Gate"

    # 8. Zero or negative net return edge cases
    oos_zero_gross_pos = _make_window_metrics(gross_ret=4.0, net_ret=0.0, net_sharpe=0.0, trades=12, bh_ret=-5.0)
    assert _determine_verdict("is_oos", is_solid, oos_zero_gross_pos) == "Bled Out on Fees"

    oos_zero_gross_neg = _make_window_metrics(gross_ret=-1.0, net_ret=0.0, net_sharpe=0.0, trades=3, bh_ret=-5.0)
    assert _determine_verdict("is_oos", is_solid, oos_zero_gross_neg) == "Rejected at OOS Gate"

    oos_neg = _make_window_metrics(gross_ret=-3.0, net_ret=-5.0, net_sharpe=-0.25, trades=10, bh_ret=-20.0)
    assert _determine_verdict("is_oos", is_solid, oos_neg) == "Rejected at OOS Gate"

    # 9. Never invested -> "Rejected at OOS Gate"
    oos_idle = _make_window_metrics(gross_ret=0.0, net_ret=0.0, net_sharpe=0.0, trades=0, time_in_mkt=0.0, bh_ret=-10.0)
    assert _determine_verdict("is_oos", is_solid, oos_idle) == "Rejected at OOS Gate"

    # 10. Full-sample mode -> "Full-Sample Unvalidated"
    assert _determine_verdict("full_sample_unvalidated", None, None) == "Full-Sample Unvalidated"

    # 11. Risk Manager scorecard explicitly explains "Trailed B&H"
    sc = _build_scorecard(get_preset("sma-200"), "SPY", "is_oos", is_solid, oos_trailed, oos_trailed, "Trailed B&H")
    assert "trailed passive Buy & Hold" in sc.risk_manager


def test_pre_start_warmup_readies_indicators_on_day_one_without_distorting_window() -> None:
    """Warmup bars before eval_start ready 200/252d indicators on day 1 without shifting B&H or IS/OOS."""
    d0 = dt.date(2020, 1, 1)
    bars: list[Bar] = []
    price = 100.0
    for i in range(500):
        d = (d0 + dt.timedelta(days=i)).isoformat()
        o = price
        c = price * 1.0015  # steady upward trend so close > sma200 and roc252 > 0
        bars.append(Bar(date=d, open=o, high=c * 1.002, low=o * 0.998, close=c, volume=10_000.0))
        price = c

    eval_idx = 260
    eval_start = bars[eval_idx].date

    md_warm = MarketData(
        symbol="UP",
        canonical_symbol="UP",
        asset_class="equity",
        source="csv",
        bars=tuple(bars),
        eval_start_date=eval_start,
    )
    md_cold = MarketData(
        symbol="UP",
        canonical_symbol="UP",
        asset_class="equity",
        source="csv",
        bars=tuple(bars[eval_idx:]),
    )

    for slug in ("sma-200", "dual-momentum"):
        spec = get_preset(slug)
        assert required_warmup_bars(spec) >= 200

        res_warm = run_backtest(spec, md_warm, ExecutionConfig(slippage_bps=3.0, fee_bps=2.0))
        res_cold = run_backtest(spec, md_cold, ExecutionConfig(slippage_bps=3.0, fee_bps=2.0))

        # Evaluation window dates, bar counts, and B&H return must be identical with and without warmup
        assert res_warm.full_metrics.start_date == eval_start
        assert res_warm.full_metrics.end_date == bars[-1].date
        assert res_warm.full_metrics.bars == len(bars) - eval_idx == res_cold.full_metrics.bars
        assert res_warm.full_metrics.equity_curve.dates[0] == eval_start
        assert res_warm.full_metrics.benchmark_return_pct == pytest.approx(
            res_cold.full_metrics.benchmark_return_pct, rel=1e-9
        )

        # IS/OOS split operates strictly over the evaluation window (zero warmup leakage)
        assert res_warm.is_metrics is not None and res_warm.oos_metrics is not None
        assert res_warm.is_metrics.start_date == eval_start
        assert res_warm.is_metrics.bars + res_warm.oos_metrics.bars == res_warm.full_metrics.bars
        assert res_warm.is_metrics.start_date == res_cold.is_metrics.start_date  # type: ignore[union-attr]
        assert res_warm.oos_metrics.start_date == res_cold.oos_metrics.start_date  # type: ignore[union-attr]

        # Exact IS * OOS compounding equals Full-Sample
        is_net = 1.0 + res_warm.is_metrics.net_return_pct / 100.0
        oos_net = 1.0 + res_warm.oos_metrics.net_return_pct / 100.0
        full_net = 1.0 + res_warm.full_metrics.net_return_pct / 100.0
        assert is_net * oos_net == pytest.approx(full_net, rel=1e-6)

        # With pre-start warmup, strategy is invested on day 1 instead of sitting in cash
        assert res_warm.full_metrics.time_in_market_pct == pytest.approx(100.0, abs=1e-6)
        assert res_cold.full_metrics.time_in_market_pct < 25.0
        assert res_warm.full_metrics.net_return_pct > res_cold.full_metrics.net_return_pct

    # Warmup calendar conversion sanity check
    assert compute_warmup_calendar_days(254, "equity") >= 400
    assert compute_warmup_calendar_days(254, "crypto") >= 254
    assert compute_warmup_calendar_days(0, "equity") == 0
