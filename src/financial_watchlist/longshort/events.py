"""
Calendario degli eventi che possono far saltare il prezzo.

Due fonti:
- trimestrali, da Yahoo Finance;
- data/eventi.csv, per ciò che non è una trimestrale, come gli aggiornamenti
  sulle vendite natalizie dei negozi americani a gennaio. Le date sono
  AAAA-MM-GG oppure MM-GG se l'evento si ripete ogni anno.
"""

import logging
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from financial_watchlist.config import DATA_DIR

logger = logging.getLogger(__name__)

FILE_EVENTI = DATA_DIR / "eventi.csv"


def load_events(path: Path = FILE_EVENTI) -> pd.DataFrame:
    path = Path(path)
    columns = ["Ticker", "Gruppo", "Inizio", "Fine", "Descrizione"]

    if not path.exists():
        return pd.DataFrame(columns=columns)

    return pd.read_csv(path, dtype=str, keep_default_na=False)[columns]


def _window(start: str, end: str, today: date) -> tuple[date, date]:
    if len(start) == 10:
        return date.fromisoformat(start), date.fromisoformat(end)

    first = date.fromisoformat(f"{today.year}-{start}")
    last = date.fromisoformat(f"{today.year}-{end}")

    if last < today:
        first = date.fromisoformat(f"{today.year + 1}-{start}")
        last = date.fromisoformat(f"{today.year + 1}-{end}")

    return first, last


def planned_event(
    events: pd.DataFrame, ticker: str, group: str, today: date, days: int
) -> str | None:
    """Evento del file eventi.csv in corso o entro i prossimi giorni."""

    for row in events.itertuples(index=False):
        if row.Ticker != ticker and not (row.Gruppo and row.Gruppo == group):
            continue

        first, last = _window(row.Inizio, row.Fine, today)

        if first <= today + timedelta(days=days) and last >= today:
            return f"{row.Descrizione} ({first:%d/%m} - {last:%d/%m})"

    return None


def next_earnings(ticker: str, today: date) -> date | None:
    """Prossima trimestrale secondo Yahoo Finance, se la conosce."""

    import yfinance as yf

    try:
        dates = (yf.Ticker(ticker).calendar or {}).get("Earnings Date") or []
        future = sorted(pd.Timestamp(d).date() for d in dates)
        future = [d for d in future if d >= today]
    except Exception:
        logger.warning("Data dei conti non disponibile per %s", ticker, exc_info=True)
        return None

    return future[0] if future else None
