"""strategy-audit: Test any trading hunch on real historical data in 30 seconds."""

from __future__ import annotations

__version__ = "0.1.0"

DISCLOSURE = "Simulated Historical & Paper-Trading Research — Not Investment Advice"

RIVUS_LINKS: dict[str, str] = {
    "playground": "https://rivus.global/playground/",
    "research_hub": "https://rivus.global/research/",
    "opening_range_breakout_spy": "https://rivus.global/research/opening-range-breakout-spy/",
    "sma_200_spy_vs_btc": "https://rivus.global/research/200-day-moving-average-spy-vs-btc/",
    "crypto_perp_funding_carry": "https://rivus.global/research/crypto-perp-funding-carry/",
    "polymarket_15m_oos_gate": "https://rivus.global/research/polymarket-15m-crypto-oos-gate/",
    "app": "https://app.rivus.global",
    "mcp_plugin": "https://github.com/rivusglobal/rivus-mcp-plugin",
    "mcp_endpoint": "https://mcp.rivus.global/mcp",
}

__all__ = ["__version__", "DISCLOSURE", "RIVUS_LINKS"]
