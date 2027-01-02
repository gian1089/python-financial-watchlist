"""
Giro quotidiano: aggiorna il portafoglio simulato e cerca nuovi segnali.

Si può rilanciare quante volte si vuole: una seduta già elaborata non produce
né segnali né messaggi doppi.
"""

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import pandas as pd

from financial_watchlist.longshort.engine import stop_price
from financial_watchlist.longshort.events import (
    load_events,
    next_earnings,
    planned_event,
)
from financial_watchlist.longshort.market import (
    MARKETS,
    Prices,
    fetch_prices,
    load_universe,
)
from financial_watchlist.longshort.params import SIDES, Strategy
from financial_watchlist.longshort.portfolio import (
    ClosedTrade,
    OpenView,
    Position,
    State,
    update_portfolio,
)
from financial_watchlist.longshort.score import technical_scores
from financial_watchlist.longshort.strategy import (
    REGIME_NOMI,
    Features,
    compute_features,
    entry_signals,
)

logger = logging.getLogger(__name__)

# Basta per la SMA200 e per seguire una posizione dall'ingresso.
GIORNI_DI_DATI = 500


@dataclass
class Signal:
    ticker: str
    nome: str
    mercato: str
    lato: str
    prezzo: float
    stop: float
    stop_pct: float
    importo_eur: float
    sedute_max: int
    forza: float
    estensione: float
    conti: date | None
    verificato: bool


@dataclass
class Rated:
    """Un titolo con il suo voto tecnico."""

    ticker: str
    nome: str
    voto: int
    forza: float


@dataclass
class DailyResult:
    sedute: dict[str, date] = field(default_factory=dict)
    nuove: list[str] = field(default_factory=list)
    termometro: dict[str, str] = field(default_factory=dict)
    segnali: list[Signal] = field(default_factory=list)
    scartati: list[str] = field(default_factory=list)
    chiuse: list[ClosedTrade] = field(default_factory=list)
    aperte: list[OpenView] = field(default_factory=list)
    errori: list[str] = field(default_factory=list)
    voti: dict[str, list[Rated]] = field(default_factory=dict)
    senza_prezzo: list[str] = field(default_factory=list)

    @property
    def controllati(self) -> int:
        return sum(len(items) for items in self.voti.values())


def find_signals(
    prices: Prices,
    features: Features,
    universe: pd.DataFrame,
    strategy: Strategy,
    busy: set[str],
    slots: int,
    events: pd.DataFrame,
    earnings=next_earnings,
) -> tuple[list[Signal], list[str]]:
    """Segnali dell'ultima seduta, dal titolo con la forza più marcata."""

    today = prices.last_session.date()
    info = universe.set_index("Ticker")
    found, skipped = [], []

    for side in SIDES:
        params = strategy.side(side)

        if not (params.attivo or params.simulato):
            continue

        row = entry_signals(
            prices, features, side, strategy.estensione_max_atr
        ).iloc[-1]
        strength = features.forza.iloc[-1]
        names = strength[row[row].index].abs().sort_values(ascending=False).index
        taken = 0

        for ticker in names:
            if taken >= strategy.segnali_max_per_lato or len(found) >= slots:
                break

            if ticker in busy:
                continue

            name = info.at[ticker, "Nome"]
            event = planned_event(
                events, ticker, info.at[ticker, "Gruppo"], today,
                strategy.giorni_blocco_conti,
            )

            if event:
                skipped.append(f"{name}: {event}")
                continue

            report = earnings(ticker, today)

            if report and report <= today + timedelta(days=strategy.giorni_blocco_conti):
                skipped.append(f"{name}: conti il {report:%d/%m}")
                continue

            price = float(prices.close[ticker].iloc[-1])
            stop_pct = params.stop_atr * float(features.atr[ticker].iloc[-1]) / price

            if not 0 < stop_pct < 1:
                continue

            found.append(
                Signal(
                    ticker=ticker,
                    nome=name,
                    mercato=prices.market.codice,
                    lato=side,
                    prezzo=price,
                    stop=stop_price(price, stop_pct, side),
                    stop_pct=stop_pct,
                    importo_eur=round(strategy.size_eur(stop_pct)),
                    sedute_max=params.sedute_max,
                    forza=float(strength[ticker]),
                    estensione=float(features.estensione[ticker].iloc[-1]),
                    conti=report,
                    verificato=params.attivo,
                )
            )
            taken += 1

    return found, skipped


def recorded_signals(
    state: State,
    prices: Prices,
    features: Features,
    strategy: Strategy,
    earnings=next_earnings,
) -> list[Signal]:
    """
    Segnali dell'ultima seduta, se è già stata elaborata.

    Si ricavano dalle posizioni aperte quel giorno: cercarli di nuovo potrebbe
    dare un elenco diverso da quello del portafoglio simulato.
    """

    code, today = prices.market.codice, prices.last_session.date()
    found = []

    for p in state.aperte:
        if p.mercato != code or p.segnale != today.isoformat():
            continue

        if p.ticker not in prices.close.columns:
            continue

        price = float(prices.close[p.ticker].iloc[-1])

        if price != price:
            continue

        found.append(
            Signal(
                ticker=p.ticker,
                nome=p.nome,
                mercato=code,
                lato=p.lato,
                prezzo=price,
                stop=stop_price(price, p.stop_pct, p.lato),
                stop_pct=p.stop_pct,
                importo_eur=p.importo_eur,
                sedute_max=p.sedute_max,
                forza=float(features.forza[p.ticker].iloc[-1]),
                estensione=float(features.estensione[p.ticker].iloc[-1]),
                conti=earnings(p.ticker, today),
                verificato=strategy.side(p.lato).attivo,
            )
        )

    return found


def rate_all(
    prices: Prices, features: Features, universe: pd.DataFrame
) -> list[Rated]:
    """Tutti i titoli con un prezzo nell'ultima seduta, dal voto più alto."""

    names = universe.set_index("Ticker")["Nome"]
    scores = technical_scores(prices.close).iloc[-1]
    strength = features.forza.iloc[-1]
    traded = prices.close.iloc[-1].notna()

    rated = [
        Rated(t, names[t], int(scores[t]), float(strength[t]))
        for t in prices.close.columns
        if traded[t] and scores[t] == scores[t] and strength[t] == strength[t]
    ]

    return sorted(rated, key=lambda r: (-r.voto, -r.forza))


def load_prices(now: datetime, universe: pd.DataFrame) -> tuple[dict, list[str]]:
    start = (now.date() - timedelta(days=GIORNI_DI_DATI)).isoformat()
    prices, errors = {}, []

    for code, market in MARKETS.items():
        try:
            prices[code] = fetch_prices(universe, code, now, start=start)
        except Exception as error:
            logger.exception("Prezzi non disponibili per %s", code)
            errors.append(f"{market.nome}: prezzi non disponibili ({error})")

    return prices, errors


def process(
    state: State,
    prices: dict[str, Prices],
    universe: pd.DataFrame,
    strategy: Strategy,
    events: pd.DataFrame | None = None,
    earnings=next_earnings,
    ripeti: bool = False,
) -> DailyResult:
    """
    Elabora le sedute nuove e aggiorna lo stato.

    Con ripeti=True riporta anche i segnali delle sedute già elaborate.
    """

    events = load_events() if events is None else events
    result = DailyResult()

    result.chiuse, result.aperte = update_portfolio(state, prices, strategy.costi)

    for code, item in prices.items():
        session = item.last_session.date()
        features = compute_features(item)
        result.sedute[code] = session
        result.termometro[code] = REGIME_NOMI[int(features.regime.iloc[-1])]
        result.voti[code] = rate_all(item, features, universe)

        expected = universe[universe["Mercato"] == code]
        rated = {r.ticker for r in result.voti[code]}
        result.senza_prezzo += [
            row.Nome for row in expected.itertuples() if row.Ticker not in rated
        ]

        if state.ultime_sedute.get(code, "") >= session.isoformat():
            if ripeti:
                result.segnali += recorded_signals(
                    state, item, features, strategy, earnings
                )

            continue

        result.nuove.append(code)

        signals, skipped = find_signals(
            item, features, universe, strategy,
            busy={p.ticker for p in state.aperte},
            slots=strategy.posizioni_max - len(state.aperte),
            events=events, earnings=earnings,
        )
        result.segnali += signals
        result.scartati += skipped

        for s in signals:
            position = Position(
                ticker=s.ticker, nome=s.nome, mercato=code, lato=s.lato,
                segnale=session.isoformat(), stop_pct=round(s.stop_pct, 6),
                sedute_max=s.sedute_max, importo_eur=s.importo_eur,
            )
            state.aperte.append(position)
            result.aperte.append(OpenView(position, in_attesa=True))

        state.ultime_sedute[code] = session.isoformat()
        state.inizio = state.inizio or session.isoformat()

    return result


def run_daily(
    state: State, strategy: Strategy, now: datetime, ripeti: bool = False
) -> DailyResult:
    universe = load_universe()
    prices, errors = load_prices(now, universe)
    result = process(state, prices, universe, strategy, ripeti=ripeti)
    result.errori = errors

    return result
