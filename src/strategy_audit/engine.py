"""Deterministic daily backtest engine with Gross Illusion vs Net Realistic accounting."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from strategy_audit import DISCLOSURE, RIVUS_LINKS, PASS_VERDICT, RANDOM_PRICE_NOTE
from strategy_audit.data import MarketData
from strategy_audit.specs import (
    StrategySpec,
    compute_annualized_vol,
    compute_indicator_series,
    evaluate_rule,
)

MIN_SPLIT_BARS = 20


class BacktestError(ValueError):
    """Raised when backtest configuration or data window is invalid."""


@dataclass(frozen=True)
class ExecutionConfig:
    slippage_bps: float = 5.0
    fee_bps: float | None = None
    oos_start: str | None = None
    full_sample: bool = False
    is_fraction: float = 0.70
    eval_start: str | None = None


@dataclass(frozen=True)
class EquitySeries:
    dates: tuple[str, ...]
    gross: tuple[float, ...]
    net: tuple[float, ...]
    benchmark: tuple[float, ...]


@dataclass(frozen=True)
class WindowMetrics:
    label: str  # "IS" | "OOS" | "FULL"
    start_date: str
    end_date: str
    bars: int
    gross_return_pct: float
    net_return_pct: float
    fill_cost_drag_pp: float
    gross_sharpe: float
    net_sharpe: float
    max_drawdown_pct: float
    gross_max_drawdown_pct: float
    annualized_turnover: float
    round_trip_trades: int
    time_in_market_pct: float
    benchmark_return_pct: float
    benchmark_sharpe: float
    benchmark_max_drawdown_pct: float
    vs_benchmark_pp: float
    beat_benchmark: bool
    equity_curve: EquitySeries

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "bars": self.bars,
            "gross_return_pct": round(self.gross_return_pct, 2),
            "net_return_pct": round(self.net_return_pct, 2),
            "fill_cost_drag_pp": round(self.fill_cost_drag_pp, 2),
            "gross_sharpe": round(self.gross_sharpe, 2),
            "net_sharpe": round(self.net_sharpe, 2),
            "max_drawdown_pct": round(self.max_drawdown_pct, 2),
            "gross_max_drawdown_pct": round(self.gross_max_drawdown_pct, 2),
            "annualized_turnover": round(self.annualized_turnover, 2),
            "round_trip_trades": self.round_trip_trades,
            "time_in_market_pct": round(self.time_in_market_pct, 1),
            "benchmark_return_pct": round(self.benchmark_return_pct, 2),
            "benchmark_sharpe": round(self.benchmark_sharpe, 2),
            "benchmark_max_drawdown_pct": round(self.benchmark_max_drawdown_pct, 2),
            "vs_benchmark_pp": round(self.vs_benchmark_pp, 2),
            "beat_benchmark": self.beat_benchmark,
        }


@dataclass(frozen=True)
class Scorecard:
    pitch: str
    quant_auditor: str
    risk_manager: str

    def to_dict(self) -> dict[str, str]:
        return {
            "pitch": self.pitch,
            "quant_auditor": self.quant_auditor,
            "risk_manager": self.risk_manager,
        }


@dataclass(frozen=True)
class AuditResult:
    spec: StrategySpec
    symbol: str
    canonical_symbol: str
    asset_class: str
    data_source: str
    split_mode: str  # "is_oos" | "full_sample_unvalidated"
    slippage_bps: float
    fee_bps: float
    is_metrics: WindowMetrics | None
    oos_metrics: WindowMetrics | None
    full_metrics: WindowMetrics
    verdict: str
    scorecard: Scorecard

    @property
    def primary_metrics(self) -> WindowMetrics:
        return self.oos_metrics if self.oos_metrics is not None else self.full_metrics

    @property
    def execution_summary(self) -> str:
        base = (
            f"Bar T+1 open fills | Slippage: {self.slippage_bps:g} bps/side | "
            f"Fee: {self.fee_bps:g} bps/side"
        )
        if self.split_mode == "is_oos" and self.is_metrics and self.oos_metrics:
            return (
                f"{base} | IS: {self.is_metrics.start_date}..{self.is_metrics.end_date} | "
                f"OOS: {self.oos_metrics.start_date}..{self.oos_metrics.end_date}"
            )
        return (
            f"{base} | Full Sample (Unvalidated): "
            f"{self.full_metrics.start_date}..{self.full_metrics.end_date}"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "mode": "run",
            "disclosure": DISCLOSURE,
            "strategy": self.spec.to_dict(),
            "market": {
                "symbol": self.symbol,
                "canonical_symbol": self.canonical_symbol,
                "asset_class": self.asset_class,
                "data_source": self.data_source,
            },
            "execution": {
                "fill_model": "Bar T+1 open fills",
                "gross_model": "Bar T close fills, 0 bps slippage, 0 bps fee",
                "slippage_bps_per_side": self.slippage_bps,
                "fee_bps_per_side": self.fee_bps,
                "split_mode": self.split_mode,
                "summary": self.execution_summary,
            },
            "verdict": self.verdict,
            "primary_window": self.primary_metrics.label,
            "metrics": {
                "in_sample": self.is_metrics.to_dict() if self.is_metrics else None,
                "out_of_sample": self.oos_metrics.to_dict() if self.oos_metrics else None,
                "full_sample": self.full_metrics.to_dict(),
            },
            "scorecard": self.scorecard.to_dict(),
            "links": RIVUS_LINKS,
        }


@dataclass(frozen=True)
class BenchmarkRow:
    slug: str
    name: str
    is_benchmark: bool
    primary: WindowMetrics
    is_metrics: WindowMetrics | None
    full_metrics: WindowMetrics
    verdict: str
    result: AuditResult | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "name": self.name,
            "is_benchmark": self.is_benchmark,
            "verdict": self.verdict,
            "primary_metrics": self.primary.to_dict(),
            "in_sample": self.is_metrics.to_dict() if self.is_metrics else None,
            "full_sample": self.full_metrics.to_dict(),
        }


@dataclass(frozen=True)
class BenchmarkResult:
    symbol: str
    canonical_symbol: str
    asset_class: str
    data_source: str
    split_mode: str
    slippage_bps: float
    fee_bps: float
    rows: tuple[BenchmarkRow, ...]
    benchmark_row: BenchmarkRow

    @property
    def execution_summary(self) -> str:
        first = self.rows[0]
        base = (
            f"Bar T+1 open fills | Slippage: {self.slippage_bps:g} bps/side | "
            f"Fee: {self.fee_bps:g} bps/side"
        )
        if self.split_mode == "is_oos" and first.is_metrics:
            return (
                f"{base} | IS: {first.is_metrics.start_date}..{first.is_metrics.end_date} | "
                f"OOS: {first.primary.start_date}..{first.primary.end_date}"
            )
        return (
            f"{base} | Full Sample (Unvalidated): "
            f"{first.full_metrics.start_date}..{first.full_metrics.end_date}"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "mode": "benchmark",
            "disclosure": DISCLOSURE,
            "market": {
                "symbol": self.symbol,
                "canonical_symbol": self.canonical_symbol,
                "asset_class": self.asset_class,
                "data_source": self.data_source,
            },
            "execution": {
                "fill_model": "Bar T+1 open fills",
                "gross_model": "Bar T close fills, 0 bps slippage, 0 bps fee",
                "slippage_bps_per_side": self.slippage_bps,
                "fee_bps_per_side": self.fee_bps,
                "split_mode": self.split_mode,
                "summary": self.execution_summary,
            },
            "rows": [r.to_dict() for r in self.rows],
            "rows_note": RANDOM_PRICE_NOTE,
            "benchmark": self.benchmark_row.to_dict(),
            "links": RIVUS_LINKS,
        }


def _compute_sharpe(returns: list[float], ann_factor: int) -> float:
    n = len(returns)
    if n < 2:
        return 0.0
    mean = sum(returns) / n
    var = sum((r - mean) ** 2 for r in returns) / (n - 1)
    std = math.sqrt(var)
    if std <= 1e-12:
        return 0.0
    return (mean / std) * math.sqrt(float(ann_factor))


def _compound_curve(returns: list[float]) -> list[float]:
    eq = 1.0
    curve = [1.0]
    for r in returns:
        eq *= max(0.0, 1.0 + r)
        curve.append(eq)
    return curve


def _max_drawdown_pct(curve: list[float]) -> float:
    peak = curve[0] if curve else 1.0
    worst = 0.0
    for val in curve:
        if val > peak:
            peak = val
        if peak > 0:
            dd = (val / peak) - 1.0
            if dd < worst:
                worst = dd
    return worst * 100.0


def _build_window_metrics(
    label: str,
    dates: list[str],
    r_gross: list[float],
    r_net: list[float],
    r_bh: list[float],
    turnover: list[float],
    entries: list[int],
    exits: list[int],
    active_weights: list[float],
    ret_start: int,
    ret_end: int,
    window_start_bar: int,
    window_end_bar: int,
    ann_factor: int,
) -> WindowMetrics:
    g_slice = r_gross[ret_start : ret_end + 1]
    n_slice = r_net[ret_start : ret_end + 1]
    b_slice = r_bh[ret_start : ret_end + 1]
    t_slice = turnover[ret_start : ret_end + 1]
    e_slice = entries[ret_start : ret_end + 1]
    x_slice = exits[ret_start : ret_end + 1]
    w_slice = active_weights[ret_start : ret_end + 1]

    g_curve = _compound_curve(g_slice)
    n_curve = _compound_curve(n_slice)
    b_curve = _compound_curve(b_slice)

    gross_ret = (g_curve[-1] - 1.0) * 100.0
    net_ret = (n_curve[-1] - 1.0) * 100.0
    bh_ret = (b_curve[-1] - 1.0) * 100.0
    drag_pp = net_ret - gross_ret

    gross_sharpe = _compute_sharpe(g_slice, ann_factor)
    net_sharpe = _compute_sharpe(n_slice, ann_factor)
    bh_sharpe = _compute_sharpe(b_slice, ann_factor)

    max_dd = _max_drawdown_pct(n_curve)
    gross_max_dd = _max_drawdown_pct(g_curve)
    bh_max_dd = _max_drawdown_pct(b_curve)

    n_rets = max(1, len(n_slice))
    ann_turnover = sum(t_slice) * (float(ann_factor) / float(n_rets))

    total_entries = sum(e_slice)
    total_exits = sum(x_slice)
    round_trips = (total_entries + total_exits + 1) // 2 if (total_entries + total_exits) > 0 else 0

    active_bars = sum(1 for w in w_slice if abs(w) > 1e-9)
    time_in_mkt = (active_bars / n_rets) * 100.0

    # Curve dates align with compounded equity (starting anchor + each return date)
    anchor_idx = max(0, ret_start - 1)
    curve_dates = tuple(dates[anchor_idx : ret_end + 1])

    vs_bh = net_ret - bh_ret
    return WindowMetrics(
        label=label,
        start_date=dates[window_start_bar],
        end_date=dates[window_end_bar],
        bars=window_end_bar - window_start_bar + 1,
        gross_return_pct=gross_ret,
        net_return_pct=net_ret,
        fill_cost_drag_pp=drag_pp,
        gross_sharpe=gross_sharpe,
        net_sharpe=net_sharpe,
        max_drawdown_pct=max_dd,
        gross_max_drawdown_pct=gross_max_dd,
        annualized_turnover=ann_turnover,
        round_trip_trades=round_trips,
        time_in_market_pct=time_in_mkt,
        benchmark_return_pct=bh_ret,
        benchmark_sharpe=bh_sharpe,
        benchmark_max_drawdown_pct=bh_max_dd,
        vs_benchmark_pp=vs_bh,
        beat_benchmark=net_ret > bh_ret,
        equity_curve=EquitySeries(
            dates=curve_dates,
            gross=tuple(g_curve),
            net=tuple(n_curve),
            benchmark=tuple(b_curve),
        ),
    )


def _compute_target_weights(
    spec: StrategySpec,
    market_data: MarketData,
) -> list[float]:
    bars = market_data.bars
    n = len(bars)
    ann = market_data.annualization_factor
    series_map = compute_indicator_series(spec, bars, annualization=ann)

    vol_series: list[float | None] | None = None
    if spec.sizing.type == "vol_target":
        closes = [b.close for b in bars]
        vol_series = compute_annualized_vol(closes, spec.sizing.vol_window, ann)

    target_weights: list[float] = [0.0] * n
    direction = 0.0

    for t in range(n):
        entry_sig = evaluate_rule(spec.entry, series_map, t)
        exit_sig = evaluate_rule(spec.exit, series_map, t) if spec.exit is not None else False
        short_entry_sig = (
            evaluate_rule(spec.short_entry, series_map, t) if spec.short_entry is not None else False
        )
        short_exit_sig = (
            evaluate_rule(spec.short_exit, series_map, t) if spec.short_exit is not None else False
        )

        if spec.position_mode == "long_only":
            if spec.exit is None:
                direction = 1.0 if entry_sig else 0.0
            else:
                if direction == 0.0:
                    if entry_sig and not exit_sig:
                        direction = 1.0
                elif direction > 0.0:
                    if exit_sig:
                        direction = 0.0
        else:
            if spec.exit is None and spec.short_exit is None:
                if entry_sig and not short_entry_sig:
                    direction = 1.0
                elif short_entry_sig and not entry_sig:
                    direction = -1.0
                else:
                    direction = 0.0
            else:
                if direction > 0.0 and exit_sig:
                    direction = 0.0
                elif direction < 0.0 and short_exit_sig:
                    direction = 0.0
                if direction == 0.0:
                    if entry_sig and not exit_sig:
                        direction = 1.0
                    elif short_entry_sig and not short_exit_sig:
                        direction = -1.0

        if direction == 0.0:
            target_weights[t] = 0.0
        elif spec.sizing.type == "vol_target" and vol_series is not None:
            v = vol_series[t]
            if v is None or v <= 1e-8:
                target_weights[t] = 0.0
            else:
                lev = min(spec.sizing.max_leverage, spec.sizing.target_vol / v)
                target_weights[t] = direction * lev
        else:
            target_weights[t] = direction * spec.sizing.weight

    return target_weights


def _determine_verdict(
    split_mode: str,
    is_m: WindowMetrics | None,
    oos_m: WindowMetrics | None,
) -> str:
    if split_mode == "full_sample_unvalidated" or oos_m is None:
        return "Full-Sample Unvalidated"

    # Never invested in OOS -> cannot pass OOS gate
    if oos_m.time_in_market_pct <= 0.0 and oos_m.round_trip_trades == 0:
        return "Rejected at OOS Gate"

    # Costs/fills flipped gross profit into zero or negative net return,
    # or erased >50% of gross gain while pushing net Sharpe below 0.4
    if oos_m.gross_return_pct > 0.0 and oos_m.net_return_pct <= 0.0:
        return "Bled Out on Fees"
    if (
        oos_m.gross_return_pct >= 2.0
        and oos_m.fill_cost_drag_pp < -0.5 * oos_m.gross_return_pct
        and oos_m.net_sharpe < 0.4
    ):
        return "Bled Out on Fees"

    # Hard zero or negative net return in OOS
    if oos_m.net_return_pct <= 0.0:
        return "Rejected at OOS Gate"

    is_sharpe = is_m.net_sharpe if is_m is not None else 0.0
    no_collapse = is_sharpe <= 0.0 or oos_m.net_sharpe >= 0.4 * is_sharpe

    # A strategy that trails Buy & Hold must NEVER read as PASS_VERDICT.
    # That verdict requires strictly beating Buy & Hold with strong OOS Sharpe
    # and without severe IS->OOS decay.
    if oos_m.net_return_pct > oos_m.benchmark_return_pct:
        if oos_m.net_sharpe >= 0.5 and no_collapse:
            return PASS_VERDICT
        if oos_m.net_sharpe >= 0.25 or is_sharpe >= 0.5:
            return "Regime-Dependent"
        return "Rejected at OOS Gate"

    # Positive-net strategy that trailed Buy & Hold:
    # Preserve "Regime-Dependent" for low-trade (<= 1 round-trip) or IS->OOS collapse cases,
    # and "Rejected at OOS Gate" when both IS and OOS Sharpe are weak.
    if oos_m.net_return_pct < oos_m.benchmark_return_pct:
        if oos_m.round_trip_trades >= 2 and oos_m.net_sharpe >= 0.25 and no_collapse:
            return "Trailed B&H"
        if oos_m.net_sharpe >= 0.25 or is_sharpe >= 0.5:
            return "Regime-Dependent"
        return "Rejected at OOS Gate"

    # Equal to Buy & Hold (0.0 pp alpha): did not beat B&H and did not trail B&H.
    if oos_m.net_sharpe >= 0.25 or is_sharpe >= 0.5:
        return "Regime-Dependent"

    return "Rejected at OOS Gate"


def _build_scorecard(
    spec: StrategySpec,
    symbol: str,
    split_mode: str,
    is_m: WindowMetrics | None,
    oos_m: WindowMetrics | None,
    full_m: WindowMetrics,
    verdict: str,
) -> Scorecard:
    p = oos_m if oos_m is not None else full_m
    win_tag = "OOS" if oos_m is not None else "Full-Sample"
    dd_diff = abs(p.benchmark_max_drawdown_pct) - abs(p.max_drawdown_pct)

    # 1. Bull / Pitch voice
    if p.beat_benchmark:
        pitch = (
            f"Delivered {p.net_return_pct:+.1f}% net ({p.vs_benchmark_pp:+.1f} pp vs {symbol} Buy & Hold) "
            f"over {win_tag} with a {p.net_sharpe:.2f} net Sharpe and {p.max_drawdown_pct:.1f}% max drawdown."
        )
    elif dd_diff > 3.0 and p.net_return_pct > 0:
        pitch = (
            f"Cut {win_tag} max drawdown by {dd_diff:.1f} pp ({p.max_drawdown_pct:.1f}% vs "
            f"{p.benchmark_max_drawdown_pct:.1f}% Buy & Hold) while staying invested {p.time_in_market_pct:.0f}% "
            f"of the time for {p.net_return_pct:+.1f}% net."
        )
    elif p.gross_return_pct > 0:
        pitch = (
            f"Rule '{spec.slug}' showed {p.gross_return_pct:+.1f}% gross return ({p.gross_sharpe:.2f} gross Sharpe) "
            f"in {win_tag}, signaling a directional structure worth testing with slower turnover or cleaner entries."
        )
    else:
        pitch = (
            f"Simple transparent rule ({spec.slug}) capped exposure to {p.time_in_market_pct:.0f}% of bars "
            f"and kept drawdown at {p.max_drawdown_pct:.1f}% vs {p.benchmark_max_drawdown_pct:.1f}% for Buy & Hold."
        )

    # 2. Quant Auditor voice
    if split_mode == "full_sample_unvalidated":
        auditor = (
            f"UNVALIDATED: full-sample run with no out-of-sample holdout. Fill+cost drag moved return "
            f"{p.fill_cost_drag_pp:+.1f} pp ({p.gross_return_pct:+.1f}% gross -> {p.net_return_pct:+.1f}% net) "
            f"across {p.round_trip_trades} round-trips ({p.annualized_turnover:.1f}x/yr turnover); "
            f"re-run with an OOS split before trusting any edge."
        )
    else:
        assert is_m is not None
        sharpe_delta = p.net_sharpe - is_m.net_sharpe
        bh_phrase = (
            f"beat {symbol} Buy & Hold by {p.vs_benchmark_pp:+.1f} pp"
            if p.beat_benchmark
            else f"trailed {symbol} Buy & Hold by {abs(p.vs_benchmark_pp):.1f} pp"
        )
        auditor = (
            f"Net Sharpe moved {sharpe_delta:+.2f} from IS ({is_m.net_sharpe:.2f}) to OOS ({p.net_sharpe:.2f}); "
            f"Bar T+1 open fills + friction created {p.fill_cost_drag_pp:+.1f} pp drag across "
            f"{p.round_trip_trades} OOS round-trips ({p.annualized_turnover:.1f}x/yr turnover) and {bh_phrase}."
        )

    # 3. Risk Manager voice
    if verdict == PASS_VERDICT:
        action = "Beat Buy & Hold in this window only — test other assets, windows & intraday depth next."
    elif verdict == "Trailed B&H":
        action = "Positive net return, but trailed passive Buy & Hold — refine entries or evaluate drawdown trade-off."
    elif verdict == "Bled Out on Fees":
        action = "Friction consumed the edge — lower turnover before re-testing."
    elif verdict == "Regime-Dependent":
        action = "Regime-dependent — test across assets & vol regimes before sizing."
    elif verdict == "Full-Sample Unvalidated":
        action = "No OOS holdout — re-run without --full-sample before trusting."
    else:
        action = "Failed OOS gate — archive as negative result rather than overfit."

    risk_manager = (
        f"Max DD {p.max_drawdown_pct:.1f}% (B&H {p.benchmark_max_drawdown_pct:.1f}%), "
        f"{p.time_in_market_pct:.0f}% invested; daily bars exclude borrow/funding/gaps. {action}"
    )

    return Scorecard(pitch=pitch, quant_auditor=auditor, risk_manager=risk_manager)


def _resolve_split_index(
    dates: list[str],
    config: ExecutionConfig,
) -> int | None:
    if config.full_sample:
        return None
    n = len(dates)
    if n < MIN_SPLIT_BARS * 2:
        raise BacktestError(
            f"Need at least {MIN_SPLIT_BARS * 2} daily bars for an IS/OOS split (got {n}). "
            "Use an earlier --start date or pass --full-sample."
        )
    if config.oos_start:
        oos_idx = -1
        for i, d in enumerate(dates):
            if d >= config.oos_start:
                oos_idx = i
                break
        if oos_idx < MIN_SPLIT_BARS:
            raise BacktestError(
                f"--oos-start {config.oos_start} leaves only {max(0, oos_idx)} in-sample bars "
                f"(minimum {MIN_SPLIT_BARS} required)."
            )
        if n - oos_idx < MIN_SPLIT_BARS:
            raise BacktestError(
                f"--oos-start {config.oos_start} leaves only {n - oos_idx} out-of-sample bars "
                f"(minimum {MIN_SPLIT_BARS} required)."
            )
        return oos_idx

    oos_idx = int(n * config.is_fraction)
    oos_idx = max(MIN_SPLIT_BARS, min(n - MIN_SPLIT_BARS, oos_idx))
    return oos_idx


def run_backtest(
    spec: StrategySpec,
    market_data: MarketData,
    config: ExecutionConfig | None = None,
) -> AuditResult:
    """Run deterministic Gross Illusion vs Net Realistic daily backtest."""
    cfg = config or ExecutionConfig()
    if cfg.slippage_bps < 0:
        raise BacktestError("slippage_bps must be >= 0.")
    fee_bps = market_data.default_fee_bps if cfg.fee_bps is None else cfg.fee_bps
    if fee_bps < 0:
        raise BacktestError("fee_bps must be >= 0.")

    bars = market_data.bars
    n = len(bars)
    if n < MIN_SPLIT_BARS:
        raise BacktestError(f"Insufficient bars ({n}) to run backtest.")

    dates = [b.date for b in bars]
    eval_start_date = cfg.eval_start or market_data.eval_start_date
    if eval_start_date is not None:
        eval_start_idx = -1
        for i, d in enumerate(dates):
            if d >= eval_start_date:
                eval_start_idx = i
                break
        if eval_start_idx < 0:
            raise BacktestError(
                f"No bars available on or after evaluation start date '{eval_start_date}' "
                f"(latest bar is '{dates[-1]}')."
            )
    else:
        eval_start_idx = 0

    eval_n = n - eval_start_idx
    if eval_n < MIN_SPLIT_BARS:
        raise BacktestError(
            f"Insufficient bars ({eval_n}) in evaluation window starting {dates[eval_start_idx]} to run backtest."
        )

    rel_oos_idx = _resolve_split_index(dates[eval_start_idx:], cfg)
    oos_idx = eval_start_idx + rel_oos_idx if rel_oos_idx is not None else None
    split_mode = "full_sample_unvalidated" if oos_idx is None else "is_oos"

    target_weights = _compute_target_weights(spec, market_data)
    cost_rate = (cfg.slippage_bps + fee_bps) / 10_000.0

    r_gross: list[float] = [0.0] * n
    r_net: list[float] = [0.0] * n
    r_bh: list[float] = [0.0] * n
    turnover: list[float] = [0.0] * n
    entries: list[int] = [0] * n
    exits: list[int] = [0] * n
    active_weights: list[float] = [0.0] * n

    w_held = 0.0
    for t in range(1, n):
        prev_close = bars[t - 1].close
        curr_open = bars[t].open
        curr_close = bars[t].close

        bh_ret = (curr_close / prev_close) - 1.0
        r_bh[t] = bh_ret

        # Signal decided strictly on Bar T-1 close (using data <= T-1)
        w_target = target_weights[t - 1]

        # Gross Illusion: filled instantaneously at Bar T-1 close with 0 friction
        r_gross[t] = w_target * bh_ret

        # Net Realistic: hold w_held overnight, trade to w_target at Bar T open with slippage + fee
        r_overnight = w_held * ((curr_open / prev_close) - 1.0)
        delta_w = abs(w_target - w_held)
        cost_frac = min(0.99, delta_w * cost_rate)
        r_intraday = w_target * ((curr_close / curr_open) - 1.0)

        r_net[t] = (1.0 + r_overnight) * (1.0 - cost_frac) * (1.0 + r_intraday) - 1.0

        # Track discrete entries & exits
        was_active = abs(w_held) > 1e-9
        is_active = abs(w_target) > 1e-9
        flipped = was_active and is_active and (w_held * w_target < 0.0)
        if (not was_active and is_active) or flipped:
            entries[t] = 1
        if (was_active and not is_active) or flipped:
            exits[t] = 1

        turnover[t] = delta_w
        active_weights[t] = w_target
        w_held = w_target

    ann = market_data.annualization_factor
    eval_ret_start = eval_start_idx + 1
    full_m = _build_window_metrics(
        label="FULL",
        dates=dates,
        r_gross=r_gross,
        r_net=r_net,
        r_bh=r_bh,
        turnover=turnover,
        entries=entries,
        exits=exits,
        active_weights=active_weights,
        ret_start=eval_ret_start,
        ret_end=n - 1,
        window_start_bar=eval_start_idx,
        window_end_bar=n - 1,
        ann_factor=ann,
    )

    is_m: WindowMetrics | None = None
    oos_m: WindowMetrics | None = None
    if oos_idx is not None:
        is_m = _build_window_metrics(
            label="IS",
            dates=dates,
            r_gross=r_gross,
            r_net=r_net,
            r_bh=r_bh,
            turnover=turnover,
            entries=entries,
            exits=exits,
            active_weights=active_weights,
            ret_start=eval_ret_start,
            ret_end=oos_idx - 1,
            window_start_bar=eval_start_idx,
            window_end_bar=oos_idx - 1,
            ann_factor=ann,
        )
        oos_m = _build_window_metrics(
            label="OOS",
            dates=dates,
            r_gross=r_gross,
            r_net=r_net,
            r_bh=r_bh,
            turnover=turnover,
            entries=entries,
            exits=exits,
            active_weights=active_weights,
            ret_start=oos_idx,
            ret_end=n - 1,
            window_start_bar=oos_idx,
            window_end_bar=n - 1,
            ann_factor=ann,
        )

    verdict = _determine_verdict(split_mode, is_m, oos_m)
    scorecard = _build_scorecard(spec, market_data.canonical_symbol, split_mode, is_m, oos_m, full_m, verdict)

    return AuditResult(
        spec=spec,
        symbol=market_data.symbol,
        canonical_symbol=market_data.canonical_symbol,
        asset_class=market_data.asset_class,
        data_source=market_data.source,
        split_mode=split_mode,
        slippage_bps=cfg.slippage_bps,
        fee_bps=fee_bps,
        is_metrics=is_m,
        oos_metrics=oos_m,
        full_metrics=full_m,
        verdict=verdict,
        scorecard=scorecard,
    )


def _make_benchmark_window(source_win: WindowMetrics) -> WindowMetrics:
    bh_curve = source_win.equity_curve.benchmark
    return WindowMetrics(
        label=source_win.label,
        start_date=source_win.start_date,
        end_date=source_win.end_date,
        bars=source_win.bars,
        gross_return_pct=source_win.benchmark_return_pct,
        net_return_pct=source_win.benchmark_return_pct,
        fill_cost_drag_pp=0.0,
        gross_sharpe=source_win.benchmark_sharpe,
        net_sharpe=source_win.benchmark_sharpe,
        max_drawdown_pct=source_win.benchmark_max_drawdown_pct,
        gross_max_drawdown_pct=source_win.benchmark_max_drawdown_pct,
        annualized_turnover=0.0,
        round_trip_trades=0,
        time_in_market_pct=100.0,
        benchmark_return_pct=source_win.benchmark_return_pct,
        benchmark_sharpe=source_win.benchmark_sharpe,
        benchmark_max_drawdown_pct=source_win.benchmark_max_drawdown_pct,
        vs_benchmark_pp=0.0,
        beat_benchmark=False,
        equity_curve=EquitySeries(
            dates=source_win.equity_curve.dates,
            gross=bh_curve,
            net=bh_curve,
            benchmark=bh_curve,
        ),
    )


def run_benchmark(
    specs: list[StrategySpec],
    market_data: MarketData,
    config: ExecutionConfig | None = None,
) -> BenchmarkResult:
    """Run all strategy specs on identical data/window alongside Buy & Hold baseline."""
    if not specs:
        raise BacktestError("At least one strategy spec is required for benchmark.")

    results = [run_backtest(spec, market_data, config) for spec in specs]
    first = results[0]

    rows: list[BenchmarkRow] = []
    for res in results:
        rows.append(
            BenchmarkRow(
                slug=res.spec.slug,
                name=res.spec.name,
                is_benchmark=False,
                primary=res.primary_metrics,
                is_metrics=res.is_metrics,
                full_metrics=res.full_metrics,
                verdict=res.verdict,
                result=res,
            )
        )

    bh_primary = _make_benchmark_window(first.primary_metrics)
    bh_is = _make_benchmark_window(first.is_metrics) if first.is_metrics else None
    bh_full = _make_benchmark_window(first.full_metrics)
    bh_row = BenchmarkRow(
        slug="buy-and-hold",
        name=f"{first.canonical_symbol} Buy & Hold",
        is_benchmark=True,
        primary=bh_primary,
        is_metrics=bh_is,
        full_metrics=bh_full,
        verdict="Benchmark",
        result=None,
    )

    return BenchmarkResult(
        symbol=first.symbol,
        canonical_symbol=first.canonical_symbol,
        asset_class=first.asset_class,
        data_source=first.data_source,
        split_mode=first.split_mode,
        slippage_bps=first.slippage_bps,
        fee_bps=first.fee_bps,
        rows=tuple(rows),
        benchmark_row=bh_row,
    )
