"""Shared offline fixtures for strategy-audit unit tests."""

from __future__ import annotations

import datetime as dt
import math

import pytest

from strategy_audit.data import Bar, MarketData


def make_bars(
    n: int = 600,
    start: str = "2020-01-01",
    drift: float = 0.0005,
    amp: float = 0.03,
    gap_bias: float = 0.001,
) -> tuple[Bar, ...]:
    """Deterministic offline price series for unit testing engine/indicators."""
    d0 = dt.date.fromisoformat(start)
    bars: list[Bar] = []
    price = 100.0
    for i in range(n):
        date_str = (d0 + dt.timedelta(days=i)).isoformat()
        # Deterministic smooth oscillation + regime shifts so every indicator triggers
        wave = math.sin(i / 17.0) * amp + math.cos(i / 43.0) * (amp * 0.6)
        open_p = price * (1.0 + gap_bias * math.sin(i / 5.0))
        close_p = max(1.0, price * (1.0 + drift + wave * 0.25))
        high_p = max(open_p, close_p) * 1.012
        low_p = min(open_p, close_p) * 0.988
        bars.append(
            Bar(
                date=date_str,
                open=round(open_p, 6),
                high=round(high_p, 6),
                low=round(low_p, 6),
                close=round(close_p, 6),
                volume=1_000_000.0 + (i % 25) * 10_000.0,
            )
        )
        price = close_p
    return tuple(bars)


@pytest.fixture
def equity_market_data() -> MarketData:
    return MarketData(
        symbol="TEST",
        canonical_symbol="TEST",
        asset_class="equity",
        source="yahoo",
        bars=make_bars(n=600, start="2020-01-01"),
    )


@pytest.fixture
def crypto_market_data() -> MarketData:
    return MarketData(
        symbol="BTC-USD",
        canonical_symbol="BTC-USD",
        asset_class="crypto",
        source="binance",
        bars=make_bars(n=600, start="2020-01-01", drift=0.0009, amp=0.06),
    )
