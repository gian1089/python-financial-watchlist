"""
Regole di ingresso, separate per long e short.

LONG   mercato VERDE, prezzo > SMA50 > SMA200, più forte dell'indice
       negli ultimi 63 giorni, prezzo non troppo sopra la SMA20.
SHORT  mercato ROSSO, prezzo < SMA50 < SMA200, più debole dell'indice
       negli ultimi 63 giorni, prezzo non troppo sotto la SMA20.

Ogni valore usa solo dati fino alla seduta del segnale: l'ingresso
avviene all'apertura della seduta successiva.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from financial_watchlist.longshort.market import Prices
from financial_watchlist.longshort.params import LONG, SHORT

SEDUTE_FORZA = 63

# Distanza minima, in frazione, tra indice e SMA50 e tra SMA50 e SMA200.
FASCIA_NEUTRA = 0.005

VERDE, GIALLO, ROSSO = 1, 0, -1
REGIME_NOMI = {VERDE: "VERDE", GIALLO: "GIALLO", ROSSO: "ROSSO"}


@dataclass
class Features:
    sma20: pd.DataFrame
    sma50: pd.DataFrame
    sma200: pd.DataFrame
    atr: pd.DataFrame
    forza: pd.DataFrame
    estensione: pd.DataFrame
    regime: pd.Series


def _sma(data, window: int):
    return data.rolling(window, min_periods=window).mean()


def average_true_range(prices: Prices, window: int = 14) -> pd.DataFrame:
    previous = prices.close.ffill().shift(1)

    ranges = np.fmax(
        (prices.high - prices.low).to_numpy(),
        np.fmax(
            (prices.high - previous).abs().to_numpy(),
            (prices.low - previous).abs().to_numpy(),
        ),
    )

    table = pd.DataFrame(ranges, prices.close.index, prices.close.columns)

    return table.ewm(alpha=1 / window, min_periods=window, adjust=False).mean()


def market_regime(index: pd.Series) -> pd.Series:
    """
    Termometro di mercato calcolato sull'indice.

    Quando indice e medie quasi coincidono bastano pochi punti per passare
    da VERDE a ROSSO da un giorno all'altro: dentro la fascia neutra il
    mercato è GIALLO e non partono segnali.
    """

    sma50, sma200 = _sma(index, 50), _sma(index, 200)
    price_gap, trend_gap = index / sma50 - 1, sma50 / sma200 - 1

    regime = pd.Series(GIALLO, index=index.index)
    regime[(price_gap > FASCIA_NEUTRA) & (trend_gap > FASCIA_NEUTRA)] = VERDE
    regime[(price_gap < -FASCIA_NEUTRA) & (trend_gap < -FASCIA_NEUTRA)] = ROSSO

    return regime


def compute_features(prices: Prices) -> Features:
    close = prices.close.ffill(limit=5)
    atr = average_true_range(prices)
    sma20 = _sma(close, 20)

    index_change = prices.index / prices.index.shift(SEDUTE_FORZA)

    return Features(
        sma20=sma20,
        sma50=_sma(close, 50),
        sma200=_sma(close, 200),
        atr=atr,
        forza=(close / close.shift(SEDUTE_FORZA)).sub(index_change, axis=0),
        estensione=(close - sma20) / atr,
        regime=market_regime(prices.index),
    )


def entry_signals(
    prices: Prices,
    features: Features,
    side: str,
    max_extension: float,
) -> pd.DataFrame:
    """Tabella date x ticker: True dove scatta il segnale."""

    close, f = prices.close, features

    if side == LONG:
        market_ok = f.regime == VERDE
        signal = (
            (close > f.sma50)
            & (f.sma50 > f.sma200)
            & (f.forza > 0)
            & (f.estensione <= max_extension)
        )
    elif side == SHORT:
        market_ok = f.regime == ROSSO
        signal = (
            (close < f.sma50)
            & (f.sma50 < f.sma200)
            & (f.forza < 0)
            & (f.estensione >= -max_extension)
        )
    else:
        raise ValueError(f"Lato non previsto: {side}")

    return signal.mul(market_ok.astype(bool), axis=0).astype(bool)
