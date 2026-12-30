"""
Agenda dei prossimi giorni: borse chiuse e dati economici importanti.

Le date stanno in data/agenda.csv e vengono dai calendari ufficiali di NYSE,
Borsa Italiana, Federal Reserve, BCE e Bureau of Labor Statistics. Gli orari
sono nel fuso di chi pubblica e vengono convertiti: Europa e Stati Uniti
cambiano l'ora in settimane diverse.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from financial_watchlist.config import DATA_DIR

FILE_AGENDA = DATA_DIR / "agenda.csv"

GIORNI = ("lun", "mar", "mer", "gio", "ven", "sab", "dom")


@dataclass(frozen=True)
class Event:
    giorno: date
    ora: time | None
    tipo: str
    testo: str

    def label(self, today: date) -> str:
        if self.giorno == today:
            day = "oggi"
        elif self.giorno == today + timedelta(days=1):
            day = "domani"
        else:
            day = f"{GIORNI[self.giorno.weekday()]} {self.giorno:%d/%m}"

        return f"{day} {self.ora:%H:%M}" if self.ora else day


def load_agenda(
    path: Path = FILE_AGENDA, zone: str = "Europe/Rome"
) -> list[Event]:
    if not Path(path).exists():
        return []

    data = pd.read_csv(path, dtype=str, keep_default_na=False)
    events = []

    for row in data.itertuples(index=False):
        day = date.fromisoformat(row.Data)
        hour = None

        if row.Ora:
            moment = datetime.combine(
                day, time.fromisoformat(row.Ora), ZoneInfo(row.Fuso)
            ).astimezone(ZoneInfo(zone))
            day, hour = moment.date(), moment.time()

        events.append(Event(day, hour, row.Tipo, row.Evento))

    return events


def upcoming(events: list[Event], today: date, days: int = 7) -> list[Event]:
    end = today + timedelta(days=days)
    found = [e for e in events if today <= e.giorno <= end]

    return sorted(found, key=lambda e: (e.giorno, e.ora or time.min))


def needs_update(events: list[Event], today: date, margin: int = 21) -> bool:
    """True quando il calendario sta per finire e va aggiunto l'anno nuovo."""

    return not events or max(e.giorno for e in events) < today + timedelta(days=margin)
