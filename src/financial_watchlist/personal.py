"""
Posizioni personali e avvisi di prezzo.

Il repository è pubblico, quindi questi dati non ci passano mai: stanno in un
messaggio che il bot scrive e fissa nella chat privata, e che rilegge a ogni
giro. Per lo stesso motivo qui non si scrive nulla nei log, che su GitHub
sono pubblici: né titoli, né importi, né gli errori di yfinance.

Tutti i prezzi sono in euro, come li mostra il broker.
"""

import contextlib
import logging
import re
from dataclasses import dataclass, field, replace
from datetime import date

import pandas as pd

from financial_watchlist.longshort.events import load_events, planned_event
from financial_watchlist.longshort.market import load_universe

INTESTAZIONE = "📌 I tuoi dati"
SOTTO, SOPRA = "sotto", "sopra"

# Livello d'uscita proposto se non lo indichi tu, in multipli dell'ATR.
USCITA_ATR = 3.0

SUFFISSI_EURO = (".MI", ".PA", ".DE", ".F", ".AS", ".MC", ".BR", ".LS", ".HE", ".VI")

NUMERO = r"[\d.,]+"


@dataclass(frozen=True)
class Holding:
    ticker: str
    nome: str
    quantita: float
    prezzo: float
    uscita: float
    avvisato: bool = False


@dataclass(frozen=True)
class PriceAlert:
    ticker: str
    nome: str
    verso: str
    prezzo: float

    def reached(self, price: float) -> bool:
        return price <= self.prezzo if self.verso == SOTTO else price >= self.prezzo


@dataclass
class PersonalData:
    posizioni: list[Holding] = field(default_factory=list)
    avvisi: list[PriceAlert] = field(default_factory=list)

    @property
    def tickers(self) -> list[str]:
        return list(
            dict.fromkeys(item.ticker for item in [*self.posizioni, *self.avvisi])
        )


@dataclass(frozen=True)
class Quote:
    """Prezzo in euro, con la variazione nella valuta del titolo."""

    prezzo: float
    variazione: float
    atr: float
    seduta: date


# --- numeri ------------------------------------------------------------------


def parse_number(text: str) -> float:
    """Legge un numero scritto all'italiana o con il punto decimale."""

    text = text.strip()

    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", text):
        raise ValueError(
            f"Non so se {text} ha le migliaia o i decimali: "
            "scrivilo senza punto oppure con la virgola."
        )

    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"'{text}' non è un numero.") from None

    if not 0 < value < 1e9:
        raise ValueError("Il numero deve essere maggiore di zero.")

    return value


def _plain(value: float) -> str:
    # Mai "0": parse_number lo rifiuta e i dati salvati non si leggerebbero più.
    text = f"{value:.6f}" if value >= 1e-6 else f"{max(value, 1e-12):.12f}"

    return text.rstrip("0").rstrip(".").replace(".", ",")


def round_stop(value: float) -> float:
    """Due decimali, di più sotto i 10 centesimi: lì falserebbero il livello."""

    return round(value, 2 if value >= 0.1 else 6) or value


# --- comandi -----------------------------------------------------------------


def parse_holding(text: str) -> tuple[str, float, float, float | None]:
    """'Eni 50 14,20 [uscita 13]' -> titolo, quantità, prezzo, uscita."""

    match = re.fullmatch(
        rf"(.+?)\s+({NUMERO})\s+(?:a\s+)?({NUMERO})(?:\s+(?:uscita\s+)?({NUMERO}))?",
        text.strip(),
        re.IGNORECASE,
    )

    if not match:
        raise ValueError("Scrivi titolo, quantità e prezzo medio in euro.")

    name, quantity, price, stop = match.groups()

    return (
        name,
        parse_number(quantity),
        parse_number(price),
        parse_number(stop) if stop else None,
    )


def parse_alert(text: str) -> tuple[str, str, float]:
    """'Nvidia sotto 120' -> titolo, verso, prezzo."""

    match = re.fullmatch(
        rf"(.+?)\s+(sotto|sopra)\s+(?:a\s+|i\s+)?({NUMERO})\s*€?",
        text.strip(),
        re.IGNORECASE,
    )

    if not match:
        raise ValueError("Scrivi titolo, sotto o sopra, e prezzo in euro.")

    name, way, price = match.groups()

    return name, way.lower(), parse_number(price)


def resolve_ticker(text: str, universe: pd.DataFrame | None = None) -> tuple[str, str]:
    """Trova ticker e nome a partire da uno dei due."""

    universe = load_universe() if universe is None else universe
    wanted = text.strip()
    tickers, names = universe["Ticker"], universe["Nome"]

    for mask in (
        tickers == wanted.upper(),
        names.str.lower() == wanted.lower(),
        tickers == f"{wanted.upper()}.MI",
        names.str.lower().str.startswith(wanted.lower()),
        names.str.lower().str.contains(wanted.lower(), regex=False),
    ):
        found = universe[mask]

        if len(found) == 1:
            return found["Ticker"].iloc[0], found["Nome"].iloc[0]

        if len(found) > 1:
            options = ", ".join(found["Nome"].head(5))
            raise ValueError(f"'{wanted}' può essere: {options}. Scrivi il nome intero.")

    if re.fullmatch(r"[A-Za-z0-9.\-]{1,15}", wanted):
        return wanted.upper(), wanted.upper()

    raise ValueError(f"Non trovo '{wanted}'. Prova con il codice, es. ENI.MI.")


# --- messaggio fissato -------------------------------------------------------


def dump(data: PersonalData) -> str:
    """Testo del messaggio fissato: leggibile da te e rileggibile dal bot."""

    lines = [
        INTESTAZIONE,
        "Il bot li rilegge da qui: non cancellare questo messaggio "
        "e non fissarne altri in questa chat.",
    ]

    if data.posizioni:
        lines += ["", "Posizioni"]
        lines += [
            f"• {h.ticker} | {_plain(h.quantita)} | {_plain(h.prezzo)} | "
            f"uscita {_plain(h.uscita)}{' (avvisato)' if h.avvisato else ''} | {h.nome}"
            for h in data.posizioni
        ]

    if data.avvisi:
        lines += ["", "Avvisi"]
        lines += [
            f"• {a.ticker} | {a.verso} {_plain(a.prezzo)} | {a.nome}"
            for a in data.avvisi
        ]

    return "\n".join(lines)


def parse(text: str) -> PersonalData:
    data = PersonalData()

    for line in text.split("\n"):
        if not line.startswith("• "):
            continue

        parts = [p.strip() for p in line[2:].split(" | ")]

        if len(parts) == 5:
            stop = parts[3].removeprefix("uscita ")
            data.posizioni.append(
                Holding(
                    ticker=parts[0],
                    nome=parts[4],
                    quantita=parse_number(parts[1]),
                    prezzo=parse_number(parts[2]),
                    uscita=parse_number(stop.removesuffix(" (avvisato)")),
                    avvisato=stop.endswith("(avvisato)"),
                )
            )
        elif len(parts) == 3:
            way, price = parts[1].split(" ")
            data.avvisi.append(PriceAlert(parts[0], parts[2], way, parse_number(price)))
        else:
            raise ValueError("Una riga dei dati salvati non è leggibile.")

    return data


# --- prezzi ------------------------------------------------------------------


@contextlib.contextmanager
def silent_yfinance():
    """yfinance scrive nei log i ticker che non trova: qui non deve."""

    logger = logging.getLogger("yfinance")
    level = logger.level
    logger.setLevel(logging.CRITICAL + 1)

    try:
        yield
    finally:
        logger.setLevel(level)


def _currency(ticker: str) -> str:
    import yfinance as yf

    if ticker.endswith(SUFFISSI_EURO):
        return "EUR"

    if "." not in ticker:
        return "USD"

    return yf.Ticker(ticker).fast_info["currency"]


def proposed_stop(quote: Quote) -> float:
    """Livello d'uscita indicativo, in base a quanto oscilla il titolo."""

    return round_stop(
        max(quote.prezzo - USCITA_ATR * quote.atr, quote.prezzo * 0.5)
    )


def build_quote(history: pd.DataFrame, rate: float) -> Quote:
    """rate: quante unità della valuta del titolo servono per un euro."""

    data = history[["High", "Low", "Close"]].dropna()

    if len(data) < 2 or not rate > 0:
        raise ValueError("Dati insufficienti.")

    previous = data["Close"].shift(1)
    spread = pd.concat(
        [
            data["High"] - data["Low"],
            (data["High"] - previous).abs(),
            (data["Low"] - previous).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr = spread.ewm(alpha=1 / 14, adjust=False).mean().iloc[-1]
    last = data["Close"].iloc[-1]

    return Quote(
        prezzo=float(last / rate),
        variazione=float(last / data["Close"].iloc[-2] - 1),
        atr=float(atr / rate),
        seduta=pd.Timestamp(data.index[-1]).date(),
    )


def fetch_quotes(tickers: list[str]) -> dict[str, Quote]:
    """Quotazioni in euro. I titoli senza dati mancano dal risultato."""

    import yfinance as yf

    if not tickers:
        return {}

    quotes, rates = {}, {"EUR": 1.0}

    def history(symbol: str) -> pd.DataFrame:
        return yf.Ticker(symbol).history(period="3mo", auto_adjust=True)

    with silent_yfinance():
        for ticker in tickers:
            try:
                currency = _currency(ticker)
                pence = currency in ("GBp", "GBX")
                code = "GBP" if pence else currency

                if code not in rates:
                    rates[code] = float(history(f"EUR{code}=X")["Close"].iloc[-1])

                quotes[ticker] = build_quote(
                    history(ticker), rates[code] * (100 if pence else 1)
                )
            except Exception:  # noqa: BLE001 - il motivo non va nei log pubblici
                continue

    return quotes


def fetch_notes(tickers: list[str], today: date) -> dict[str, str]:
    """Prossimi conti e altri eventi noti che possono far saltare il prezzo."""

    import yfinance as yf

    found = {}
    events = load_events()
    groups = load_universe().set_index("Ticker")["Gruppo"]

    with silent_yfinance():
        for ticker in tickers:
            event = planned_event(events, ticker, groups.get(ticker, ""), today, 30)

            if event:
                found[ticker] = event

            try:
                dates = (yf.Ticker(ticker).calendar or {}).get("Earnings Date") or []
                future = [d for d in (pd.Timestamp(x).date() for x in dates) if d >= today]
            except Exception:  # noqa: BLE001 - come sopra
                continue

            if future:
                report = f"conti il {min(future):%d/%m}"
                found[ticker] = f"{report} · {event}" if event else report

    return found


# --- controllo dei prezzi ----------------------------------------------------


@dataclass(frozen=True)
class Triggered:
    """Un avviso scattato: di prezzo o di livello d'uscita."""

    voce: Holding | PriceAlert
    prezzo: float


def check_prices(
    data: PersonalData, quotes: dict[str, Quote]
) -> tuple[PersonalData, list[Triggered]]:
    """
    Restituisce i dati aggiornati e ciò che va comunicato.

    Un avviso di prezzo scatta una volta e sparisce. Il livello d'uscita
    avvisa una volta sola e si riarma se il prezzo risale di almeno il 2%.
    """

    triggered, alerts, holdings = [], [], []

    for alert in data.avvisi:
        quote = quotes.get(alert.ticker)

        if quote and alert.reached(quote.prezzo):
            triggered.append(Triggered(alert, quote.prezzo))
        else:
            alerts.append(alert)

    for holding in data.posizioni:
        quote = quotes.get(holding.ticker)

        if quote and not holding.avvisato and quote.prezzo <= holding.uscita:
            triggered.append(Triggered(holding, quote.prezzo))
            holding = replace(holding, avvisato=True)
        elif quote and holding.avvisato and quote.prezzo > holding.uscita * 1.02:
            holding = replace(holding, avvisato=False)

        holdings.append(holding)

    return PersonalData(holdings, alerts), triggered
