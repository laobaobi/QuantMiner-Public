"""Trade-market policy. Historical queries retain all exchanges."""

from quantminer.data import canonical

TRADING_MARKETS = frozenset({"SH", "SZ"})


def in_trading_scope(symbol: str) -> bool:
    """Market filter only. Listing, liquidity and suspension checks are separate."""
    return canonical(symbol).split(".")[1] in TRADING_MARKETS


def require_trading_scope(symbols: list[str]) -> None:
    """Reject the whole rebalance rather than implicitly reallocating its weights."""
    blocked = [symbol for symbol in symbols if not in_trading_scope(symbol)]
    if blocked:
        raise ValueError(f"Outside trading markets: {blocked}")
