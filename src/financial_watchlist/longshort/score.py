"""
Voto tecnico da 0 a 7 per tutti i titoli insieme.

Sono le stesse sette condizioni di signals.build_conditions, calcolate su
tabelle date x ticker invece che su un titolo alla volta.
"""

import pandas as pd

VOTO_MASSIMO = 7


def rsi_table(close: pd.DataFrame, window: int = 14) -> pd.DataFrame:
    delta = close.diff()
    options = {"alpha": 1 / window, "min_periods": window, "adjust": False}

    gain = delta.clip(lower=0).ewm(**options).mean()
    loss = (-delta.clip(upper=0)).ewm(**options).mean()
    rsi = 100 - 100 / (1 + gain / loss)

    # Prezzo fermo: né guadagni né perdite.
    return rsi.mask((gain == 0) & (loss == 0), 50.0)


def technical_scores(close: pd.DataFrame) -> pd.DataFrame:
    """Voto di ogni titolo in ogni seduta; NaN se i dati non bastano."""

    close = close.ffill(limit=5)
    sma20, sma50, sma200 = (
        close.rolling(n, min_periods=n).mean() for n in (20, 50, 200)
    )
    rsi = rsi_table(close)
    macd = (
        close.ewm(span=12, adjust=False).mean()
        - close.ewm(span=26, adjust=False).mean()
    )
    signal = macd.ewm(span=9, adjust=False).mean()

    conditions = (
        close > sma20,
        close > sma50,
        sma50 > sma200,
        close > sma200,
        macd > signal,
        (rsi >= 45) & (rsi <= 68),
        rsi > rsi.shift(1),
    )
    score = sum(c.astype(float) for c in conditions)

    return score.where(sma200.notna() & rsi.shift(1).notna())
