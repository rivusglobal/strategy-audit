"""Public daily OHLCV market data fetcher with disk caching.

Fetches real historical daily bars from:
- Yahoo Finance v8 chart JSON for US equities / ETFs (and crypto fallback)
- Binance public vision klines API for crypto pairs (BTC-USD -> BTCUSDT, etc.)

Never fabricates synthetic data: raises DataFetchError loudly if data cannot be fetched.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"

YAHOO_CHART_HOSTS = (
    "https://query1.finance.yahoo.com",
    "https://query2.finance.yahoo.com",
)

YAHOO_CHART_URL = (
    "{host}/v8/finance/chart/{symbol}"
    "?period1={period1}&period2={period2}&interval=1d"
)

BINANCE_KLINES_URL = (
    "https://data-api.binance.vision/api/v3/klines"
    "?symbol={symbol}&interval=1d&startTime={start_ms}&endTime={end_ms}&limit=1000"
)

DEFAULT_TIMEOUT_SECONDS = 20
MIN_BARS_REQUIRED = 20


class DataFetchError(RuntimeError):
    """Raised when real historical market data cannot be retrieved or validated."""


@dataclass(frozen=True)
class Bar:
    """Single daily OHLCV bar."""

    date: str  # YYYY-MM-DD (UTC)
    open: float
    high: float
    low: float
    close: float
    volume: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Bar:
        return cls(
            date=str(raw["date"]),
            open=float(raw["open"]),
            high=float(raw["high"]),
            low=float(raw["low"]),
            close=float(raw["close"]),
            volume=float(raw.get("volume", 0.0)),
        )


@dataclass(frozen=True)
class MarketData:
    """Historical daily bar series with provenance metadata."""

    symbol: str
    canonical_symbol: str
    asset_class: str  # "equity" or "crypto"
    source: str  # "yahoo", "binance", or "csv"
    bars: tuple[Bar, ...]
    eval_start_date: str | None = None

    @property
    def annualization_factor(self) -> int:
        return 365 if self.asset_class == "crypto" else 252

    @property
    def default_fee_bps(self) -> float:
        return 5.0 if self.asset_class == "crypto" else 2.0


def get_cache_dir() -> Path:
    override = os.environ.get("STRATEGY_AUDIT_CACHE_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".cache" / "strategy-audit"


def _parse_iso_date(value: str, label: str) -> dt.date:
    try:
        return dt.date.fromisoformat(value.strip())
    except ValueError as exc:
        raise DataFetchError(f"Invalid {label} date '{value}'. Expected YYYY-MM-DD.") from exc


def classify_symbol(symbol: str) -> tuple[str, str, str | None]:
    """Classify symbol as equity or crypto and derive Binance pair if crypto.

    Returns (normalized_symbol, asset_class, binance_pair_or_none).
    """
    cleaned = symbol.strip().upper()
    if not cleaned:
        raise DataFetchError("Symbol cannot be empty.")

    # Crypto formats: BTC-USD, ETH-USDT, BTCUSDT, SOL-USD, etc.
    if cleaned.endswith("-USD"):
        base = cleaned[:-4]
        if base and base.isalnum():
            return cleaned, "crypto", f"{base}USDT"
    if cleaned.endswith("-USDT"):
        base = cleaned[:-5]
        if base and base.isalnum():
            return f"{base}-USD", "crypto", f"{base}USDT"
    if cleaned.endswith("USDT") and len(cleaned) > 4 and cleaned.isalnum():
        base = cleaned[:-4]
        return f"{base}-USD", "crypto", cleaned

    return cleaned, "equity", None


def _http_get_json(url: str, timeout: int = DEFAULT_TIMEOUT_SECONDS) -> Any:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            payload = resp.read().decode("utf-8")
            if status >= 400:
                raise DataFetchError(f"HTTP {status} fetching {url}")
            return json.loads(payload)
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="ignore")[:240]
        except Exception:
            pass
        raise DataFetchError(f"HTTP {exc.code} fetching {url}: {body or exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise DataFetchError(f"Network error fetching {url}: {exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise DataFetchError(f"Invalid JSON response from {url}: {exc}") from exc


def _is_valid_price(val: Any) -> bool:
    if val is None:
        return False
    try:
        f = float(val)
    except (TypeError, ValueError):
        return False
    return math.isfinite(f) and f > 0.0


def parse_yahoo_chart_payload(
    payload: dict[str, Any],
    start_date: str,
    end_date: str,
) -> list[Bar]:
    """Parse Yahoo Finance v8 chart JSON into split/dividend-adjusted daily Bars."""
    chart = payload.get("chart")
    if not isinstance(chart, dict):
        raise DataFetchError("Yahoo Finance response missing 'chart' object.")
    if chart.get("error"):
        err = chart["error"]
        msg = err.get("description") if isinstance(err, dict) else str(err)
        raise DataFetchError(f"Yahoo Finance returned an error: {msg}")

    results = chart.get("result")
    if not results or not isinstance(results, list):
        raise DataFetchError("Yahoo Finance returned no chart results.")

    series = results[0]
    timestamps = series.get("timestamp") or []
    indicators = series.get("indicators") or {}
    quote_list = indicators.get("quote") or []
    if not timestamps or not quote_list:
        raise DataFetchError("Yahoo Finance response contains no OHLCV bars.")

    quote = quote_list[0] or {}
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    volumes = quote.get("volume") or []

    adj_list = indicators.get("adjclose") or []
    adjcloses = (adj_list[0] or {}).get("adjclose") if adj_list else None

    by_date: dict[str, Bar] = {}
    n = min(len(timestamps), len(opens), len(highs), len(lows), len(closes))
    for i in range(n):
        ts = timestamps[i]
        o, h, l, c = opens[i], highs[i], lows[i], closes[i]
        if ts is None or not (_is_valid_price(o) and _is_valid_price(h) and _is_valid_price(l) and _is_valid_price(c)):
            continue
        o_f, h_f, l_f, c_f = float(o), float(h), float(l), float(c)
        ratio = 1.0
        if adjcloses is not None and i < len(adjcloses) and _is_valid_price(adjcloses[i]):
            adj_f = float(adjcloses[i])
            ratio = adj_f / c_f
            if not (math.isfinite(ratio) and ratio > 0.0):
                ratio = 1.0

        bar_date = dt.datetime.fromtimestamp(int(ts), tz=dt.timezone.utc).date().isoformat()
        if bar_date < start_date or bar_date > end_date:
            continue

        vol_val = volumes[i] if i < len(volumes) and volumes[i] is not None else 0.0
        try:
            v_f = max(0.0, float(vol_val))
        except (TypeError, ValueError):
            v_f = 0.0

        by_date[bar_date] = Bar(
            date=bar_date,
            open=o_f * ratio,
            high=h_f * ratio,
            low=l_f * ratio,
            close=c_f * ratio,
            volume=v_f,
        )

    return [by_date[d] for d in sorted(by_date)]


def fetch_yahoo_bars(symbol: str, start_date: str, end_date: str) -> list[Bar]:
    """Fetch adjusted daily bars from Yahoo Finance v8 chart JSON."""
    start_d = _parse_iso_date(start_date, "start")
    end_d = _parse_iso_date(end_date, "end")
    # Pad period2 by 2 days so inclusive end_date is captured across UTC offsets.
    p1 = int(dt.datetime(start_d.year, start_d.month, start_d.day, tzinfo=dt.timezone.utc).timestamp())
    p2_dt = dt.datetime(end_d.year, end_d.month, end_d.day, tzinfo=dt.timezone.utc) + dt.timedelta(days=2)
    p2 = int(p2_dt.timestamp())

    encoded = urllib.parse.quote(symbol, safe="")
    last_err: DataFetchError | None = None
    for idx, host in enumerate(YAHOO_CHART_HOSTS):
        url = YAHOO_CHART_URL.format(host=host, symbol=encoded, period1=p1, period2=p2)
        try:
            payload = _http_get_json(url)
            return parse_yahoo_chart_payload(payload, start_date=start_date, end_date=end_date)
        except DataFetchError as exc:
            last_err = exc
            if idx + 1 < len(YAHOO_CHART_HOSTS):
                time.sleep(0.5)
    assert last_err is not None
    raise last_err


def parse_binance_klines_payload(
    rows: list[Any],
    start_date: str,
    end_date: str,
    now_ms: int | None = None,
) -> list[Bar]:
    """Parse Binance /api/v3/klines daily candles into Bar objects."""
    if not isinstance(rows, list):
        raise DataFetchError("Binance Vision response was not a JSON array.")

    cutoff_ms = now_ms if now_ms is not None else int(dt.datetime.now(tz=dt.timezone.utc).timestamp() * 1000)
    by_date: dict[str, Bar] = {}

    for row in rows:
        if not isinstance(row, list) or len(row) < 7:
            continue
        open_ms = int(row[0])
        close_ms = int(row[6])
        # Exclude in-progress candle that has not closed yet.
        if close_ms > cutoff_ms:
            continue
        o, h, l, c, v = row[1], row[2], row[3], row[4], row[5]
        if not (_is_valid_price(o) and _is_valid_price(h) and _is_valid_price(l) and _is_valid_price(c)):
            continue
        bar_date = dt.datetime.fromtimestamp(open_ms / 1000.0, tz=dt.timezone.utc).date().isoformat()
        if bar_date < start_date or bar_date > end_date:
            continue
        by_date[bar_date] = Bar(
            date=bar_date,
            open=float(o),
            high=float(h),
            low=float(l),
            close=float(c),
            volume=max(0.0, float(v)),
        )

    return [by_date[d] for d in sorted(by_date)]


def fetch_binance_bars(binance_symbol: str, start_date: str, end_date: str) -> list[Bar]:
    """Fetch paginated daily klines from Binance public vision API."""
    start_d = _parse_iso_date(start_date, "start")
    end_d = _parse_iso_date(end_date, "end")
    start_ms = int(dt.datetime(start_d.year, start_d.month, start_d.day, tzinfo=dt.timezone.utc).timestamp() * 1000)
    end_dt = dt.datetime(end_d.year, end_d.month, end_d.day, 23, 59, 59, tzinfo=dt.timezone.utc)
    end_ms = int(end_dt.timestamp() * 1000)

    all_rows: list[Any] = []
    cursor_ms = start_ms
    encoded = urllib.parse.quote(binance_symbol, safe="")

    # Paginate 1000 daily bars per request.
    for _ in range(25):
        if cursor_ms > end_ms:
            break
        url = BINANCE_KLINES_URL.format(symbol=encoded, start_ms=cursor_ms, end_ms=end_ms)
        batch = _http_get_json(url)
        if not isinstance(batch, list) or not batch:
            break
        all_rows.extend(batch)
        last_open_ms = int(batch[-1][0])
        next_cursor = last_open_ms + 86_400_000
        if next_cursor <= cursor_ms or len(batch) < 1000:
            break
        cursor_ms = next_cursor

    return parse_binance_klines_payload(all_rows, start_date=start_date, end_date=end_date)


def _cache_path(symbol: str, start_date: str, end_date: str) -> Path:
    safe_sym = re.sub(r"[^A-Za-z0-9._-]+", "_", symbol.upper())
    return get_cache_dir() / f"{safe_sym}_{start_date}_{end_date}.json"


def _load_cache(path: Path) -> MarketData | None:
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        bars = tuple(Bar.from_dict(b) for b in raw["bars"])
        if len(bars) < MIN_BARS_REQUIRED:
            return None
        return MarketData(
            symbol=str(raw["symbol"]),
            canonical_symbol=str(raw["canonical_symbol"]),
            asset_class=str(raw["asset_class"]),
            source=str(raw["source"]),
            bars=bars,
        )
    except Exception:
        return None


def _save_cache(path: Path, data: MarketData) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "symbol": data.symbol,
            "canonical_symbol": data.canonical_symbol,
            "asset_class": data.asset_class,
            "source": data.source,
            "bars": [b.to_dict() for b in data.bars],
        }
        path.write_text(json.dumps(payload), encoding="utf-8")
    except OSError:
        # Cache write failure should never crash an audit.
        pass


def compute_warmup_calendar_days(warmup_bars: int, asset_class: str) -> int:
    """Convert required trading-bar lookback into calendar days for pre-start fetching."""
    if warmup_bars <= 0:
        return 0
    if asset_class == "crypto":
        return warmup_bars + 15
    # Equities have ~252 trading days per 365 calendar days (~1.45x); 1.6x + 15d covers holidays safely.
    return max(30, int(math.ceil(warmup_bars * 1.6)) + 15)


def _normalize_csv_header(raw: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", raw.strip().lower()).strip("_")


def _parse_csv_date(raw: str, row_num: int, path: Path) -> str:
    val = raw.strip()
    if not val:
        raise DataFetchError(f"Empty date on CSV row {row_num} in '{path}'.")
    # ISO date or ISO datetime prefix (YYYY-MM-DD...)
    if len(val) >= 10 and val[4] == "-" and val[7] == "-":
        date_part = val[:10]
        if len(val) == 10 or val[10] in {"T", "t", " "}:
            try:
                return dt.date.fromisoformat(date_part).isoformat()
            except ValueError as exc:
                raise DataFetchError(
                    f"Invalid date '{val}' on CSV row {row_num} in '{path}'. Expected YYYY-MM-DD."
                ) from exc
    # Unix epoch seconds or milliseconds
    try:
        num = float(val)
    except ValueError as exc:
        raise DataFetchError(
            f"Invalid date '{val}' on CSV row {row_num} in '{path}'. Expected YYYY-MM-DD or Unix timestamp."
        ) from exc
    if not math.isfinite(num):
        raise DataFetchError(f"Non-finite timestamp '{val}' on CSV row {row_num} in '{path}'.")
    ts_sec = num / 1000.0 if abs(num) >= 1e11 else num
    try:
        return dt.datetime.fromtimestamp(ts_sec, tz=dt.timezone.utc).date().isoformat()
    except (OverflowError, OSError, ValueError) as exc:
        raise DataFetchError(
            f"Out-of-range timestamp '{val}' on CSV row {row_num} in '{path}'."
        ) from exc


def load_csv_market_data(
    csv_path: str | Path,
    symbol: str | None = None,
    start: str | None = None,
    end: str | None = None,
) -> MarketData:
    """Load daily OHLCV bars from a local CSV file with strict validation.

    Rows before `start` are retained as causal pre-start warmup bars, while
    `eval_start_date` marks where evaluation metrics and Buy & Hold begin.
    """
    path = Path(csv_path)
    if not path.is_file():
        raise DataFetchError(f"CSV data file not found: '{path}'.")

    start_iso = _parse_iso_date(start, "start").isoformat() if start else None
    end_iso = _parse_iso_date(end, "end").isoformat() if end else None
    if start_iso and end_iso and end_iso <= start_iso:
        raise DataFetchError(f"End date ({end_iso}) must be after start date ({start_iso}).")

    try:
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            if not reader.fieldnames:
                raise DataFetchError(f"CSV file '{path}' is empty or missing a header row.")

            norm_to_raw: dict[str, str] = {}
            for raw_hdr in reader.fieldnames:
                if raw_hdr is None:
                    continue
                norm = _normalize_csv_header(raw_hdr)
                if norm and norm not in norm_to_raw:
                    norm_to_raw[norm] = raw_hdr

            date_col = next(
                (norm_to_raw[c] for c in ("date", "timestamp", "datetime", "time") if c in norm_to_raw),
                None,
            )
            open_col = norm_to_raw.get("open")
            high_col = norm_to_raw.get("high")
            low_col = norm_to_raw.get("low")
            close_col = norm_to_raw.get("close")
            adj_col = next(
                (norm_to_raw[c] for c in ("adj_close", "adjclose", "adjusted_close") if c in norm_to_raw),
                None,
            )
            vol_col = next((norm_to_raw[c] for c in ("volume", "vol") if c in norm_to_raw), None)

            missing: list[str] = []
            if date_col is None:
                missing.append("date/timestamp")
            for req_name, req_col in (("open", open_col), ("high", high_col), ("low", low_col), ("close", close_col)):
                if req_col is None:
                    missing.append(req_name)
            if missing:
                found = ", ".join(h for h in reader.fieldnames if h)
                raise DataFetchError(
                    f"CSV '{path}' missing required column(s): {', '.join(missing)}. Found columns: {found}"
                )

            assert date_col and open_col and high_col and low_col and close_col
            by_date: dict[str, Bar] = {}
            for row_num, row in enumerate(reader, start=2):
                if not any((v or "").strip() for v in row.values() if isinstance(v, str)):
                    continue
                bar_date = _parse_csv_date(str(row.get(date_col) or ""), row_num, path)
                if bar_date in by_date:
                    raise DataFetchError(
                        f"Duplicate date '{bar_date}' on CSV row {row_num} in '{path}'. Dates must be unique."
                    )

                raw_o = (row.get(open_col) or "").strip()
                raw_h = (row.get(high_col) or "").strip()
                raw_l = (row.get(low_col) or "").strip()
                raw_c = (row.get(close_col) or "").strip()
                for col_label, raw_val in (("open", raw_o), ("high", raw_h), ("low", raw_l), ("close", raw_c)):
                    if not _is_valid_price(raw_val):
                        raise DataFetchError(
                            f"Invalid {col_label} value '{raw_val}' on CSV row {row_num} ({bar_date}) in '{path}'."
                        )

                o_f, h_f, l_f, c_f = float(raw_o), float(raw_h), float(raw_l), float(raw_c)
                ratio = 1.0
                if adj_col is not None:
                    raw_adj = (row.get(adj_col) or "").strip()
                    if raw_adj:
                        if not _is_valid_price(raw_adj):
                            raise DataFetchError(
                                f"Invalid adj close value '{raw_adj}' on CSV row {row_num} ({bar_date}) in '{path}'."
                            )
                        adj_f = float(raw_adj)
                        ratio = adj_f / c_f
                        if not (math.isfinite(ratio) and ratio > 0.0):
                            ratio = 1.0

                v_f = 0.0
                if vol_col is not None:
                    raw_vol = (row.get(vol_col) or "").strip()
                    if raw_vol:
                        try:
                            v_f = float(raw_vol)
                        except ValueError as exc:
                            raise DataFetchError(
                                f"Invalid volume value '{raw_vol}' on CSV row {row_num} ({bar_date}) in '{path}'."
                            ) from exc
                        if not math.isfinite(v_f) or v_f < 0.0:
                            raise DataFetchError(
                                f"Invalid volume value '{raw_vol}' on CSV row {row_num} ({bar_date}) in '{path}'."
                            )

                by_date[bar_date] = Bar(
                    date=bar_date,
                    open=o_f * ratio,
                    high=h_f * ratio,
                    low=l_f * ratio,
                    close=c_f * ratio,
                    volume=v_f,
                )
    except OSError as exc:
        raise DataFetchError(f"Unable to read CSV file '{path}': {exc}") from exc

    if not by_date:
        raise DataFetchError(f"CSV file '{path}' contains no OHLCV price rows.")

    all_bars = [by_date[d] for d in sorted(by_date)]
    if end_iso is not None:
        all_bars = [b for b in all_bars if b.date <= end_iso]

    eval_bars = [b for b in all_bars if start_iso is None or b.date >= start_iso]
    if not eval_bars:
        rng = f"{start_iso or 'start'} to {end_iso or 'end'}"
        raise DataFetchError(f"CSV '{path}' contains no bars in requested date range ({rng}).")
    if len(eval_bars) < MIN_BARS_REQUIRED:
        raise DataFetchError(
            f"CSV '{path}' has only {len(eval_bars)} bars in evaluation range "
            f"(minimum {MIN_BARS_REQUIRED} required)."
        )

    raw_sym = (symbol.strip() if symbol and symbol.strip() else path.stem.strip()) or "CSV"
    canonical, asset_class, _ = classify_symbol(raw_sym)

    return MarketData(
        symbol=raw_sym.upper(),
        canonical_symbol=canonical,
        asset_class=asset_class,
        source="csv",
        bars=tuple(all_bars),
        eval_start_date=start_iso,
    )


def fetch_market_data(
    symbol: str,
    start: str = "2019-01-01",
    end: str | None = None,
    no_cache: bool = False,
    warmup_bars: int = 0,
) -> MarketData:
    """Fetch real daily OHLCV market data for an equity, ETF, or crypto symbol.

    When `warmup_bars > 0`, fetches additional pre-start bars so rolling indicators
    are warmed up on day 1 of the requested `start`..`end` evaluation window.
    """
    start_d = _parse_iso_date(start, "start")
    end_d = _parse_iso_date(end, "end") if end else dt.datetime.now(tz=dt.timezone.utc).date()
    if end_d <= start_d:
        raise DataFetchError(f"End date ({end_d.isoformat()}) must be after start date ({start_d.isoformat()}).")

    start_iso = start_d.isoformat()
    end_iso = end_d.isoformat()
    canonical, asset_class, binance_pair = classify_symbol(symbol)

    warmup_days = compute_warmup_calendar_days(warmup_bars, asset_class)
    fetch_start_iso = (start_d - dt.timedelta(days=warmup_days)).isoformat() if warmup_days > 0 else start_iso
    eval_start_date = start_iso if warmup_days > 0 else None

    cpath = _cache_path(canonical, fetch_start_iso, end_iso)
    if not no_cache:
        cached = _load_cache(cpath)
        if cached is not None:
            eval_count = sum(1 for b in cached.bars if b.date >= start_iso)
            if eval_count >= MIN_BARS_REQUIRED:
                return MarketData(
                    symbol=cached.symbol,
                    canonical_symbol=cached.canonical_symbol,
                    asset_class=cached.asset_class,
                    source=cached.source,
                    bars=cached.bars,
                    eval_start_date=eval_start_date,
                )

    errors: list[str] = []
    bars: list[Bar] = []
    source = ""

    if asset_class == "crypto" and binance_pair:
        try:
            bars = fetch_binance_bars(binance_pair, fetch_start_iso, end_iso)
            source = "binance"
        except DataFetchError as exc:
            errors.append(f"Binance Vision ({binance_pair}): {exc}")

        if sum(1 for b in bars if b.date >= start_iso) < MIN_BARS_REQUIRED:
            if bars:
                errors.append(
                    f"Binance Vision ({binance_pair}): returned only "
                    f"{sum(1 for b in bars if b.date >= start_iso)} bars in evaluation window."
                )
            try:
                bars = fetch_yahoo_bars(canonical, fetch_start_iso, end_iso)
                source = "yahoo"
            except DataFetchError as exc:
                errors.append(f"Yahoo Finance ({canonical}): {exc}")
    else:
        try:
            bars = fetch_yahoo_bars(canonical, fetch_start_iso, end_iso)
            source = "yahoo"
        except DataFetchError as exc:
            errors.append(f"Yahoo Finance ({canonical}): {exc}")

    eval_count = sum(1 for b in bars if b.date >= start_iso)
    if eval_count < MIN_BARS_REQUIRED:
        detail = "; ".join(errors) if errors else f"only {eval_count} bars available"
        raise DataFetchError(
            f"Unable to fetch sufficient real historical daily data for '{symbol}' "
            f"({start_iso} to {end_iso}): {detail}. "
            f"strategy-audit never fabricates synthetic market data."
        )

    market_data = MarketData(
        symbol=symbol.strip().upper(),
        canonical_symbol=canonical,
        asset_class=asset_class,
        source=source,
        bars=tuple(bars),
        eval_start_date=eval_start_date,
    )
    if not no_cache:
        _save_cache(cpath, market_data)
    return market_data
