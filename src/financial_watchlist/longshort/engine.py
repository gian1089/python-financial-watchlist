"""
Simulazione di una singola operazione.

È lo stesso codice per la prova sullo storico e per il portafoglio
simulato, così i due risultati sono confrontabili.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from financial_watchlist.longshort.market import Prices
from financial_watchlist.longshort.params import LONG, Costs, SideParams


@dataclass(frozen=True)
class Bars:
    """Sedute valide di un titolo, in array."""

    dates: np.ndarray
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray

    def __len__(self) -> int:
        return len(self.dates)


@dataclass(frozen=True)
class Outcome:
    """Esito di un'operazione; chiusa=False se è ancora in corso."""

    uscita: int
    prezzo: float
    motivo: str
    chiusa: bool


@dataclass(frozen=True)
class Trade:
    ticker: str
    mercato: str
    lato: str
    segnale: pd.Timestamp
    ingresso: pd.Timestamp
    uscita: pd.Timestamp
    prezzo_ingresso: float
    prezzo_uscita: float
    stop_pct: float
    sedute: int
    motivo: str
    lordo: float
    costo: float
    netto: float


def bars_of(prices: Prices, ticker: str) -> Bars:
    close = prices.close[ticker].dropna()
    rows = close.index

    return Bars(
        dates=rows.to_numpy(),
        open=prices.open.loc[rows, ticker].to_numpy(float),
        high=prices.high.loc[rows, ticker].to_numpy(float),
        low=prices.low.loc[rows, ticker].to_numpy(float),
        close=close.to_numpy(float),
    )


def direction(side: str) -> int:
    return 1 if side == LONG else -1


def stop_price(entry: float, stop_pct: float, side: str) -> float:
    return entry * (1 - direction(side) * stop_pct)


def follow_position(
    bars: Bars,
    entry_index: int,
    side: str,
    stop_pct: float,
    max_sessions: int,
) -> Outcome:
    """
    Segue la posizione aperta all'apertura della seduta entry_index.

    Se il titolo apre già oltre lo stop, l'uscita avviene al prezzo
    di apertura: lo stop non protegge dai salti di prezzo.
    """

    stop = stop_price(bars.open[entry_index], stop_pct, side)
    last = min(entry_index + max_sessions, len(bars)) - 1

    for i in range(entry_index, last + 1):
        if side == LONG:
            gap, touched = bars.open[i] <= stop, bars.low[i] <= stop
        else:
            gap, touched = bars.open[i] >= stop, bars.high[i] >= stop

        if gap and i > entry_index:
            return Outcome(i, bars.open[i], "salto oltre lo stop", True)

        if touched:
            return Outcome(i, stop, "stop", True)

    expired = last == entry_index + max_sessions - 1

    return Outcome(
        last,
        bars.close[last],
        "durata massima" if expired else "in corso",
        expired,
    )


def build_trade(
    ticker: str,
    market: str,
    side: str,
    bars: Bars,
    signal_index: int,
    entry_index: int,
    stop_pct: float,
    outcome: Outcome,
    costs: Costs,
    size_eur: float,
) -> Trade:
    entry = bars.open[entry_index]
    gross = direction(side) * (outcome.prezzo / entry - 1)

    start = pd.Timestamp(bars.dates[entry_index])
    end = pd.Timestamp(bars.dates[outcome.uscita])
    cost = costs.round_trip(side, market, (end - start).days, size_eur)

    return Trade(
        ticker=ticker,
        mercato=market,
        lato=side,
        segnale=pd.Timestamp(bars.dates[signal_index]),
        ingresso=start,
        uscita=end,
        prezzo_ingresso=float(entry),
        prezzo_uscita=float(outcome.prezzo),
        stop_pct=float(stop_pct),
        sedute=outcome.uscita - entry_index + 1,
        motivo=outcome.motivo,
        lordo=float(gross),
        costo=float(cost),
        netto=float(gross - cost),
    )


def run_signals(
    prices: Prices,
    signals: pd.DataFrame,
    atr: pd.DataFrame,
    side: str,
    params: SideParams,
    costs: Costs,
    size_eur: float,
) -> list[Trade]:
    """
    Esegue tutti i segnali, una posizione alla volta per titolo.
    Le operazioni ancora aperte a fine dati sono escluse.
    """

    trades = []

    for ticker in signals.columns:
        bars = bars_of(prices, ticker)

        if len(bars) < 2:
            continue

        rows = pd.DatetimeIndex(bars.dates)
        fired = np.flatnonzero(signals[ticker].reindex(rows).to_numpy(bool))
        ranges = atr[ticker].reindex(rows).to_numpy(float)

        free_from = 0

        for i in fired:
            if i < free_from or i + 1 >= len(bars):
                continue

            stop_pct = params.stop_atr * ranges[i] / bars.close[i]

            if not 0 < stop_pct < 1:
                continue

            outcome = follow_position(
                bars, i + 1, side, stop_pct, params.sedute_max
            )

            if not outcome.chiusa:
                break

            trades.append(
                build_trade(
                    ticker, prices.market.codice, side, bars, i, i + 1,
                    stop_pct, outcome, costs, size_eur,
                )
            )
            free_from = outcome.uscita

    return trades
