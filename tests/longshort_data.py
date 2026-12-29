"""Dati sintetici condivisi dai test long e short."""

from datetime import datetime, timezone

import numpy as np
import pandas as pd

from financial_watchlist.longshort.market import MARKETS, build_prices

ORA = datetime(2030, 1, 1, tzinfo=timezone.utc)


def raw_prices(series: dict[str, np.ndarray], start="2015-01-01", spread=0.01):
    """Imita lo scarico di yfinance: colonne (campo, ticker)."""

    size = len(next(iter(series.values())))
    dates = pd.bdate_range(start, periods=size)
    close = pd.DataFrame(series, index=dates, dtype=float)
    opening = close.shift(1).fillna(close.iloc[0])

    return pd.concat(
        {
            "Open": opening,
            "High": np.maximum(opening, close) * (1 + spread),
            "Low": np.minimum(opening, close) * (1 - spread),
            "Close": close,
        },
        axis=1,
    )


def make_prices(stocks: dict[str, np.ndarray], index: np.ndarray, code="US", **kw):
    market = MARKETS[code]

    return build_prices(raw_prices({**stocks, market.indice: index}, **kw), market, ORA)


def trend(days: int, daily: float, start=100.0, noise=0.0, seed=0) -> np.ndarray:
    steps = np.random.default_rng(seed).normal(0, noise, days) if noise else 0.0

    return start * np.exp(np.cumsum(np.full(days, daily) + steps))
