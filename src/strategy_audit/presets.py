"""Six built-in generic, non-defamatory strategy archetypes."""

from __future__ import annotations

from typing import Any

from strategy_audit.specs import StrategySpec, parse_strategy_dict

PRESET_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "slug": "sma-200",
        "name": "200-Day Moving Average Trend Filter",
        "description": "Long when close is above the 200-day simple moving average; flat otherwise.",
        "position_mode": "long_only",
        "indicators": {
            "sma200": {"type": "sma", "window": 200, "source": "close"},
        },
        "entry": {"gt": ["close", "sma200"]},
    },
    {
        "slug": "breakout-20",
        "name": "20-Day Donchian Channel Breakout",
        "description": "Enter long when close breaks above the prior 20-day high; exit below the prior 10-day low.",
        "position_mode": "long_only",
        "indicators": {
            "high20": {"type": "donchian_high", "window": 20, "source": "high", "shift": 1},
            "low10": {"type": "donchian_low", "window": 10, "source": "low", "shift": 1},
        },
        "entry": {"gt": ["close", "high20"]},
        "exit": {"lt": ["close", "low10"]},
    },
    {
        "slug": "rsi-macd",
        "name": "Classic RSI + MACD Momentum Crossover",
        "description": "Long when MACD line exceeds signal line and 14-day RSI is below 70; flat otherwise.",
        "position_mode": "long_only",
        "indicators": {
            "macd12_26": {"type": "macd", "fast": 12, "slow": 26, "signal": 9},
            "rsi14": {"type": "rsi", "window": 14, "source": "close"},
        },
        "entry": {
            "all": [
                {"gt": ["macd12_26.line", "macd12_26.signal"]},
                {"lt": ["rsi14", 70]},
            ]
        },
    },
    {
        "slug": "dual-momentum",
        "name": "12-Month Absolute Momentum Filter",
        "description": "Long when trailing 252-day return is positive; flat otherwise.",
        "position_mode": "long_only",
        "indicators": {
            "roc252": {"type": "roc", "window": 252, "source": "close"},
        },
        "entry": {"gt": ["roc252", 0.0]},
    },
    {
        "slug": "mean-reversion-z",
        "name": "Short-Horizon 20-Day Z-Score Mean Reversion",
        "description": "Enter long when 20-day closing price z-score drops below -1.5; exit when z-score recovers above 0.",
        "position_mode": "long_only",
        "indicators": {
            "z20": {"type": "zscore", "window": 20, "source": "close"},
        },
        "entry": {"lt": ["z20", -1.5]},
        "exit": {"gt": ["z20", 0.0]},
    },
    {
        "slug": "vol-target-trend",
        "name": "Volatility-Targeted 50/200 Moving Average Trend",
        "description": "Long when 50-day SMA exceeds 200-day SMA, sized to a 15% annualized volatility target (capped at 1.0x).",
        "position_mode": "long_only",
        "indicators": {
            "sma50": {"type": "sma", "window": 50, "source": "close"},
            "sma200": {"type": "sma", "window": 200, "source": "close"},
        },
        "entry": {"gt": ["sma50", "sma200"]},
        "sizing": {
            "type": "vol_target",
            "target_vol": 0.15,
            "vol_window": 20,
            "max_leverage": 1.0,
        },
    },
)

PRESET_ORDER: tuple[str, ...] = tuple(p["slug"] for p in PRESET_DEFINITIONS)


def list_presets() -> list[StrategySpec]:
    """Return all 6 built-in preset StrategySpecs in canonical order."""
    return [parse_strategy_dict(p) for p in PRESET_DEFINITIONS]


def get_preset(slug: str) -> StrategySpec:
    """Look up a built-in preset by slug."""
    normalized = slug.strip().lower()
    for p in PRESET_DEFINITIONS:
        if p["slug"] == normalized:
            return parse_strategy_dict(p)
    available = ", ".join(PRESET_ORDER)
    raise KeyError(f"Unknown preset '{slug}'. Available presets: {available}")


def is_preset(slug: str) -> bool:
    return slug.strip().lower() in PRESET_ORDER


STARTER_SPEC_YAML = """# strategy-audit declarative strategy spec
# Signals are evaluated strictly on Bar T close (bars <= T only).
# Net Realistic fills execute on Bar T+1 open with explicit slippage and fees.
# Negative shifts or future-peeking fields are rejected by the static lookahead guard.

name: "Custom 50/200 Moving Average Crossover"
slug: "custom-sma-50-200"
description: "Long when 50-day SMA is above 200-day SMA and 14-day RSI is below 75; flat otherwise."
position_mode: "long_only"

indicators:
  sma50:
    type: sma
    window: 50
    source: close
  sma200:
    type: sma
    window: 200
    source: close
  rsi14:
    type: rsi
    window: 14
    source: close

# Supported operators: all, any, not, gt, gte, lt, lte, eq, crosses_above, crosses_below
# Supported indicators: sma, ema, rsi, macd, donchian_high, donchian_low, zscore, roc, vol
entry:
  all:
    - gt: ["sma50", "sma200"]
    - lt: ["rsi14", 75]

# Optional: uncomment `exit` for stateful enter/exit behavior instead of holding while `entry` is true.
# exit:
#   lt: ["sma50", "sma200"]

# Optional: volatility targeting instead of fixed 1.0x weight.
# sizing:
#   type: vol_target
#   target_vol: 0.15
#   vol_window: 20
#   max_leverage: 1.0
"""
