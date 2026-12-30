"""Universo dei titoli e scarico dei prezzi in blocco."""

import logging
from dataclasses import dataclass
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from financial_watchlist.config import DATA_DIR

logger = logging.getLogger(__name__)

FILE_UNIVERSO = DATA_DIR / "universo.csv"

FIELDS = ("Open", "High", "Low", "Close")

# Titoli per richiesta: blocchi piccoli danno meno errori con liste lunghe.
BLOCCO = 100


@dataclass(frozen=True)
class Market:
    codice: str
    nome: str
    indice: str
    valuta: str
    fuso: str
    chiusura: time


# La chiusura include un margine per l'asta finale e il ritardo di Yahoo.
MARKETS = {
    "IT": Market(
        "IT", "Italia", "FTSEMIB.MI", "EUR", "Europe/Rome", time(17, 55)
    ),
    "US": Market(
        "US", "USA", "^GSPC", "USD", "America/New_York", time(16, 20)
    ),
}


@dataclass
class Prices:
    """Prezzi di un mercato: una tabella date x ticker per campo."""

    market: Market
    open: pd.DataFrame
    high: pd.DataFrame
    low: pd.DataFrame
    close: pd.DataFrame
    index: pd.Series

    @property
    def last_session(self) -> pd.Timestamp:
        return self.close.index[-1]


def load_universe(path: Path = FILE_UNIVERSO) -> pd.DataFrame:
    data = pd.read_csv(path, dtype=str, keep_default_na=False)

    if data["Ticker"].duplicated().any():
        raise ValueError("L'universo contiene ticker duplicati.")

    unknown = set(data["Mercato"]) - set(MARKETS)

    if unknown:
        raise ValueError(f"Mercati non previsti: {', '.join(sorted(unknown))}")

    return data


def drop_incomplete(data: pd.DataFrame, market: Market, now: datetime) -> pd.DataFrame:
    """Elimina la seduta di oggi se il mercato non ha ancora chiuso."""

    local = now.astimezone(ZoneInfo(market.fuso))
    today = pd.Timestamp(local.date())

    if local.time() < market.chiusura:
        return data[data.index < today]

    return data[data.index <= today]


def build_prices(raw: pd.DataFrame, market: Market, now: datetime) -> Prices:
    """Trasforma lo scarico di yfinance (colonne campo, ticker) in Prices."""

    raw = raw.copy()
    raw.index = pd.DatetimeIndex(raw.index).tz_localize(None).normalize()
    raw = raw[~raw.index.duplicated(keep="last")].sort_index()
    raw = drop_incomplete(raw, market, now)

    index = raw["Close"][market.indice].dropna()

    if index.empty:
        raise ValueError(f"Nessun dato per l'indice {market.indice}.")

    tables = {}

    for name in FIELDS:
        table = raw[name].drop(columns=[market.indice], errors="ignore")
        # Il calendario è quello dell'indice: niente giorni di borsa chiusa.
        tables[name] = table.reindex(index.index)

    # Un titolo vale solo nei giorni in cui tutti e quattro i prezzi ci sono.
    valid = pd.concat(
        [table.notna() & (table > 0) for table in tables.values()]
    ).groupby(level=0).all()

    for name in FIELDS:
        tables[name] = tables[name].where(valid)

    keep = tables["Close"].columns[tables["Close"].notna().any()]
    missing = sorted(set(tables["Close"].columns) - set(keep))

    if missing:
        logger.warning("Nessun dato per: %s", ", ".join(missing))

    return Prices(
        market=market,
        open=tables["Open"][keep],
        high=tables["High"][keep],
        low=tables["Low"][keep],
        close=tables["Close"][keep],
        index=index,
    )


def download(tickers: list[str], threads: bool = True, **kwargs) -> pd.DataFrame:
    import yfinance as yf

    # Prezzi corretti per dividendi e frazionamenti, uguali in prova e dal vivo.
    return yf.download(
        tickers,
        auto_adjust=True,
        group_by="column",
        progress=False,
        threads=threads,
        **kwargs,
    )


def fetch_prices(
    universe: pd.DataFrame,
    code: str,
    now: datetime,
    **kwargs,
) -> Prices:
    market = MARKETS[code]
    tickers = universe.loc[universe["Mercato"] == code, "Ticker"].tolist()

    wanted = [market.indice] + tickers
    blocks = [
        download(wanted[i : i + BLOCCO], **kwargs)
        for i in range(0, len(wanted), BLOCCO)
    ]
    raw = pd.concat([b for b in blocks if not b.empty], axis=1)

    # Yahoo ogni tanto salta qualche titolo: un secondo tentativo mirato,
    # uno alla volta per non bloccare la cache di yfinance.
    close = raw["Close"]
    failed = [t for t in wanted if t not in close or close[t].isna().all()]

    if failed:
        retry = download(failed, threads=False, **kwargs)

        if not retry.empty:
            raw = raw.drop(columns=failed, level=1, errors="ignore")
            raw = pd.concat([raw, retry], axis=1)

    return build_prices(raw, market, now)
