"""Tests for declarative strategy spec parsing, causal indicators, and static lookahead guard."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
import yaml

from strategy_audit.data import Bar
from strategy_audit.presets import STARTER_SPEC_YAML, list_presets
from strategy_audit.specs import (
    LookaheadError,
    SpecError,
    compute_indicator_series,
    load_strategy_file,
    parse_strategy_dict,
)


@pytest.mark.parametrize(
    "bad_spec",
    [
        {
            "name": "Negative shift on indicator",
            "indicators": {"s": {"type": "sma", "window": 5, "shift": -1}},
            "entry": {"gt": ["close", "s"]},
        },
        {
            "name": "Negative lag operand",
            "indicators": {},
            "entry": {"gt": ["close", "lag(close, -1)"]},
        },
        {
            "name": "shift(-1) string expression",
            "indicators": {},
            "entry": {"gt": ["shift(-1)", "close"]},
        },
        {
            "name": "lead() expression",
            "indicators": {},
            "entry": {"gt": ["lead(close)", "close"]},
        },
        {
            "name": "next_open reference",
            "indicators": {},
            "entry": {"gt": ["next_open", "close"]},
        },
        {
            "name": "next_close reference",
            "indicators": {},
            "entry": {"gt": ["next_close", "close"]},
        },
        {
            "name": "Centered window flag",
            "indicators": {"s": {"type": "sma", "window": 10, "center": True}},
            "entry": {"gt": ["close", "s"]},
        },
        {
            "name": "Backfill key",
            "indicators": {"s": {"type": "sma", "window": 10, "bfill": True}},
            "entry": {"gt": ["close", "s"]},
        },
        {
            "name": "Negative index reference",
            "indicators": {},
            "entry": {"gt": ["close[-1]", "close"]},
        },
    ],
)
def test_static_lookahead_guard_rejects_future_peeking(bad_spec: dict) -> None:
    with pytest.raises(LookaheadError) as exc_info:
        parse_strategy_dict(bad_spec)
    assert "LOOKAHEAD_FLAGGED" in str(exc_info.value)
    assert exc_info.value.code == "LOOKAHEAD_FLAGGED"


def test_causal_shift_and_lag_are_allowed() -> None:
    spec = parse_strategy_dict(
        {
            "name": "Causal lagged breakout",
            "indicators": {
                "h10": {"type": "donchian_high", "window": 10, "source": "high", "shift": 1},
            },
            "entry": {
                "all": [
                    {"gt": ["close", "h10"]},
                    {"gt": ["close", "lag(close, 1)"]},
                ]
            },
        }
    )
    assert spec.indicators["h10"].shift == 1


def test_starter_spec_yaml_parses_cleanly(tmp_path: Path) -> None:
    p = tmp_path / "starter.yaml"
    p.write_text(STARTER_SPEC_YAML, encoding="utf-8")
    spec = load_strategy_file(p)
    assert spec.slug == "custom-sma-50-200"
    assert set(spec.indicators) == {"sma50", "sma200", "rsi14"}


def test_json_spec_file_loads(tmp_path: Path) -> None:
    p = tmp_path / "rule.json"
    p.write_text(
        json.dumps(
            {
                "name": "JSON EMA Cross",
                "indicators": {
                    "e5": {"type": "ema", "window": 5},
                    "e20": {"type": "ema", "window": 20},
                },
                "entry": {"crosses_above": ["e5", "e20"]},
                "exit": {"crosses_below": ["e5", "e20"]},
            }
        ),
        encoding="utf-8",
    )
    spec = load_strategy_file(p)
    assert spec.slug == "json-ema-cross"


def test_all_indicators_are_strictly_causal(equity_market_data) -> None:
    """Mutating bars after index `cutoff` must NEVER change any indicator at index <= `cutoff`."""
    spec = parse_strategy_dict(
        {
            "name": "All indicators causality test",
            "indicators": {
                "i_sma": {"type": "sma", "window": 20},
                "i_ema": {"type": "ema", "window": 20},
                "i_rsi": {"type": "rsi", "window": 14},
                "i_macd": {"type": "macd", "fast": 12, "slow": 26, "signal": 9},
                "i_dh": {"type": "donchian_high", "window": 20, "shift": 1},
                "i_dl": {"type": "donchian_low", "window": 10, "shift": 1},
                "i_z": {"type": "zscore", "window": 20},
                "i_roc": {"type": "roc", "window": 30},
                "i_vol": {"type": "vol", "window": 20},
            },
            "entry": {"gt": ["close", "i_sma"]},
        }
    )
    orig_bars = list(equity_market_data.bars[:200])
    mutated_bars = copy.deepcopy(orig_bars)
    cutoff = 120
    for i in range(cutoff + 1, len(mutated_bars)):
        b = mutated_bars[i]
        mutated_bars[i] = Bar(
            date=b.date,
            open=b.open * 3.5,
            high=b.high * 4.0,
            low=b.low * 0.2,
            close=b.close * 3.5,
            volume=b.volume * 10.0,
        )

    s1 = compute_indicator_series(spec, orig_bars, annualization=252)
    s2 = compute_indicator_series(spec, mutated_bars, annualization=252)

    for key in ("i_sma", "i_ema", "i_rsi", "i_macd.line", "i_macd.signal", "i_macd.hist", "i_dh", "i_dl", "i_z", "i_roc", "i_vol"):
        assert s1[key][cutoff] is not None, f"{key} should be defined by bar {cutoff}"
        for idx in range(cutoff + 1):
            assert s1[key][idx] == s2[key][idx], f"Causality violated for {key} at bar {idx}"


def test_all_six_presets_roundtrip_yaml() -> None:
    presets = list_presets()
    assert len(presets) == 6
    for p in presets:
        dumped = yaml.safe_dump(p.to_dict())
        reparsed = parse_strategy_dict(yaml.safe_load(dumped))
        assert reparsed.slug == p.slug


def test_unknown_indicator_reference_raises_spec_error() -> None:
    with pytest.raises(SpecError):
        parse_strategy_dict(
            {
                "name": "Broken ref",
                "indicators": {},
                "entry": {"gt": ["close", "missing_indicator"]},
            }
        )
