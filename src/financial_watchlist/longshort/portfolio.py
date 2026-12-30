"""
Portafoglio simulato.

Lo stato salva solo le decisioni (titolo, lato, data del segnale, distanza
dello stop, importo): prezzi ed esiti si ricalcolano ogni volta dai dati, con
lo stesso motore della prova sullo storico. Così un frazionamento, un dividendo
o un giorno saltato da GitHub non lasciano valori sbagliati in giro.
"""

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pandas as pd

from financial_watchlist.config import DATA_DIR
from financial_watchlist.longshort.engine import (
    bars_of,
    build_trade,
    follow_position,
    stop_price,
)
from financial_watchlist.longshort.market import Prices
from financial_watchlist.longshort.params import Costs

FILE_PORTAFOGLIO = DATA_DIR / "portafoglio_simulato.json"


@dataclass
class Position:
    ticker: str
    nome: str
    mercato: str
    lato: str
    segnale: str
    stop_pct: float
    sedute_max: int
    importo_eur: float


@dataclass
class ClosedTrade:
    ticker: str
    nome: str
    mercato: str
    lato: str
    ingresso: str
    uscita: str
    motivo: str
    netto_pct: float
    netto_eur: float
    # Quanto avrebbe reso lo stesso importo nell'S&P 500 negli stessi giorni.
    indice_eur: float | None = None


@dataclass
class State:
    inizio: str = ""
    ultime_sedute: dict[str, str] = field(default_factory=dict)
    aperte: list[Position] = field(default_factory=list)
    chiuse: list[ClosedTrade] = field(default_factory=list)

    @property
    def totale_eur(self) -> float:
        return sum(t.netto_eur for t in self.chiuse)


@dataclass
class OpenView:
    """Situazione di una posizione alla chiusura più recente."""

    posizione: Position
    in_attesa: bool
    ingresso: float = float("nan")
    prezzo: float = float("nan")
    stop: float = float("nan")
    sedute: int = 0
    netto_pct: float = 0.0
    indice_eur: float | None = None

    @property
    def netto_eur(self) -> float:
        return self.netto_pct * self.posizione.importo_eur


def benchmark_gain(
    index: pd.Series | None, start: pd.Timestamp, end: pd.Timestamp, amount: float
) -> float | None:
    """
    Guadagno in euro di amount investito nell'indice tra start ed end.

    Parte dalla chiusura precedente l'ingresso, che avviene all'apertura.
    Senza costi, dividendi e cambio.
    """

    if index is None:
        return None

    before, until = index[index.index < start], index[index.index <= end]

    if before.empty or until.empty:
        return None

    return float(amount * (until.iloc[-1] / before.iloc[-1] - 1))


def load_state(path: Path = FILE_PORTAFOGLIO) -> State:
    path = Path(path)

    if not path.exists():
        return State()

    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["aperte"] = [Position(**p) for p in raw.get("aperte", [])]
    raw["chiuse"] = [ClosedTrade(**t) for t in raw.get("chiuse", [])]

    return State(**raw)


def save_state(state: State, path: Path = FILE_PORTAFOGLIO) -> None:
    path = Path(path)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(asdict(state), indent=1, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def update_position(
    position: Position,
    prices: Prices,
    costs: Costs,
    benchmark: pd.Series | None = None,
) -> ClosedTrade | OpenView:
    if position.ticker not in prices.close.columns:
        return OpenView(position, in_attesa=True)

    bars = bars_of(prices, position.ticker)
    after = (bars.dates > pd.Timestamp(position.segnale).to_datetime64()).nonzero()[0]

    if len(after) == 0:
        return OpenView(position, in_attesa=True)

    start = int(after[0])
    outcome = follow_position(
        bars, start, position.lato, position.stop_pct, position.sedute_max
    )
    trade = build_trade(
        position.ticker, position.mercato, position.lato, bars, max(start - 1, 0),
        start, position.stop_pct, outcome, costs, position.importo_eur,
    )

    index_gain = benchmark_gain(
        benchmark, trade.ingresso, trade.uscita, position.importo_eur
    )

    if outcome.chiusa:
        return ClosedTrade(
            ticker=position.ticker,
            nome=position.nome,
            mercato=position.mercato,
            lato=position.lato,
            ingresso=f"{trade.ingresso:%Y-%m-%d}",
            uscita=f"{trade.uscita:%Y-%m-%d}",
            motivo=trade.motivo,
            netto_pct=round(trade.netto, 5),
            netto_eur=round(trade.netto * position.importo_eur, 2),
            indice_eur=None if index_gain is None else round(index_gain, 2),
        )

    return OpenView(
        position,
        in_attesa=False,
        ingresso=trade.prezzo_ingresso,
        prezzo=float(bars.close[-1]),
        stop=stop_price(trade.prezzo_ingresso, position.stop_pct, position.lato),
        sedute=trade.sedute,
        netto_pct=trade.netto,
        indice_eur=index_gain,
    )


def update_portfolio(
    state: State, prices: dict[str, Prices], costs: Costs
) -> tuple[list[ClosedTrade], list[OpenView]]:
    """Aggiorna lo stato e restituisce operazioni appena chiuse e aperte."""

    closed, views = [], []
    benchmark = prices["US"].index if "US" in prices else None

    for position in state.aperte:
        if position.mercato not in prices:
            views.append(OpenView(position, in_attesa=True))
            continue

        result = update_position(
            position, prices[position.mercato], costs, benchmark
        )

        if isinstance(result, ClosedTrade):
            closed.append(result)
        else:
            views.append(result)

    state.aperte = [view.posizione for view in views]
    state.chiuse += closed

    return closed, views
