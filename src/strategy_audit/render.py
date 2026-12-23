"""Renderers for Terminal (rich), Markdown, JSON, and 1200x630 PNG Receipt Cards."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont
from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from strategy_audit import DISCLOSURE, PASS_VERDICT, RANDOM_PRICE_NOTE, RIVUS_LINKS
from strategy_audit.engine import AuditResult, BenchmarkResult, BenchmarkRow, WindowMetrics

# Rivus editorial dark charcoal palette (no gradients, no neon glows)
BG_HEX = "#111316"
SURFACE_HEX = "#181B20"
ELEVATED_HEX = "#1F242C"
BORDER_HEX = "#262B34"
INK_HEX = "#F3F6FA"
MUTED_HEX = "#9AA4B2"
DIM_HEX = "#6E7887"
ACCENT_HEX = "#4DB7E2"
GREEN_HEX = "#3FB950"
RED_HEX = "#E5534B"
AMBER_HEX = "#D29922"

CARD_WIDTH = 1200
CARD_HEIGHT = 630
PNG_FOOTER_URL = "rivus.global/playground · rivus.global/research"


def _fmt_pct(val: float, signed: bool = True) -> str:
    return f"{val:+.1f}%" if signed else f"{val:.1f}%"


def _fmt_pp(val: float) -> str:
    return f"{val:+.1f} pp"


def _fmt_sharpe(val: float) -> str:
    return f"{val:.2f}"


def _fmt_source_label(source: str) -> str:
    return "CSV" if source.lower() == "csv" else source.title()


def _verdict_color(verdict: str) -> str:
    v = verdict.lower()
    if v == PASS_VERDICT.lower():
        return GREEN_HEX
    if "rejected" in v or "bled out" in v:
        return RED_HEX
    if "trailed" in v or "regime" in v or "unvalidated" in v:
        return AMBER_HEX
    return ACCENT_HEX


def _verdict_rich_style(verdict: str) -> str:
    v = verdict.lower()
    if v == PASS_VERDICT.lower():
        return "bold green"
    if "rejected" in v or "bled out" in v:
        return "bold red"
    if "trailed" in v or "regime" in v or "unvalidated" in v:
        return "bold yellow"
    return "bold cyan"


# --- JSON Renderers ---


def render_run_json(result: AuditResult) -> str:
    return json.dumps(result.to_dict(), indent=2)


def render_benchmark_json(result: BenchmarkResult) -> str:
    return json.dumps(result.to_dict(), indent=2)


# --- Markdown Renderers ---


def render_run_markdown(result: AuditResult) -> str:
    p = result.primary_metrics
    win_label = "OOS" if result.oos_metrics is not None else "Full Sample (Unvalidated)"
    lines = [
        f"## Strategy Audit Receipt: {result.spec.name} (`{result.spec.slug}`)",
        "",
        f"**Symbol:** `{result.canonical_symbol}` ({_fmt_source_label(result.data_source)} daily)  ",
        f"**Verdict:** **{result.verdict}**  ",
        f"**Window:** {win_label} (`{p.start_date}` to `{p.end_date}`, {p.bars} bars)",
        "",
        "### Gross Illusion vs. Net Realistic",
        "",
        "| Metric | Gross Illusion (Bar T Close, 0 bps) | Net Realistic (Bar T+1 Open + Friction) | Buy & Hold (Same Window) |",
        "| --- | ---: | ---: | ---: |",
        f"| Total Return | {_fmt_pct(p.gross_return_pct)} | **{_fmt_pct(p.net_return_pct)}** | {_fmt_pct(p.benchmark_return_pct)} |",
        f"| Fill + Cost Drag | — | {_fmt_pp(p.fill_cost_drag_pp)} | — |",
        f"| Annualized Sharpe | {_fmt_sharpe(p.gross_sharpe)} | **{_fmt_sharpe(p.net_sharpe)}** | {_fmt_sharpe(p.benchmark_sharpe)} |",
        f"| Max Drawdown | {_fmt_pct(p.gross_max_drawdown_pct, signed=False)} | {_fmt_pct(p.max_drawdown_pct, signed=False)} | {_fmt_pct(p.benchmark_max_drawdown_pct, signed=False)} |",
        f"| Net vs. Buy & Hold | — | **{_fmt_pp(p.vs_benchmark_pp)}** | 0.0 pp |",
        f"| Round-Trips / Turnover | — | {p.round_trip_trades} trades ({p.annualized_turnover:.1f}x/yr) | 0 trades |",
        f"| Time in Market | — | {p.time_in_market_pct:.1f}% | 100.0% |",
    ]

    if result.is_metrics is not None and result.oos_metrics is not None:
        is_m = result.is_metrics
        oos_m = result.oos_metrics
        lines.extend(
            [
                "",
                "### In-Sample vs. Out-of-Sample Split",
                "",
                "| Split | Window | Gross Ret | Net Ret | Drag | Net Sharpe | Max DD | vs B&H |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
                f"| In-Sample (IS) | `{is_m.start_date}`..`{is_m.end_date}` | {_fmt_pct(is_m.gross_return_pct)} | {_fmt_pct(is_m.net_return_pct)} | {_fmt_pp(is_m.fill_cost_drag_pp)} | {_fmt_sharpe(is_m.net_sharpe)} | {_fmt_pct(is_m.max_drawdown_pct, signed=False)} | {_fmt_pp(is_m.vs_benchmark_pp)} |",
                f"| Out-of-Sample (OOS) | `{oos_m.start_date}`..`{oos_m.end_date}` | {_fmt_pct(oos_m.gross_return_pct)} | {_fmt_pct(oos_m.net_return_pct)} | {_fmt_pp(oos_m.fill_cost_drag_pp)} | {_fmt_sharpe(oos_m.net_sharpe)} | {_fmt_pct(oos_m.max_drawdown_pct, signed=False)} | {_fmt_pp(oos_m.vs_benchmark_pp)} |",
            ]
        )

    lines.extend(
        [
            "",
            "### 3-Voice Scorecard",
            "",
            f"- **Bull / Pitch:** {result.scorecard.pitch}",
            f"- **Quant Auditor:** {result.scorecard.quant_auditor}",
            f"- **Risk Manager:** {result.scorecard.risk_manager}",
            "",
            f"> **{DISCLOSURE}**  ",
            f"> {result.execution_summary}  ",
            f"> Live Backtest Playground ($0 Free tier, 5 daily backtests/mo, no CC): {RIVUS_LINKS['playground']}  ",
            f"> Research teardowns: {RIVUS_LINKS['research_hub']} | Cloud & hosted MCP (Basic $39/mo+): {RIVUS_LINKS['app']} · `{RIVUS_LINKS['mcp_endpoint']}`",
        ]
    )
    return "\n".join(lines)


def render_benchmark_markdown(result: BenchmarkResult) -> str:
    first = result.rows[0].primary
    win_label = "OOS" if result.split_mode == "is_oos" else "Full Sample (Unvalidated)"
    lines = [
        f"## Strategy Audit Benchmark: {result.canonical_symbol} ({win_label})",
        "",
        f"**Window:** `{first.start_date}` to `{first.end_date}` ({first.bars} bars, {_fmt_source_label(result.data_source)} daily)",
        "",
        "| Strategy | Gross Ret | Net Ret | Fill+Cost Drag | Net Sharpe | Max DD | Trades | vs B&H | Verdict |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    all_rows = list(result.rows) + [result.benchmark_row]
    for row in all_rows:
        m = row.primary
        name_cell = f"**{row.name}**" if row.is_benchmark else f"`{row.slug}` — {row.name}"
        drag_cell = "—" if row.is_benchmark else _fmt_pp(m.fill_cost_drag_pp)
        vs_cell = "—" if row.is_benchmark else _fmt_pp(m.vs_benchmark_pp)
        trades_cell = "—" if row.is_benchmark else str(m.round_trip_trades)
        lines.append(
            f"| {name_cell} | {_fmt_pct(m.gross_return_pct)} | {_fmt_pct(m.net_return_pct)} | "
            f"{drag_cell} | {_fmt_sharpe(m.net_sharpe)} | {_fmt_pct(m.max_drawdown_pct, signed=False)} | "
            f"{trades_cell} | {vs_cell} | **{row.verdict}** |"
        )

    lines.extend(
        [
            "",
            RANDOM_PRICE_NOTE,
            "",
            f"> **{DISCLOSURE}**  ",
            f"> {result.execution_summary}  ",
            f"> Live Backtest Playground ($0 Free tier, 5 daily backtests/mo, no CC): {RIVUS_LINKS['playground']}  ",
            f"> Research teardowns: {RIVUS_LINKS['research_hub']} | Cloud & hosted MCP (Basic $39/mo+): {RIVUS_LINKS['app']} · `{RIVUS_LINKS['mcp_endpoint']}`",
        ]
    )
    return "\n".join(lines)


# --- Terminal (Rich) Renderers ---


def render_run_terminal(result: AuditResult, console: Console | None = None) -> None:
    con = console or Console()
    p = result.primary_metrics
    win_tag = "OOS" if result.oos_metrics is not None else "FULL SAMPLE (UNVALIDATED)"

    header = Text()
    header.append("RIVUS · STRATEGY AUDIT\n", style="bold cyan")
    header.append(f"{result.spec.name} ", style="bold white")
    header.append(f"({result.spec.slug})  ", style="dim")
    header.append(f"[{result.canonical_symbol} · {result.data_source.upper()}]  ", style="cyan")
    header.append(f"Verdict: {result.verdict}", style=_verdict_rich_style(result.verdict))

    con.print(Panel(header, border_style="bright_black", box=box.ROUNDED))

    tbl = Table(
        title=f"{win_tag} Receipt ({p.start_date} to {p.end_date}, {p.bars} bars)",
        box=box.SIMPLE_HEAVY,
        show_header=True,
        header_style="bold cyan",
    )
    tbl.add_column("Metric", style="white")
    tbl.add_column("Gross Illusion", justify="right", style="dim")
    tbl.add_column("Net Realistic", justify="right", style="bold")
    tbl.add_column("Buy & Hold", justify="right", style="dim")

    net_style = "green" if p.net_return_pct >= 0 else "red"
    drag_style = "red" if p.fill_cost_drag_pp < 0 else "green"
    vs_style = "green" if p.vs_benchmark_pp >= 0 else "red"

    tbl.add_row(
        "Total Return",
        _fmt_pct(p.gross_return_pct),
        f"[{net_style}]{_fmt_pct(p.net_return_pct)}[/{net_style}]",
        _fmt_pct(p.benchmark_return_pct),
    )
    tbl.add_row(
        "Fill + Cost Drag",
        "—",
        f"[{drag_style}]{_fmt_pp(p.fill_cost_drag_pp)}[/{drag_style}]",
        "—",
    )
    tbl.add_row(
        "Annualized Sharpe",
        _fmt_sharpe(p.gross_sharpe),
        _fmt_sharpe(p.net_sharpe),
        _fmt_sharpe(p.benchmark_sharpe),
    )
    tbl.add_row(
        "Max Drawdown",
        _fmt_pct(p.gross_max_drawdown_pct, signed=False),
        _fmt_pct(p.max_drawdown_pct, signed=False),
        _fmt_pct(p.benchmark_max_drawdown_pct, signed=False),
    )
    tbl.add_row(
        "Net vs. Buy & Hold",
        "—",
        f"[{vs_style}]{_fmt_pp(p.vs_benchmark_pp)}[/{vs_style}]",
        "0.0 pp",
    )
    tbl.add_row(
        "Round-Trips / Turnover",
        "—",
        f"{p.round_trip_trades} ({p.annualized_turnover:.1f}x/yr)",
        "0",
    )
    tbl.add_row(
        "Time in Market",
        "—",
        f"{p.time_in_market_pct:.1f}%",
        "100.0%",
    )
    con.print(tbl)

    if result.is_metrics is not None and result.oos_metrics is not None:
        split_tbl = Table(box=box.SIMPLE, header_style="bold dim")
        split_tbl.add_column("Split")
        split_tbl.add_column("Dates")
        split_tbl.add_column("Gross", justify="right")
        split_tbl.add_column("Net", justify="right")
        split_tbl.add_column("Drag", justify="right")
        split_tbl.add_column("Net Sharpe", justify="right")
        split_tbl.add_column("Max DD", justify="right")
        split_tbl.add_column("vs B&H", justify="right")
        for m in (result.is_metrics, result.oos_metrics):
            split_tbl.add_row(
                m.label,
                f"{m.start_date}..{m.end_date}",
                _fmt_pct(m.gross_return_pct),
                _fmt_pct(m.net_return_pct),
                _fmt_pp(m.fill_cost_drag_pp),
                _fmt_sharpe(m.net_sharpe),
                _fmt_pct(m.max_drawdown_pct, signed=False),
                _fmt_pp(m.vs_benchmark_pp),
            )
        con.print(split_tbl)

    sc = Text()
    sc.append("BULL / PITCH   ", style="bold green")
    sc.append(result.scorecard.pitch + "\n")
    sc.append("QUANT AUDITOR  ", style="bold cyan")
    sc.append(result.scorecard.quant_auditor + "\n")
    sc.append("RISK MANAGER   ", style="bold yellow")
    sc.append(result.scorecard.risk_manager)
    con.print(Panel(sc, title="3-Voice Scorecard", border_style="bright_black", box=box.ROUNDED))

    con.print(f"[dim]{result.execution_summary}[/dim]")
    con.print(f"[bold dim]{DISCLOSURE}[/bold dim]")
    con.print(
        f"[cyan]Live Backtest Playground ($0 Free tier, 5 daily backtests/mo, no CC):[/cyan] {RIVUS_LINKS['playground']}  "
        f"[dim]|[/dim]  [cyan]Research:[/cyan] {RIVUS_LINKS['research_hub']}"
    )
    con.print(
        f"[dim]Full multi-year depth, hosted MCP & paper trading (Basic $39/mo+): "
        f"{RIVUS_LINKS['app']} · {RIVUS_LINKS['mcp_endpoint']}[/dim]"
    )


def render_benchmark_terminal(result: BenchmarkResult, console: Console | None = None) -> None:
    con = console or Console()
    first = result.rows[0].primary
    win_tag = "OOS" if result.split_mode == "is_oos" else "FULL SAMPLE (UNVALIDATED)"

    tbl = Table(
        title=f"RIVUS · STRATEGY AUDIT BENCHMARK — {result.canonical_symbol} ({win_tag}: {first.start_date}..{first.end_date})",
        box=box.SIMPLE_HEAVY,
        header_style="bold cyan",
        pad_edge=False,
        padding=(0, 1),
    )
    tbl.add_column("Strategy", style="white")
    tbl.add_column("Gross", justify="right", style="dim", no_wrap=True)
    tbl.add_column("Net", justify="right", no_wrap=True)
    tbl.add_column("Drag", justify="right", no_wrap=True)
    tbl.add_column("Sharpe", justify="right", no_wrap=True)
    tbl.add_column("Max DD", justify="right", no_wrap=True)
    tbl.add_column("Tr", justify="right", no_wrap=True)
    tbl.add_column("vs B&H", justify="right", no_wrap=True)
    tbl.add_column("Verdict")

    for row in list(result.rows) + [result.benchmark_row]:
        m = row.primary
        net_s = "green" if m.net_return_pct >= 0 else "red"
        drag_s = "red" if m.fill_cost_drag_pp < 0 else "green"
        vs_s = "green" if m.vs_benchmark_pp >= 0 else "red"
        v_s = _verdict_rich_style(row.verdict)

        label = f"[bold cyan]{row.name}[/bold cyan]" if row.is_benchmark else f"[bold]{row.slug}[/bold]"
        tbl.add_row(
            label,
            _fmt_pct(m.gross_return_pct),
            f"[{net_s}]{_fmt_pct(m.net_return_pct)}[/{net_s}]",
            "—" if row.is_benchmark else f"[{drag_s}]{_fmt_pp(m.fill_cost_drag_pp)}[/{drag_s}]",
            _fmt_sharpe(m.net_sharpe),
            _fmt_pct(m.max_drawdown_pct, signed=False),
            "—" if row.is_benchmark else str(m.round_trip_trades),
            "—" if row.is_benchmark else f"[{vs_s}]{_fmt_pp(m.vs_benchmark_pp)}[/{vs_s}]",
            f"[{v_s}]{row.verdict}[/{v_s}]",
        )

    con.print(tbl)
    con.print(RANDOM_PRICE_NOTE)
    con.print(f"[dim]{result.execution_summary}[/dim]")
    con.print(f"[bold dim]{DISCLOSURE}[/bold dim]")
    con.print(
        f"[cyan]Live Backtest Playground ($0 Free tier, 5 daily backtests/mo, no CC):[/cyan] {RIVUS_LINKS['playground']}  "
        f"[dim]|[/dim]  [cyan]Research:[/cyan] {RIVUS_LINKS['research_hub']}"
    )
    con.print(
        f"[dim]Full multi-year depth, hosted MCP & paper trading (Basic $39/mo+): "
        f"{RIVUS_LINKS['app']} · {RIVUS_LINKS['mcp_endpoint']}[/dim]"
    )


# --- PNG Receipt Card Renderer (1200x630, crisp editorial dark theme) ---


class _FontKit:
    """Clean sans + mono font loader across macOS, Linux CI, and Pillow fallback."""

    _SANS_REGULAR = (
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    )
    _SANS_BOLD = (
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    )
    _MONO_REGULAR = (
        "/System/Library/Fonts/Menlo.ttc",
        "/System/Library/Fonts/Supplemental/Andale Mono.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    )
    _MONO_BOLD = (
        "/System/Library/Fonts/Menlo.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    )

    def __init__(self) -> None:
        self._cache: dict[tuple[str, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}

    def _load(self, candidates: tuple[str, ...], size: int, ttc_index: int = 0) -> Any:
        for path in candidates:
            p = Path(path)
            if p.is_file():
                try:
                    if p.suffix.lower() == ".ttc":
                        return ImageFont.truetype(str(p), size=size, index=ttc_index)
                    return ImageFont.truetype(str(p), size=size)
                except OSError:
                    continue
        try:
            return ImageFont.load_default(size=size)
        except TypeError:
            return ImageFont.load_default()

    def sans(self, size: int, bold: bool = False) -> Any:
        key = ("sb" if bold else "sr", size)
        if key not in self._cache:
            self._cache[key] = self._load(self._SANS_BOLD if bold else self._SANS_REGULAR, size)
        return self._cache[key]

    def mono(self, size: int, bold: bool = False) -> Any:
        key = ("mb" if bold else "mr", size)
        if key not in self._cache:
            # Menlo.ttc index 1 is Menlo Bold; index 0 is Menlo Regular
            idx = 1 if bold else 0
            self._cache[key] = self._load(self._MONO_BOLD if bold else self._MONO_REGULAR, size, ttc_index=idx)
        return self._cache[key]


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: Any) -> int:
    bbox = draw.textbbox((0, 0), text, font=font)
    return int(bbox[2] - bbox[0])


def _text_height(draw: ImageDraw.ImageDraw, text: str, font: Any) -> int:
    bbox = draw.textbbox((0, 0), text, font=font)
    return int(bbox[3] - bbox[1])


def _fit_text(draw: ImageDraw.ImageDraw, text: str, font: Any, max_width: int) -> str:
    if _text_width(draw, text, font) <= max_width:
        return text
    ellipsis = "..."
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _text_width(draw, text[:mid].rstrip() + ellipsis, font) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + ellipsis if lo > 0 else ellipsis


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: Any, max_width: int, max_lines: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if _text_width(draw, trial, font) <= max_width:
            cur = trial
        else:
            if cur:
                lines.append(cur)
                if len(lines) == max_lines:
                    lines[-1] = _fit_text(draw, lines[-1] + " " + w, font, max_width)
                    return lines
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = _fit_text(draw, lines[-1], font, max_width)
    return lines


def _draw_pill(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    font: Any,
    fg: str,
    bg: str,
    border: str,
    pad_x: int = 12,
    pad_y: int = 5,
    align_right: bool = False,
) -> tuple[int, int, int, int]:
    tw = _text_width(draw, text, font)
    th = _text_height(draw, "Ag", font)
    w = tw + pad_x * 2
    h = th + pad_y * 2
    x0 = x - w if align_right else x
    y0 = y
    draw.rounded_rectangle([x0, y0, x0 + w, y0 + h], radius=5, fill=bg, outline=border, width=1)
    draw.text((x0 + pad_x, y0 + pad_y - 1), text, font=font, fill=fg)
    return (x0, y0, x0 + w, y0 + h)


def _draw_dashed_polyline(
    draw: ImageDraw.ImageDraw,
    pts: list[tuple[float, float]],
    color: str,
    width: int = 2,
    dash_len: float = 7.0,
    gap_len: float = 5.0,
) -> None:
    if len(pts) < 2:
        return
    draw_on = True
    rem = dash_len
    for i in range(len(pts) - 1):
        x0, y0 = pts[i]
        x1, y1 = pts[i + 1]
        seg_len = math.hypot(x1 - x0, y1 - y0)
        if seg_len < 1e-6:
            continue
        dx = (x1 - x0) / seg_len
        dy = (y1 - y0) / seg_len
        pos = 0.0
        while pos < seg_len:
            step = min(rem, seg_len - pos)
            if draw_on:
                sx, sy = x0 + dx * pos, y0 + dy * pos
                ex, ey = x0 + dx * (pos + step), y0 + dy * (pos + step)
                draw.line([(sx, sy), (ex, ey)], fill=color, width=width)
            pos += step
            rem -= step
            if rem <= 1e-6:
                draw_on = not draw_on
                rem = dash_len if draw_on else gap_len


def _draw_footer(
    draw: ImageDraw.ImageDraw,
    fonts: _FontKit,
    execution_summary: str,
) -> None:
    y_line = CARD_HEIGHT - 56
    draw.line([(32, y_line), (CARD_WIDTH - 32, y_line)], fill=BORDER_HEX, width=1)

    param_font = fonts.mono(11)
    disc_font = fonts.sans(12, bold=True)
    url_font = fonts.mono(12, bold=True)

    params_text = _fit_text(draw, execution_summary, param_font, CARD_WIDTH - 64)
    draw.text((32, y_line + 10), params_text, font=param_font, fill=MUTED_HEX)

    draw.text((32, y_line + 29), DISCLOSURE, font=disc_font, fill=DIM_HEX)
    url_str = PNG_FOOTER_URL
    uw = _text_width(draw, url_str, url_font)
    draw.text((CARD_WIDTH - 32 - uw, y_line + 29), url_str, font=url_font, fill=ACCENT_HEX)


def _draw_equity_chart(
    draw: ImageDraw.ImageDraw,
    fonts: _FontKit,
    box_rect: tuple[int, int, int, int],
    metrics: WindowMetrics,
    symbol: str,
) -> None:
    x0, y0, x1, y1 = box_rect
    draw.rounded_rectangle([x0, y0, x1, y1], radius=8, fill=SURFACE_HEX, outline=BORDER_HEX, width=1)

    # Chart header + legend
    title_font = fonts.sans(13, bold=True)
    leg_font = fonts.sans(11)
    axis_font = fonts.mono(10)

    win_title = "OOS EQUITY CURVE (REBASED TO 0%)" if metrics.label == "OOS" else "FULL-SAMPLE EQUITY CURVE (REBASED TO 0%)"
    draw.text((x0 + 16, y0 + 13), win_title, font=title_font, fill=INK_HEX)

    # Legend on top right
    legend_items = [
        ("Net Realistic", ACCENT_HEX, False),
        ("Gross Illusion", MUTED_HEX, True),
        (f"{symbol} B&H", DIM_HEX, False),
    ]
    lx = x1 - 16
    ly = y0 + 16
    for label, color, dashed in reversed(legend_items):
        lw = _text_width(draw, label, leg_font)
        lx -= lw
        draw.text((lx, ly - 3), label, font=leg_font, fill=MUTED_HEX)
        lx -= 20
        if dashed:
            draw.line([(lx, ly + 4), (lx + 6, ly + 4)], fill=color, width=2)
            draw.line([(lx + 9, ly + 4), (lx + 15, ly + 4)], fill=color, width=2)
        else:
            draw.line([(lx, ly + 4), (lx + 15, ly + 4)], fill=color, width=2)
        lx -= 14

    # Plot area
    px0 = x0 + 62
    py0 = y0 + 44
    px1 = x1 - 18
    py1 = y1 - 30

    curve = metrics.equity_curve
    gross_pct = [(v - 1.0) * 100.0 for v in curve.gross]
    net_pct = [(v - 1.0) * 100.0 for v in curve.net]
    bh_pct = [(v - 1.0) * 100.0 for v in curve.benchmark]

    all_vals = gross_pct + net_pct + bh_pct + [0.0]
    lo = min(all_vals)
    hi = max(all_vals)
    span = hi - lo
    if span < 5.0:
        pad = 2.5
    else:
        pad = span * 0.10
    y_min = lo - pad
    y_max = hi + pad
    if abs(y_max - y_min) < 1e-6:
        y_min, y_max = -5.0, 5.0

    def map_y(val: float) -> float:
        frac = (val - y_min) / (y_max - y_min)
        return py1 - frac * (py1 - py0)

    # Horizontal gridlines (5 ticks)
    for k in range(5):
        v = y_min + (y_max - y_min) * (k / 4.0)
        yy = map_y(v)
        draw.line([(px0, yy), (px1, yy)], fill=BORDER_HEX, width=1)
        lbl = f"{v:+.0f}%"
        lw = _text_width(draw, lbl, axis_font)
        draw.text((px0 - lw - 8, yy - 6), lbl, font=axis_font, fill=DIM_HEX)

    # Zero baseline emphasis
    if y_min < 0.0 < y_max:
        zy = map_y(0.0)
        draw.line([(px0, zy), (px1, zy)], fill="#353C48", width=1)

    n_pts = len(net_pct)
    if n_pts >= 2:
        # Downsample cleanly if > 320 points for crisp rendering
        step = max(1, n_pts // 320)
        indices = list(range(0, n_pts, step))
        if indices[-1] != n_pts - 1:
            indices.append(n_pts - 1)

        def to_pts(vals: list[float]) -> list[tuple[float, float]]:
            out: list[tuple[float, float]] = []
            denom = max(1, n_pts - 1)
            for idx in indices:
                xx = px0 + (idx / denom) * (px1 - px0)
                yy = map_y(vals[idx])
                out.append((xx, yy))
            return out

        bh_pts = to_pts(bh_pct)
        gross_pts = to_pts(gross_pct)
        net_pts = to_pts(net_pct)

        draw.line(bh_pts, fill=DIM_HEX, width=2)
        _draw_dashed_polyline(draw, gross_pts, color=MUTED_HEX, width=2, dash_len=6.0, gap_len=4.0)
        draw.line(net_pts, fill=ACCENT_HEX, width=3)

        # End dots
        for pts, col in ((bh_pts, DIM_HEX), (net_pts, ACCENT_HEX)):
            ex, ey = pts[-1]
            draw.ellipse([ex - 3.5, ey - 3.5, ex + 3.5, ey + 3.5], fill=col)

    # X-axis dates (start, mid, end)
    dates = curve.dates
    if dates:
        d_start = dates[0]
        d_mid = dates[len(dates) // 2]
        d_end = dates[-1]
        draw.text((px0, py1 + 8), d_start, font=axis_font, fill=DIM_HEX)
        mw = _text_width(draw, d_mid, axis_font)
        draw.text(((px0 + px1) / 2 - mw / 2, py1 + 8), d_mid, font=axis_font, fill=DIM_HEX)
        ew = _text_width(draw, d_end, axis_font)
        draw.text((px1 - ew, py1 + 8), d_end, font=axis_font, fill=DIM_HEX)


def render_run_card(result: AuditResult, output_path: str | Path) -> Path:
    """Render a crisp 1200x630 single-strategy PNG Receipt Card."""
    fonts = _FontKit()
    img = Image.new("RGB", (CARD_WIDTH, CARD_HEIGHT), BG_HEX)
    draw = ImageDraw.Draw(img)

    p = result.primary_metrics
    win_tag = "OOS" if result.oos_metrics is not None else "FULL"

    # Outer 1px frame
    draw.rectangle([0, 0, CARD_WIDTH - 1, CARD_HEIGHT - 1], outline=BORDER_HEX, width=1)

    # --- Header (y: 22..96) ---
    draw.text((32, 22), "RIVUS · STRATEGY AUDIT", font=fonts.mono(12, bold=True), fill=ACCENT_HEX)

    verdict_col = _verdict_color(result.verdict)
    v_box = _draw_pill(
        draw,
        x=CARD_WIDTH - 32,
        y=24,
        text=result.verdict.upper(),
        font=fonts.mono(13, bold=True),
        fg=verdict_col,
        bg=SURFACE_HEX,
        border=verdict_col,
        pad_x=14,
        pad_y=7,
        align_right=True,
    )

    sym_pill_text = f"{result.canonical_symbol} · {result.data_source.upper()} DAILY"
    _draw_pill(
        draw,
        x=v_box[0] - 10,
        y=24,
        text=sym_pill_text,
        font=fonts.mono(12),
        fg=MUTED_HEX,
        bg=SURFACE_HEX,
        border=BORDER_HEX,
        pad_x=12,
        pad_y=8,
        align_right=True,
    )

    title_max_w = v_box[0] - 260
    title_str = _fit_text(draw, result.spec.name, fonts.sans(26, bold=True), max(380, title_max_w))
    draw.text((32, 44), title_str, font=fonts.sans(26, bold=True), fill=INK_HEX)

    sub_str = _fit_text(
        draw,
        f"{result.spec.slug}  ·  {result.spec.description}",
        fonts.sans(13),
        CARD_WIDTH - 64,
    )
    draw.text((32, 78), sub_str, font=fonts.sans(13), fill=MUTED_HEX)

    # --- KPI Strip (y: 108..198) ---
    kpi_y0, kpi_y1 = 108, 198
    gap = 14
    card_w = (CARD_WIDTH - 64 - gap * 3) // 4

    net_col = GREEN_HEX if p.net_return_pct >= 0 else RED_HEX
    drag_col = RED_HEX if p.fill_cost_drag_pp < 0 else GREEN_HEX
    vs_col = GREEN_HEX if p.vs_benchmark_pp >= 0 else RED_HEX

    is_sh_str = f"IS: {_fmt_sharpe(result.is_metrics.net_sharpe)}" if result.is_metrics else "No OOS Split"
    kpis = [
        (
            f"{win_tag} NET RETURN",
            _fmt_pct(p.net_return_pct),
            net_col,
            f"vs {result.canonical_symbol} B&H: {_fmt_pp(p.vs_benchmark_pp)}",
            vs_col,
        ),
        (
            f"{win_tag} GROSS ILLUSION",
            _fmt_pct(p.gross_return_pct),
            INK_HEX,
            f"Fill+Cost Drag: {_fmt_pp(p.fill_cost_drag_pp)}",
            drag_col,
        ),
        (
            f"{win_tag} NET SHARPE",
            _fmt_sharpe(p.net_sharpe),
            ACCENT_HEX,
            f"Gross: {_fmt_sharpe(p.gross_sharpe)}  |  {is_sh_str}",
            MUTED_HEX,
        ),
        (
            f"{win_tag} MAX DRAWDOWN",
            _fmt_pct(p.max_drawdown_pct, signed=False),
            INK_HEX,
            f"B&H DD: {_fmt_pct(p.benchmark_max_drawdown_pct, signed=False)}  |  "
            f"{'1 trade' if p.round_trip_trades == 1 else f'{p.round_trip_trades} trades'}",
            MUTED_HEX,
        ),
    ]

    for idx, (lbl, val, val_col, sub, sub_col) in enumerate(kpis):
        kx0 = 32 + idx * (card_w + gap)
        kx1 = kx0 + card_w
        draw.rounded_rectangle([kx0, kpi_y0, kx1, kpi_y1], radius=8, fill=SURFACE_HEX, outline=BORDER_HEX, width=1)
        draw.text((kx0 + 16, kpi_y0 + 12), lbl, font=fonts.mono(11, bold=True), fill=MUTED_HEX)
        draw.text((kx0 + 16, kpi_y0 + 31), val, font=fonts.mono(28, bold=True), fill=val_col)
        sub_fit = _fit_text(draw, sub, fonts.sans(12), card_w - 32)
        draw.text((kx0 + 16, kpi_y0 + 69), sub_fit, font=fonts.sans(12), fill=sub_col)

    # --- Middle Body (y: 212..560) ---
    body_y0, body_y1 = 212, 560
    chart_x0, chart_x1 = 32, 742
    _draw_equity_chart(draw, fonts, (chart_x0, body_y0, chart_x1, body_y1), p, result.canonical_symbol)

    # Right panel: IS vs OOS mini-table + 3-Voice Scorecard
    rx0, rx1 = 758, CARD_WIDTH - 32
    draw.rounded_rectangle([rx0, body_y0, rx1, body_y1], radius=8, fill=SURFACE_HEX, outline=BORDER_HEX, width=1)

    # Top block: IS vs OOS Audit Summary
    draw.text((rx0 + 16, body_y0 + 13), "IS VS. OOS AUDIT", font=fonts.sans(13, bold=True), fill=INK_HEX)

    cols_x = [rx0 + 16, rx0 + 96, rx0 + 178, rx0 + 258, rx0 + 332]
    hdr_y = body_y0 + 38
    hdr_font = fonts.mono(10, bold=True)
    row_font = fonts.mono(11)

    for cx, hlabel in zip(cols_x, ["SPLIT", "NET RET", "DRAG", "SHARPE", "MAX DD"]):
        draw.text((cx, hdr_y), hlabel, font=hdr_font, fill=DIM_HEX)
    draw.line([(rx0 + 16, hdr_y + 16), (rx1 - 16, hdr_y + 16)], fill=BORDER_HEX, width=1)

    split_rows: list[tuple[str, WindowMetrics]] = []
    if result.is_metrics is not None and result.oos_metrics is not None:
        split_rows = [("IS", result.is_metrics), ("OOS", result.oos_metrics)]
    else:
        split_rows = [("FULL", result.full_metrics)]

    ry = hdr_y + 23
    for s_lbl, sm in split_rows:
        draw.text((cols_x[0], ry), s_lbl, font=fonts.mono(11, bold=True), fill=ACCENT_HEX if s_lbl == "OOS" else MUTED_HEX)
        draw.text((cols_x[1], ry), _fmt_pct(sm.net_return_pct), font=row_font, fill=GREEN_HEX if sm.net_return_pct >= 0 else RED_HEX)
        draw.text((cols_x[2], ry), _fmt_pp(sm.fill_cost_drag_pp), font=row_font, fill=RED_HEX if sm.fill_cost_drag_pp < 0 else GREEN_HEX)
        draw.text((cols_x[3], ry), _fmt_sharpe(sm.net_sharpe), font=row_font, fill=INK_HEX)
        draw.text((cols_x[4], ry), _fmt_pct(sm.max_drawdown_pct, signed=False), font=row_font, fill=MUTED_HEX)
        ry += 24

    # Turnover / Exposure compact line
    meta_y = ry + 4
    meta_line = f"Turnover: {p.annualized_turnover:.1f}x/yr  ·  In Market: {p.time_in_market_pct:.0f}%  ·  B&H: {_fmt_pct(p.benchmark_return_pct)}"
    draw.text((rx0 + 16, meta_y), _fit_text(draw, meta_line, fonts.mono(10), rx1 - rx0 - 32), font=fonts.mono(10), fill=MUTED_HEX)

    # Divider before 3-Voice Scorecard
    div_y = meta_y + 22
    draw.line([(rx0 + 16, div_y), (rx1 - 16, div_y)], fill=BORDER_HEX, width=1)
    draw.text((rx0 + 16, div_y + 10), "3-VOICE SCORECARD", font=fonts.sans(12, bold=True), fill=INK_HEX)

    voices = [
        ("BULL", GREEN_HEX, result.scorecard.pitch),
        ("AUDITOR", ACCENT_HEX, result.scorecard.quant_auditor),
        ("RISK", AMBER_HEX, result.scorecard.risk_manager),
    ]
    vy = div_y + 32
    v_body_font = fonts.sans(11)
    v_tag_font = fonts.mono(10, bold=True)
    max_text_w = rx1 - rx0 - 32

    for tag, tag_col, body_text in voices:
        draw.text((rx0 + 16, vy), tag, font=v_tag_font, fill=tag_col)
        wrapped = _wrap_text(draw, body_text, v_body_font, max_text_w, max_lines=3)
        vy += 15
        for line in wrapped:
            if vy + 14 > body_y1 - 8:
                break
            draw.text((rx0 + 16, vy), line, font=v_body_font, fill=MUTED_HEX)
            vy += 14
        vy += 8

    # --- Footer ---
    _draw_footer(draw, fonts, result.execution_summary)

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, format="PNG", optimize=True)
    return out


def render_benchmark_card(result: BenchmarkResult, output_path: str | Path) -> Path:
    """Render a crisp 1200x630 multi-strategy benchmark table PNG Receipt Card."""
    fonts = _FontKit()
    img = Image.new("RGB", (CARD_WIDTH, CARD_HEIGHT), BG_HEX)
    draw = ImageDraw.Draw(img)

    first = result.rows[0].primary
    win_tag = "OOS" if result.split_mode == "is_oos" else "FULL SAMPLE"

    # Outer 1px frame
    draw.rectangle([0, 0, CARD_WIDTH - 1, CARD_HEIGHT - 1], outline=BORDER_HEX, width=1)

    # --- Header ---
    draw.text((32, 22), "RIVUS · STRATEGY AUDIT BENCHMARK", font=fonts.mono(12, bold=True), fill=ACCENT_HEX)

    win_pill = f"{win_tag}: {first.start_date} -> {first.end_date} ({first.bars} bars)"
    w_box = _draw_pill(
        draw,
        x=CARD_WIDTH - 32,
        y=24,
        text=win_pill,
        font=fonts.mono(12, bold=True),
        fg=INK_HEX,
        bg=SURFACE_HEX,
        border=BORDER_HEX,
        pad_x=12,
        pad_y=7,
        align_right=True,
    )
    _draw_pill(
        draw,
        x=w_box[0] - 10,
        y=24,
        text=f"{result.canonical_symbol} · {result.data_source.upper()} DAILY",
        font=fonts.mono(12),
        fg=ACCENT_HEX,
        bg=SURFACE_HEX,
        border=BORDER_HEX,
        pad_x=12,
        pad_y=7,
        align_right=True,
    )

    headline = f"{len(result.rows)} Classic Archetypes vs. {result.canonical_symbol} Buy & Hold"
    draw.text((32, 45), _fit_text(draw, headline, fonts.sans(26, bold=True), w_box[0] - 240), font=fonts.sans(26, bold=True), fill=INK_HEX)

    sub = (
        f"Real historical daily bars · Signals evaluated on Bar T close · "
        f"Net fills on Bar T+1 open with {result.slippage_bps:g} bps slip + {result.fee_bps:g} bps fee/side"
    )
    draw.text((32, 80), _fit_text(draw, sub, fonts.sans(13), CARD_WIDTH - 64), font=fonts.sans(13), fill=MUTED_HEX)

    # --- Table Card (y: 110..494) ---
    tx0, ty0, tx1, ty1 = 32, 110, CARD_WIDTH - 32, 494
    draw.rounded_rectangle([tx0, ty0, tx1, ty1], radius=8, fill=SURFACE_HEX, outline=BORDER_HEX, width=1)

    # Table header row
    hdr_h = 38
    draw.rounded_rectangle([tx0 + 1, ty0 + 1, tx1 - 1, ty0 + hdr_h], radius=7, fill=ELEVATED_HEX)
    draw.rectangle([tx0 + 1, ty0 + hdr_h - 8, tx1 - 1, ty0 + hdr_h], fill=ELEVATED_HEX)
    draw.line([(tx0, ty0 + hdr_h), (tx1, ty0 + hdr_h)], fill=BORDER_HEX, width=1)

    # Column anchors (right-aligned for numeric columns)
    c_name_x = tx0 + 18
    c_gross_r = tx0 + 445
    c_net_r = tx0 + 545
    c_drag_r = tx0 + 645
    c_sharpe_r = tx0 + 735
    c_dd_r = tx0 + 825
    c_vs_r = tx0 + 930
    c_verdict_r = tx1 - 18

    hdr_font = fonts.mono(11, bold=True)
    headers = [
        ("STRATEGY", c_name_x, False),
        (f"{win_tag} GROSS", c_gross_r, True),
        (f"{win_tag} NET", c_net_r, True),
        ("DRAG", c_drag_r, True),
        ("SHARPE", c_sharpe_r, True),
        ("MAX DD", c_dd_r, True),
        ("VS B&H", c_vs_r, True),
        ("VERDICT", c_verdict_r, True),
    ]
    for label, x_pos, right in headers:
        tw = _text_width(draw, label, hdr_font)
        draw.text((x_pos - tw if right else x_pos, ty0 + 12), label, font=hdr_font, fill=MUTED_HEX)

    all_rows: list[BenchmarkRow] = list(result.rows) + [result.benchmark_row]
    row_h = (ty1 - (ty0 + hdr_h)) // len(all_rows)
    num_font = fonts.mono(13)
    num_bold = fonts.mono(13, bold=True)
    slug_font = fonts.mono(13, bold=True)
    desc_font = fonts.sans(11)
    verdict_font = fonts.mono(11, bold=True)

    for idx, row in enumerate(all_rows):
        ry0 = ty0 + hdr_h + idx * row_h
        ry1 = ry0 + row_h
        m = row.primary

        if row.is_benchmark:
            draw.rounded_rectangle([tx0 + 1, ry0, tx1 - 1, ty1 - 1], radius=7, fill="#1A222B")
            draw.rectangle([tx0 + 1, ry0, tx1 - 1, ry0 + 8], fill="#1A222B")
            draw.line([(tx0, ry0), (tx1, ry0)], fill=ACCENT_HEX, width=1)
        elif idx > 0:
            draw.line([(tx0 + 12, ry0), (tx1 - 12, ry0)], fill=BORDER_HEX, width=1)

        mid_y = ry0 + (row_h - 15) // 2

        if row.is_benchmark:
            draw.text((c_name_x, ry0 + 11), row.name, font=fonts.sans(14, bold=True), fill=ACCENT_HEX)
            draw.text((c_name_x, ry0 + 30), "Identical-window buy & hold baseline (0 trades)", font=desc_font, fill=MUTED_HEX)
        else:
            draw.text((c_name_x, ry0 + 10), row.slug, font=slug_font, fill=INK_HEX)
            t_lbl = "1 trade" if m.round_trip_trades == 1 else f"{m.round_trip_trades} trades"
            name_fit = _fit_text(draw, f"{row.name} ({t_lbl})", desc_font, 345)
            draw.text((c_name_x, ry0 + 29), name_fit, font=desc_font, fill=MUTED_HEX)

        def draw_right(val_str: str, x_right: int, font: Any, color: str) -> None:
            tw = _text_width(draw, val_str, font)
            draw.text((x_right - tw, mid_y), val_str, font=font, fill=color)

        draw_right(_fmt_pct(m.gross_return_pct), c_gross_r, num_font, MUTED_HEX)

        net_col = ACCENT_HEX if row.is_benchmark else (GREEN_HEX if m.net_return_pct >= 0 else RED_HEX)
        draw_right(_fmt_pct(m.net_return_pct), c_net_r, num_bold, net_col)

        if row.is_benchmark:
            draw_right("—", c_drag_r, num_font, DIM_HEX)
        else:
            drag_col = RED_HEX if m.fill_cost_drag_pp < 0 else GREEN_HEX
            draw_right(_fmt_pp(m.fill_cost_drag_pp), c_drag_r, num_font, drag_col)

        draw_right(_fmt_sharpe(m.net_sharpe), c_sharpe_r, num_bold if row.is_benchmark else num_font, INK_HEX)
        draw_right(_fmt_pct(m.max_drawdown_pct, signed=False), c_dd_r, num_font, MUTED_HEX)

        if row.is_benchmark:
            draw_right("—", c_vs_r, num_font, DIM_HEX)
        else:
            vs_col = GREEN_HEX if m.vs_benchmark_pp >= 0 else RED_HEX
            draw_right(_fmt_pp(m.vs_benchmark_pp), c_vs_r, num_bold, vs_col)

        v_col = _verdict_color(row.verdict)
        _draw_pill(
            draw,
            x=c_verdict_r,
            y=ry0 + (row_h - 24) // 2,
            text=row.verdict,
            font=verdict_font,
            fg=v_col,
            bg=BG_HEX if row.is_benchmark else ELEVATED_HEX,
            border=v_col,
            pad_x=9,
            pad_y=4,
            align_right=True,
        )

    draw.text((32, 498), RANDOM_PRICE_NOTE, font=fonts.sans(12), fill=MUTED_HEX)

    # --- Summary Strip (y: 518..562) ---
    sy0, sy1 = 518, 562
    draw.rounded_rectangle([32, sy0, CARD_WIDTH - 32, sy1], radius=8, fill=SURFACE_HEX, outline=BORDER_HEX, width=1)

    best_row = max(result.rows, key=lambda r: r.primary.net_return_pct)
    avg_drag = sum(r.primary.fill_cost_drag_pp for r in result.rows) / len(result.rows)
    passed_cnt = sum(1 for r in result.rows if r.verdict == PASS_VERDICT)
    beat_cnt = sum(1 for r in result.rows if r.primary.beat_benchmark)

    summary_items = [
        ("BEST NET", f"{best_row.slug} ({_fmt_pct(best_row.primary.net_return_pct)})", GREEN_HEX if best_row.primary.net_return_pct >= 0 else RED_HEX),
        ("AVG FILL+COST DRAG", _fmt_pp(avg_drag), RED_HEX if avg_drag < 0 else GREEN_HEX),
        ("BEAT BUY & HOLD", f"{beat_cnt} / {len(result.rows)}", GREEN_HEX if beat_cnt > 0 else MUTED_HEX),
        ("MET ALL 3 CHECKS", f"{passed_cnt} / {len(result.rows)}", GREEN_HEX if passed_cnt > 0 else AMBER_HEX),
    ]
    seg_w = (CARD_WIDTH - 64) // len(summary_items)
    for i, (k_lbl, v_lbl, v_col) in enumerate(summary_items):
        sx = 48 + i * seg_w
        if i > 0:
            draw.line([(32 + i * seg_w, sy0 + 10), (32 + i * seg_w, sy1 - 10)], fill=BORDER_HEX, width=1)
        draw.text((sx, sy0 + 15), k_lbl + ":", font=fonts.mono(11, bold=True), fill=MUTED_HEX)
        kw = _text_width(draw, k_lbl + ":", fonts.mono(11, bold=True))
        draw.text((sx + kw + 8, sy0 + 14), _fit_text(draw, v_lbl, fonts.mono(12, bold=True), seg_w - kw - 30), font=fonts.mono(12, bold=True), fill=v_col)

    # --- Footer ---
    _draw_footer(draw, fonts, result.execution_summary)

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, format="PNG", optimize=True)
    return out
