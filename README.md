# strategy-audit

**Most backtests die on fees. Reality-check any trading idea against real market data in 30 seconds — zero login, zero API keys.**

Open-source CLI and Claude Code / Cursor / Codex skill for auditing trading rules on real public daily OHLCV data with **Bar T+1 open fills**, explicit slippage & fees, chronological **IS/OOS splits**, static **lookahead rejection**, and shareable **Gross-vs-Net Receipt Cards**.

> Prefer testing in the browser? Try the **[Rivus Live Backtest Playground](https://rivus.global/playground/)** — compile plain-English trading hunches into inspectable Rivus specs on Rivus's permanent **`$0` Free tier** (5 daily backtests/month, no credit card, 1-year daily lookback on US equities/ETFs & spot BTC/ETH).

In our 6-archetype OOS benchmark on `SPY` (2024–2026), classic RSI + MACD looks **`+6.2%` profitable** in a naive Bar `T` close backtest — then flips to **`-5.5%` net (`-11.7 pp` cost drag)** once Bar `T+1` open fills and 5 bps/side slippage + 2 bps/side fees hit.

![6 Classic Archetypes vs. SPY Buy & Hold OOS Benchmark](assets/benchmark-spy.png)

---

## Quick Start (Zero Login, Zero API Keys)

> [!WARNING]
> **Not on PyPI:** `strategy-audit` is **not** published on PyPI — `pip install strategy-audit` installs an unrelated third-party package (`Shivanshu49/strategy-audit`). Always run or install directly from GitHub using `uvx --from git+...` or `pipx install git+...`.

Run directly from GitHub with `uvx` or install via `pipx`:

```bash
# Run immediately with uvx (no install step)
uvx --from git+https://github.com/rivusglobal/strategy-audit strategy-audit benchmark --symbol SPY

# Or install globally with pipx
pipx install git+https://github.com/rivusglobal/strategy-audit
strategy-audit run sma-200 --symbol BTC-USD --card audit-btc-sma200.png

# Or run completely offline on your own daily OHLCV CSV (--symbol is optional)
strategy-audit benchmark --data prices.csv
strategy-audit run sma-200 --data prices.csv --symbol SPY --start 2019-01-01
```

### Install as an Agent Skill (Claude Code / Cursor / Codex)

In Claude Code (2.1.275+):

```text
/plugin install strategy-audit --marketplace rivusglobal/strategy-audit
```

Or add the repository directly in Claude Code, Cursor, or Codex to expose the `strategy-audit` skill (`skills/strategy-audit/SKILL.md`), which compiles plain-English trading hunches into causal YAML specs, runs the deterministic CLI, presents the 3-voice scorecard, and logs every run to `.strategy-audit/ledger.md`.

---

## Real Reproduced Output: 6 Classic Archetypes vs. SPY

```bash
strategy-audit benchmark --symbol SPY --card assets/benchmark-spy.png
```

| Strategy | OOS Gross | OOS Net | Fill+Cost Drag | Net Sharpe | Max DD | Trades | vs B&H | Verdict |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `sma-200` — 200-Day Moving Average Trend Filter | +22.0% | +21.0% | -1.1 pp | 0.70 | -10.9% | 5 | -17.3 pp | **Trailed B&H** |
| `breakout-20` — 20-Day Donchian Channel Breakout | +10.9% | +12.6% | +1.7 pp | 0.62 | -7.8% | 12 | -25.6 pp | **Trailed B&H** |
| `rsi-macd` — Classic RSI + MACD Momentum Crossover | +6.8% | -5.5% | -12.3 pp | -0.25 | -14.1% | 39 | -43.8 pp | **Bled Out on Fees** |
| `dual-momentum` — 12-Month Absolute Momentum Filter | +27.3% | +26.9% | -0.4 pp | 0.71 | -22.8% | 1 | -11.3 pp | **Regime-Dependent** |
| `mean-reversion-z` — Short-Horizon 20-Day Z-Score Mean Reversion | +26.1% | +19.4% | -6.7 pp | 0.64 | -10.0% | 19 | -18.9 pp | **Trailed B&H** |
| `vol-target-trend` — Volatility-Targeted 50/200 Moving Average Trend | +15.7% | +13.5% | -2.2 pp | 0.46 | -15.5% | 1 | -24.7 pp | **Regime-Dependent** |
| **SPY Buy & Hold** | +38.2% | +38.2% | — | 0.87 | -18.8% | — | — | **Benchmark** |

Some rules pass on random prices too, so a pass is not proof of an edge.

> **Simulated Historical & Paper-Trading Research — Not Investment Advice**  
> Bar T+1 open fills | Slippage: 5 bps/side | Fee: 2 bps/side | IS: 2019-01-02..2024-07-29 | OOS: 2024-07-30..2026-12-21 (602 OOS bars, Yahoo Finance split/dividend-adjusted daily bars)

Notice `rsi-macd`: on frictionless Bar `T` close fills it looks `+6.8%` profitable, but across 39 OOS round-trips, Bar `T+1` open fills plus 5 bps slippage and 2 bps fee per side create `-12.3 pp` of drag — flipping it to `-5.5%` net (**Bled Out on Fees**). Meanwhile, `sma-200`, `breakout-20`, and `mean-reversion-z` stay net positive but lag passive `SPY` Buy & Hold (`+38.2%`), so they are labeled **Trailed B&H** rather than **Beat B&H in this window**.

---

## Single Strategy: 200-Day SMA on BTC-USD

```bash
strategy-audit run sma-200 --symbol BTC-USD --card audit-btc-sma200.png
```

| 200-Day SMA on BTC-USD | Gross | Net | Fill+Cost Drag | Net Sharpe | Max DD | vs B&H |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Out-of-sample | +7.1% | **+4.3%** | -2.9 pp | 0.21 | -31.7% | **+31.5 pp** |
| `BTC-USD` Buy & Hold, out-of-sample | — | -27.2% | — | — | -65.4% | — |
| In-sample | — | +354.7% | — | 0.83 | -64.0% | — |

- **Windows:** out-of-sample `2024-07-25` to `2026-12-13` (872 Binance daily bars, 14 round-trips, `11.3x/yr` turnover); in-sample `2019-01-01` to `2024-07-24`.
- **Verdict:** **Regime-Dependent**, given the Sharpe drop from in-sample to out-of-sample.
- **Execution Parameters:** `Bar T+1 open fills | Slippage: 5 bps/side | Fee: 5 bps/side` | *Simulated Historical & Paper-Trading Research — Not Investment Advice*.

---

## Audit Any Custom Rule (Declarative YAML + Lookahead Guard)

Scaffold a starter spec and run it against any US equity, ETF, or crypto pair:

```bash
strategy-audit init-spec my-rule.yaml
strategy-audit run my-rule.yaml --symbol QQQ --start 2019-01-01 --card qqq-audit.png
```

```yaml
name: "Custom 50/200 Moving Average Crossover"
slug: "custom-sma-50-200"
description: "Long when 50-day SMA exceeds 200-day SMA and 14-day RSI is below 75."
position_mode: "long_only"

indicators:
  sma50:  { type: sma, window: 50, source: close }
  sma200: { type: sma, window: 200, source: close }
  rsi14:  { type: rsi, window: 14, source: close }

entry:
  all:
    - gt: ["sma50", "sma200"]
    - lt: ["rsi14", 75]
```

- **Supported indicators:** `sma`, `ema`, `rsi`, `macd` (`.line`, `.signal`, `.hist`), `donchian_high`, `donchian_low`, `zscore`, `roc`, `vol` (all strictly causal, optional `shift >= 0`).
- **Supported rule ops:** `all`, `any`, `not`, `gt`, `gte`, `lt`, `lte`, `eq`, `crosses_above`, `crosses_below`.
- **Static Lookahead Guard:** Rejects negative shifts (`shift: -1`, `shift(-1)`), `lead(...)`, `next_open`, `next_close`, centered rolling windows, or backfill with `LOOKAHEAD_FLAGGED`.
- **Outputs:** Terminal (`rich`), Markdown (`--md`), self-contained JSON (`--json`, `schema_version: "1.0"`), `1200x630` PNG Receipt Card (`--card out.png`), and automatic research log in `.strategy-audit/ledger.md` (opt-out with `--no-ledger`).

---

## What Local v1 Does — and Does Not — Model

**Included locally (zero login):**
- Real public daily OHLCV bars from Yahoo Finance (split/dividend adjusted) and Binance Vision (`data-api.binance.vision`), cached in `~/.cache/strategy-audit/` (`--no-cache` to bypass), or completely offline from your own CSV via `--data prices.csv` (`date`/`timestamp`, `open`, `high`, `low`, `close`, optional `adj close`/`volume`). Never fabricates synthetic prices.
- Automatic causal pre-start warmup before `--start` so 200/252-day indicators are ready on day 1 while returns, drawdowns, IS/OOS splits, and Buy & Hold stay strictly scoped to `--start`..`--end`.
- Signal evaluation strictly on Bar `T` close; Gross Illusion (Bar `T` close, 0 bps) vs. Net Realistic (Bar `T+1` open + explicit slippage & fees).
- Chronological 70/30 IS/OOS split (or `--oos-start YYYY-MM-DD`; `--full-sample` is explicitly tagged `Full-Sample Unvalidated`), with strict OOS verdicts (`Beat B&H in this window` requires beating Buy & Hold, net Sharpe of at least 0.5 and no in-sample to out-of-sample Sharpe collapse; positive-net laggards are labeled `Trailed B&H`).

**Not modeled in local daily v1:**
- Intraday / tick / order-book execution, overnight stop-loss gaps, or partial fills.
- Short borrow fees, crypto perpetual funding rates, margin liquidations, or tax drag.
- Multi-asset portfolio construction or survivorship-bias-free historical index universes.

---

## Go Further with Rivus

When a rule beats Buy & Hold in your local test window — or when you want to test ideas in the browser or scale to full multi-year intraday & live paper trading:

- **[Live Backtest Playground](https://rivus.global/playground/) (`$0` Free tier — permanent, no credit card):** Compile plain-English trading hunches into inspectable Rivus specs and run up to **5 daily backtests/month** with a 1-year daily lookback across US equities/ETFs and spot BTC/ETH.
- **[Rivus Cloud](https://app.rivus.global) & [Rivus MCP Plugin](https://github.com/rivusglobal/rivus-mcp-plugin) (Basic `$39/mo+`):** Connect Claude Code / Cursor / Codex to `https://mcp.rivus.global/mcp` (1,000+ hosted MCP calls/mo) and unlock full multi-year history, OKX crypto perpetuals (funding-aware), Polymarket 5s bars, multi-asset portfolio simulation, Self-Evolving Autoresearch, and paper/live trading engines.
- **[Rivus Research Teardowns](https://rivus.global/research/):**
  - [Opening Range Breakout on SPY](https://rivus.global/research/opening-range-breakout-spy/)
  - [200-Day Moving Average: SPY vs. BTC](https://rivus.global/research/200-day-moving-average-spy-vs-btc/)
  - [Crypto Perpetual Funding Carry](https://rivus.global/research/crypto-perp-funding-carry/)
  - [Polymarket 15m Crypto OOS Gate](https://rivus.global/research/polymarket-15m-crypto-oos-gate/)

---

*Simulated Historical & Paper-Trading Research — Not Investment Advice. MIT License.*
