"""Declarative YAML/JSON strategy spec parser, static lookahead guard, and causal indicators."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from strategy_audit.data import Bar

SUPPORTED_INDICATORS = frozenset(
    {
        "sma",
        "ema",
        "rsi",
        "macd",
        "donchian_high",
        "donchian_low",
        "zscore",
        "roc",
        "vol",
    }
)

SUPPORTED_SOURCES = frozenset({"open", "high", "low", "close", "volume"})

SUPPORTED_RULE_OPS = frozenset(
    {
        "all",
        "any",
        "not",
        "gt",
        "gte",
        "lt",
        "lte",
        "eq",
        "crosses_above",
        "crosses_below",
    }
)

EXECUTABLE_SECTIONS = frozenset(
    {
        "indicators",
        "entry",
        "exit",
        "short_entry",
        "short_exit",
        "sizing",
        "rules",
        "signal",
        "signals",
        "expression",
        "expressions",
        "features",
        "filters",
        "transforms",
    }
)

_LOOKAHEAD_KEY_RE = re.compile(
    r"^(lead|next_open|next_close|next_high|next_low|next_bar|next_return|"
    r"future_return|forward_return|tomorrow|bfill|backfill|t_plus_1|t\+1)$",
    re.IGNORECASE,
)

_LOOKAHEAD_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bshift\s*\(\s*-", re.IGNORECASE), "negative shift(...)"),
    (re.compile(r"\blag\s*\([^)]*-\s*\d+", re.IGNORECASE), "negative lag(...)"),
    (re.compile(r"\blead\s*\(", re.IGNORECASE), "lead(...) future reference"),
    (
        re.compile(
            r"\b(next_open|next_close|next_high|next_low|next_bar|next_return|"
            r"future_return|forward_return|tomorrow|t_plus_1)\b",
            re.IGNORECASE,
        ),
        "future bar field reference",
    ),
    (re.compile(r"\bt\s*\+\s*1\b", re.IGNORECASE), "Bar T+1 reference inside signal logic"),
    (re.compile(r"\b(bfill|backfill)\b", re.IGNORECASE), "backfill/bfill future fill"),
    (re.compile(r"\[\s*-\s*\d+\s*\]"), "negative bar index"),
)


class SpecError(ValueError):
    """Raised when a strategy spec is malformed or references unknown fields."""


class LookaheadError(SpecError):
    """Raised when static lookahead analysis detects future-peeking logic."""

    code = "LOOKAHEAD_FLAGGED"


@dataclass(frozen=True)
class IndicatorSpec:
    name: str
    type: str
    window: int = 20
    source: str = "close"
    shift: int = 0
    fast: int = 12
    slow: int = 26
    signal: int = 9
    output: str = "line"  # for macd: line | signal | hist
    annualization: int | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"type": self.type}
        if self.type == "macd":
            out["fast"] = self.fast
            out["slow"] = self.slow
            out["signal"] = self.signal
            if self.output != "line":
                out["output"] = self.output
        else:
            out["window"] = self.window
        if self.source != "close":
            out["source"] = self.source
        if self.shift != 0:
            out["shift"] = self.shift
        if self.annualization is not None:
            out["annualization"] = self.annualization
        return out


@dataclass(frozen=True)
class SizingSpec:
    type: str = "fixed"  # "fixed" | "vol_target"
    weight: float = 1.0
    target_vol: float = 0.15
    vol_window: int = 20
    max_leverage: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        if self.type == "vol_target":
            return {
                "type": "vol_target",
                "target_vol": self.target_vol,
                "vol_window": self.vol_window,
                "max_leverage": self.max_leverage,
            }
        return {"type": "fixed", "weight": self.weight}


@dataclass(frozen=True)
class StrategySpec:
    name: str
    slug: str
    description: str
    indicators: dict[str, IndicatorSpec]
    entry: dict[str, Any]
    exit: dict[str, Any] | None = None
    position_mode: str = "long_only"
    short_entry: dict[str, Any] | None = None
    short_exit: dict[str, Any] | None = None
    sizing: SizingSpec = field(default_factory=SizingSpec)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "slug": self.slug,
            "description": self.description,
            "position_mode": self.position_mode,
            "indicators": {k: v.to_dict() for k, v in self.indicators.items()},
            "entry": self.entry,
        }
        if self.exit is not None:
            data["exit"] = self.exit
        if self.short_entry is not None:
            data["short_entry"] = self.short_entry
        if self.short_exit is not None:
            data["short_exit"] = self.short_exit
        if self.sizing.type != "fixed" or self.sizing.weight != 1.0:
            data["sizing"] = self.sizing.to_dict()
        return data


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "custom-strategy"


def _scan_for_lookahead(obj: Any, path: str) -> None:
    """Recursively inspect executable spec nodes and reject any future-peeking construct."""
    if isinstance(obj, dict):
        for raw_key, val in obj.items():
            key = str(raw_key)
            key_lower = key.lower()
            child_path = f"{path}.{key}" if path else key

            if _LOOKAHEAD_KEY_RE.match(key):
                raise LookaheadError(
                    f"LOOKAHEAD_FLAGGED: Forbidden future-peeking key '{key}' at '{child_path}'."
                )

            if key_lower in {"shift", "lag", "offset"}:
                if isinstance(val, (int, float)) and not isinstance(val, bool) and val < 0:
                    raise LookaheadError(
                        f"LOOKAHEAD_FLAGGED: Negative {key}={val} at '{child_path}' peeks into future bars. "
                        "Use shift >= 0 (past bars only)."
                    )

            if key_lower in {"center", "centered"} and val is True:
                raise LookaheadError(
                    f"LOOKAHEAD_FLAGGED: Centered rolling window ({key}=true) at '{child_path}' peeks into future bars."
                )

            _scan_for_lookahead(val, child_path)
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _scan_for_lookahead(item, f"{path}[{idx}]")
    elif isinstance(obj, str):
        for pattern, reason in _LOOKAHEAD_PATTERNS:
            if pattern.search(obj):
                raise LookaheadError(
                    f"LOOKAHEAD_FLAGGED: Detected {reason} in '{obj}' at '{path}'. "
                    "Signals must be strictly causal using bars <= T."
                )


def _validate_rule(node: Any, valid_refs: set[str], path: str) -> None:
    if not isinstance(node, dict) or len(node) != 1:
        raise SpecError(
            f"Rule at '{path}' must be a mapping with exactly one operator ({sorted(SUPPORTED_RULE_OPS)})."
        )
    op, arg = next(iter(node.items()))
    if op not in SUPPORTED_RULE_OPS:
        raise SpecError(f"Unsupported rule operator '{op}' at '{path}'. Supported: {sorted(SUPPORTED_RULE_OPS)}")

    if op in {"all", "any"}:
        if not isinstance(arg, list) or not arg:
            raise SpecError(f"Operator '{op}' at '{path}' requires a non-empty list of child rules.")
        for idx, child in enumerate(arg):
            _validate_rule(child, valid_refs, f"{path}.{op}[{idx}]")
    elif op == "not":
        _validate_rule(arg, valid_refs, f"{path}.not")
    else:
        if not isinstance(arg, list) or len(arg) != 2:
            raise SpecError(f"Comparison operator '{op}' at '{path}' requires exactly 2 operands [lhs, rhs].")
        for idx, operand in enumerate(arg):
            _validate_operand(operand, valid_refs, f"{path}.{op}[{idx}]")


_LAG_CALL_RE = re.compile(r"^lag\(\s*([A-Za-z_][A-Za-z0-9_.]*)\s*,\s*(-?\d+)\s*\)$")


def _validate_operand(operand: Any, valid_refs: set[str], path: str) -> None:
    if isinstance(operand, (int, float)) and not isinstance(operand, bool):
        if not math.isfinite(float(operand)):
            raise SpecError(f"Non-finite numeric literal at '{path}'.")
        return
    if not isinstance(operand, str):
        raise SpecError(f"Operand at '{path}' must be a number or field/indicator name, got {type(operand).__name__}.")

    m = _LAG_CALL_RE.match(operand.strip())
    if m:
        ref_name, lag_str = m.group(1), m.group(2)
        lag_val = int(lag_str)
        if lag_val < 0:
            raise LookaheadError(
                f"LOOKAHEAD_FLAGGED: Negative lag '{operand}' at '{path}' peeks into future bars."
            )
        if ref_name not in valid_refs:
            raise SpecError(f"Unknown indicator/field '{ref_name}' inside '{operand}' at '{path}'.")
        return

    if operand not in valid_refs:
        raise SpecError(
            f"Unknown indicator/field '{operand}' at '{path}'. Available: {sorted(valid_refs)}"
        )


def parse_strategy_dict(raw: dict[str, Any]) -> StrategySpec:
    """Validate and parse a dictionary into a StrategySpec with static lookahead checks."""
    if not isinstance(raw, dict):
        raise SpecError("Strategy spec must be a YAML/JSON mapping.")

    # Run static lookahead checks across all executable sections & unknown top-level keys
    non_exec = {"name", "slug", "description", "position_mode", "notes", "metadata", "tags"}
    for key, val in raw.items():
        if key in EXECUTABLE_SECTIONS or key not in non_exec:
            _scan_for_lookahead({key: val}, "")

    name = str(raw.get("name") or "").strip()
    if not name:
        raise SpecError("Strategy spec requires a non-empty 'name'.")
    slug = str(raw.get("slug") or _slugify(name)).strip()
    description = str(raw.get("description") or "").strip()

    position_mode = str(raw.get("position_mode") or "long_only").strip()
    if position_mode not in {"long_only", "long_short"}:
        raise SpecError(f"Invalid position_mode '{position_mode}'. Expected 'long_only' or 'long_short'.")

    raw_indicators = raw.get("indicators") or {}
    if not isinstance(raw_indicators, dict):
        raise SpecError("'indicators' must be a mapping of indicator_name -> config.")

    indicators: dict[str, IndicatorSpec] = {}
    valid_refs: set[str] = set(SUPPORTED_SOURCES)

    for ind_name, cfg in raw_indicators.items():
        if not isinstance(ind_name, str) or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", ind_name):
            raise SpecError(f"Invalid indicator name '{ind_name}'. Use alphanumeric/underscore identifiers.")
        if ind_name in SUPPORTED_SOURCES:
            raise SpecError(f"Indicator name '{ind_name}' conflicts with built-in bar field.")
        if not isinstance(cfg, dict):
            raise SpecError(f"Indicator '{ind_name}' config must be a mapping.")

        ind_type = str(cfg.get("type") or "").strip().lower()
        if ind_type not in SUPPORTED_INDICATORS:
            raise SpecError(
                f"Unsupported indicator type '{ind_type}' for '{ind_name}'. "
                f"Supported: {sorted(SUPPORTED_INDICATORS)}"
            )

        source = str(cfg.get("source") or ("high" if ind_type == "donchian_high" else "low" if ind_type == "donchian_low" else "close")).strip().lower()
        if source not in SUPPORTED_SOURCES:
            raise SpecError(f"Invalid source '{source}' for indicator '{ind_name}'. Supported: {sorted(SUPPORTED_SOURCES)}")

        shift = int(cfg.get("shift", 0))
        if shift < 0:
            raise LookaheadError(
                f"LOOKAHEAD_FLAGGED: Indicator '{ind_name}' has shift={shift}. Negative shifts peek into future bars."
            )

        window = int(cfg.get("window", 14 if ind_type == "rsi" else 20))
        if ind_type != "macd" and window < 1:
            raise SpecError(f"Indicator '{ind_name}' requires window >= 1 (got {window}).")
        if ind_type in {"zscore", "vol"} and window < 2:
            raise SpecError(f"Indicator '{ind_name}' ({ind_type}) requires window >= 2 (got {window}).")

        fast = int(cfg.get("fast", 12))
        slow = int(cfg.get("slow", 26))
        signal_p = int(cfg.get("signal", 9))
        output = str(cfg.get("output", "line")).strip().lower()
        if ind_type == "macd":
            if fast < 1 or slow < 2 or signal_p < 1 or fast >= slow:
                raise SpecError(f"MACD indicator '{ind_name}' requires 1 <= fast < slow and signal >= 1.")
            if output not in {"line", "signal", "hist"}:
                raise SpecError(f"MACD indicator '{ind_name}' output must be 'line', 'signal', or 'hist'.")

        ann = cfg.get("annualization")
        ann_int = int(ann) if ann is not None else None
        if ann_int is not None and ann_int < 1:
            raise SpecError(f"Indicator '{ind_name}' annualization must be >= 1.")

        indicators[ind_name] = IndicatorSpec(
            name=ind_name,
            type=ind_type,
            window=window,
            source=source,
            shift=shift,
            fast=fast,
            slow=slow,
            signal=signal_p,
            output=output,
            annualization=ann_int,
        )
        valid_refs.add(ind_name)
        if ind_type == "macd":
            valid_refs.add(f"{ind_name}.line")
            valid_refs.add(f"{ind_name}.signal")
            valid_refs.add(f"{ind_name}.hist")

    entry = raw.get("entry")
    if entry is None:
        raise SpecError("Strategy spec requires an 'entry' rule.")
    _validate_rule(entry, valid_refs, "entry")

    exit_rule = raw.get("exit")
    if exit_rule is not None:
        _validate_rule(exit_rule, valid_refs, "exit")

    short_entry = raw.get("short_entry")
    if short_entry is not None:
        _validate_rule(short_entry, valid_refs, "short_entry")

    short_exit = raw.get("short_exit")
    if short_exit is not None:
        _validate_rule(short_exit, valid_refs, "short_exit")

    raw_sizing = raw.get("sizing")
    sizing = SizingSpec()
    if raw_sizing is not None:
        if not isinstance(raw_sizing, dict):
            raise SpecError("'sizing' must be a mapping.")
        s_type = str(raw_sizing.get("type") or "fixed").strip().lower()
        if s_type == "fixed":
            weight = float(raw_sizing.get("weight", 1.0))
            if not (0.0 < weight <= 5.0):
                raise SpecError("Fixed sizing weight must be in (0, 5].")
            sizing = SizingSpec(type="fixed", weight=weight)
        elif s_type == "vol_target":
            target_vol = float(raw_sizing.get("target_vol", 0.15))
            vol_window = int(raw_sizing.get("vol_window", 20))
            max_lev = float(raw_sizing.get("max_leverage", 1.0))
            if target_vol <= 0 or vol_window < 2 or max_lev <= 0:
                raise SpecError("vol_target sizing requires target_vol > 0, vol_window >= 2, max_leverage > 0.")
            sizing = SizingSpec(
                type="vol_target",
                target_vol=target_vol,
                vol_window=vol_window,
                max_leverage=max_lev,
            )
        else:
            raise SpecError(f"Unsupported sizing type '{s_type}'. Expected 'fixed' or 'vol_target'.")

    return StrategySpec(
        name=name,
        slug=slug,
        description=description,
        indicators=indicators,
        entry=entry,
        exit=exit_rule,
        position_mode=position_mode,
        short_entry=short_entry,
        short_exit=short_exit,
        sizing=sizing,
    )


def load_strategy_file(path: str | Path) -> StrategySpec:
    """Load and parse a YAML or JSON strategy spec file."""
    p = Path(path)
    if not p.is_file():
        raise SpecError(f"Strategy spec file not found: {p}")
    text = p.read_text(encoding="utf-8")
    try:
        if p.suffix.lower() == ".json":
            raw = json.loads(text)
        else:
            raw = yaml.safe_load(text)
    except (yaml.YAMLError, json.JSONDecodeError) as exc:
        raise SpecError(f"Failed to parse strategy spec '{p}': {exc}") from exc
    if not isinstance(raw, dict):
        raise SpecError(f"Strategy spec '{p}' must contain a top-level mapping.")
    return parse_strategy_dict(raw)


# --- Strictly Causal Indicator Computation ---


def _apply_shift(series: list[float | None], shift: int) -> list[float | None]:
    if shift == 0:
        return series
    n = len(series)
    return [None] * min(shift, n) + series[: max(0, n - shift)]


def _compute_sma(values: list[float], window: int) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    if window <= 0 or n < window:
        return out
    running = sum(values[:window])
    out[window - 1] = running / window
    for i in range(window, n):
        running += values[i] - values[i - window]
        out[i] = running / window
    return out


def _compute_ema_optional(values: list[float | None], window: int) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    if window <= 0 or n < window:
        return out
    # Find first contiguous block of `window` non-None values
    alpha = 2.0 / (window + 1.0)
    seed_end = -1
    consec = 0
    for i, v in enumerate(values):
        if v is not None:
            consec += 1
            if consec == window:
                seed_end = i
                break
        else:
            consec = 0
    if seed_end < 0:
        return out

    seed_slice = [float(values[j]) for j in range(seed_end - window + 1, seed_end + 1)]  # type: ignore[arg-type]
    prev = sum(seed_slice) / window
    out[seed_end] = prev
    for i in range(seed_end + 1, n):
        v = values[i]
        if v is None:
            out[i] = None
        else:
            prev = alpha * v + (1.0 - alpha) * prev
            out[i] = prev
    return out


def _compute_rsi(values: list[float], window: int) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    if n <= window:
        return out

    gains: list[float] = [0.0] * n
    losses: list[float] = [0.0] * n
    for i in range(1, n):
        delta = values[i] - values[i - 1]
        if delta > 0:
            gains[i] = delta
        else:
            losses[i] = -delta

    avg_gain = sum(gains[1 : window + 1]) / window
    avg_loss = sum(losses[1 : window + 1]) / window

    def _to_rsi(ag: float, al: float) -> float:
        if al <= 1e-15:
            return 100.0 if ag > 1e-15 else 50.0
        rs = ag / al
        return 100.0 - (100.0 / (1.0 + rs))

    out[window] = _to_rsi(avg_gain, avg_loss)
    for i in range(window + 1, n):
        avg_gain = (avg_gain * (window - 1) + gains[i]) / window
        avg_loss = (avg_loss * (window - 1) + losses[i]) / window
        out[i] = _to_rsi(avg_gain, avg_loss)
    return out


def _compute_donchian(values: list[float], window: int, high: bool) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    if n < window:
        return out
    fn = max if high else min
    for i in range(window - 1, n):
        out[i] = fn(values[i - window + 1 : i + 1])
    return out


def _compute_zscore(values: list[float], window: int) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    if n < window or window < 2:
        return out
    for i in range(window - 1, n):
        sl = values[i - window + 1 : i + 1]
        mean = sum(sl) / window
        var = sum((x - mean) ** 2 for x in sl) / (window - 1)
        std = math.sqrt(var)
        out[i] = None if std <= 1e-12 else (values[i] - mean) / std
    return out


def _compute_roc(values: list[float], window: int) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    for i in range(window, n):
        prev = values[i - window]
        out[i] = None if abs(prev) <= 1e-15 else (values[i] / prev) - 1.0
    return out


def compute_annualized_vol(values: list[float], window: int, annualization: int) -> list[float | None]:
    """Strictly causal rolling annualized volatility of daily simple returns."""
    n = len(values)
    out: list[float | None] = [None] * n
    if n <= window or window < 2:
        return out
    rets: list[float] = [0.0] * n
    for i in range(1, n):
        prev = values[i - 1]
        rets[i] = (values[i] / prev - 1.0) if prev > 0 else 0.0
    scale = math.sqrt(float(annualization))
    for i in range(window, n):
        sl = rets[i - window + 1 : i + 1]
        mean = sum(sl) / window
        var = sum((r - mean) ** 2 for r in sl) / (window - 1)
        out[i] = math.sqrt(var) * scale
    return out


def compute_indicator_series(
    spec: StrategySpec,
    bars: tuple[Bar, ...] | list[Bar],
    annualization: int = 252,
) -> dict[str, list[float | None]]:
    """Compute all base bar fields and indicator series strictly causally."""
    sources: dict[str, list[float]] = {
        "open": [b.open for b in bars],
        "high": [b.high for b in bars],
        "low": [b.low for b in bars],
        "close": [b.close for b in bars],
        "volume": [b.volume for b in bars],
    }
    series_map: dict[str, list[float | None]] = {
        k: list(v) for k, v in sources.items()
    }

    for name, ind in spec.indicators.items():
        src = sources[ind.source]
        if ind.type == "sma":
            raw = _compute_sma(src, ind.window)
            series_map[name] = _apply_shift(raw, ind.shift)
        elif ind.type == "ema":
            raw = _compute_ema_optional(list(src), ind.window)
            series_map[name] = _apply_shift(raw, ind.shift)
        elif ind.type == "rsi":
            raw = _compute_rsi(src, ind.window)
            series_map[name] = _apply_shift(raw, ind.shift)
        elif ind.type == "donchian_high":
            raw = _compute_donchian(src, ind.window, high=True)
            series_map[name] = _apply_shift(raw, ind.shift)
        elif ind.type == "donchian_low":
            raw = _compute_donchian(src, ind.window, high=False)
            series_map[name] = _apply_shift(raw, ind.shift)
        elif ind.type == "zscore":
            raw = _compute_zscore(src, ind.window)
            series_map[name] = _apply_shift(raw, ind.shift)
        elif ind.type == "roc":
            raw = _compute_roc(src, ind.window)
            series_map[name] = _apply_shift(raw, ind.shift)
        elif ind.type == "vol":
            ann = ind.annualization or annualization
            raw = compute_annualized_vol(src, ind.window, ann)
            series_map[name] = _apply_shift(raw, ind.shift)
        elif ind.type == "macd":
            fast_ema = _compute_ema_optional(list(src), ind.fast)
            slow_ema = _compute_ema_optional(list(src), ind.slow)
            line: list[float | None] = [
                (f - s) if (f is not None and s is not None) else None
                for f, s in zip(fast_ema, slow_ema)
            ]
            sig = _compute_ema_optional(line, ind.signal)
            hist: list[float | None] = [
                (l_v - s_v) if (l_v is not None and s_v is not None) else None
                for l_v, s_v in zip(line, sig)
            ]
            line_s = _apply_shift(line, ind.shift)
            sig_s = _apply_shift(sig, ind.shift)
            hist_s = _apply_shift(hist, ind.shift)
            series_map[f"{name}.line"] = line_s
            series_map[f"{name}.signal"] = sig_s
            series_map[f"{name}.hist"] = hist_s
            series_map[name] = {"line": line_s, "signal": sig_s, "hist": hist_s}[ind.output]

    return series_map


def _eval_operand(operand: Any, series_map: dict[str, list[float | None]], idx: int) -> float | None:
    if isinstance(operand, (int, float)):
        return float(operand)
    m = _LAG_CALL_RE.match(operand.strip())
    if m:
        ref_name = m.group(1)
        lag_val = int(m.group(2))
        target_idx = idx - lag_val
        if target_idx < 0:
            return None
        return series_map[ref_name][target_idx]
    return series_map[operand][idx]


def evaluate_rule(rule: dict[str, Any], series_map: dict[str, list[float | None]], idx: int) -> bool:
    """Evaluate a declarative boolean rule strictly at bar index `idx`."""
    op, arg = next(iter(rule.items()))
    if op == "all":
        return all(evaluate_rule(child, series_map, idx) for child in arg)
    if op == "any":
        return any(evaluate_rule(child, series_map, idx) for child in arg)
    if op == "not":
        return not evaluate_rule(arg, series_map, idx)

    lhs = _eval_operand(arg[0], series_map, idx)
    rhs = _eval_operand(arg[1], series_map, idx)
    if lhs is None or rhs is None:
        return False

    if op == "gt":
        return lhs > rhs
    if op == "gte":
        return lhs >= rhs
    if op == "lt":
        return lhs < rhs
    if op == "lte":
        return lhs <= rhs
    if op == "eq":
        return abs(lhs - rhs) <= 1e-12
    if op in {"crosses_above", "crosses_below"}:
        if idx == 0:
            return False
        prev_lhs = _eval_operand(arg[0], series_map, idx - 1)
        prev_rhs = _eval_operand(arg[1], series_map, idx - 1)
        if prev_lhs is None or prev_rhs is None:
            return False
        if op == "crosses_above":
            return prev_lhs <= prev_rhs and lhs > rhs
        return prev_lhs >= prev_rhs and lhs < rhs
    return False


def _indicator_warmup_bars(ind: IndicatorSpec) -> int:
    if ind.type == "macd":
        # Seed fast/slow/signal EMAs with extra bars for convergence
        return max(ind.slow + ind.signal, (ind.slow + ind.signal) * 3) + ind.shift
    if ind.type == "ema":
        return max(ind.window, ind.window * 3) + ind.shift
    if ind.type == "rsi":
        # Wilder smoothing converges cleanly after ~5x window bars
        return max(ind.window, ind.window * 5) + ind.shift
    if ind.type in {"roc", "vol"}:
        return ind.window + ind.shift
    return max(0, ind.window - 1) + ind.shift


def _rule_warmup_bars(node: dict[str, Any], ind_warmups: dict[str, int]) -> int:
    op, arg = next(iter(node.items()))
    if op in {"all", "any"}:
        return max((_rule_warmup_bars(child, ind_warmups) for child in arg), default=0)
    if op == "not":
        return _rule_warmup_bars(arg, ind_warmups)

    cross_extra = 1 if op in {"crosses_above", "crosses_below"} else 0
    best = 0
    for operand in arg:
        if isinstance(operand, str):
            m = _LAG_CALL_RE.match(operand.strip())
            if m:
                ref_name, lag_val = m.group(1), int(m.group(2))
                base_ref = ref_name.split(".", 1)[0]
                best = max(best, ind_warmups.get(base_ref, 0) + lag_val + cross_extra)
            else:
                base_ref = operand.split(".", 1)[0]
                best = max(best, ind_warmups.get(base_ref, 0) + cross_extra)
    return best


def required_warmup_bars(spec: StrategySpec) -> int:
    """Return pre-start trading bars required so all indicators/rules are ready on day 1."""
    ind_warmups = {name: _indicator_warmup_bars(ind) for name, ind in spec.indicators.items()}
    needed = max(ind_warmups.values(), default=0)
    if spec.sizing.type == "vol_target":
        needed = max(needed, spec.sizing.vol_window)
    for rule in (spec.entry, spec.exit, spec.short_entry, spec.short_exit):
        if rule is not None:
            needed = max(needed, _rule_warmup_bars(rule, ind_warmups))
    # +2 bars so the bar preceding evaluation start can also produce a causal signal
    return needed + 2 if needed > 0 else 0
