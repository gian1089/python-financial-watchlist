"""
Lettura dell'esportazione delle operazioni di Trade Republic (CSV).

Il file contiene anche IBAN e nomi: da qui escono solo titoli, quantità e
prezzi medi. Come per il resto dei dati personali, nulla finisce nei log,
che su GitHub sono pubblici.
"""

import csv
import io
from dataclasses import dataclass, field, replace
from datetime import date

from financial_watchlist import personal
from financial_watchlist.personal import Holding, PersonalData, Quote

COLONNE = {"date", "category", "type", "asset_class", "name", "symbol", "shares", "amount"}

# Sotto questa quantità la posizione è chiusa: sono resti di arrotondamento.
RESTO = 1e-6

# Yahoo Finance non ha le quotazioni delle singole obbligazioni.
SENZA_PREZZI = {"BOND": "obbligazione"}

# Yahoo Finance non trova le due classi di Alphabet a partire dall'ISIN.
ISIN_NOTI = {"US02079K3059": "GOOGL", "US02079K1079": "GOOG"}

# Scarto dall'ultima operazione oltre il quale il titolo trovato è sospetto.
SCARTO_MAX = 0.4


class ExportError(ValueError):
    """Il file non si può usare: il testo è per chi l'ha inviato."""


@dataclass(frozen=True)
class Lot:
    """Un titolo dell'esportazione. Il prezzo medio non include le commissioni."""

    isin: str
    nome: str
    classe: str
    quantita: float
    prezzo: float
    ultimo: float


@dataclass
class Export:
    aperte: list[Lot]
    vendute: list[Lot]
    dal: date
    al: date
    # Titoli con movimenti di un tipo sconosciuto, per esempio un frazionamento.
    dubbi: list[str] = field(default_factory=list)


@dataclass
class ImportResult:
    dati: PersonalData
    quotazioni: dict[str, Quote]
    tolte: list[str] = field(default_factory=list)
    non_seguite: list[str] = field(default_factory=list)
    sospette: list[str] = field(default_factory=list)


def _clean(name: str) -> str:
    # " | " separa i campi del messaggio fissato.
    return " ".join(name.replace("|", " ").split())


def parse_export(text: str) -> Export:
    """Ricostruisce le posizioni, con il prezzo medio ponderato in euro."""

    reader = csv.DictReader(io.StringIO(text.removeprefix("\ufeff")))

    if not COLONNE <= set(reader.fieldnames or []):
        raise ExportError("Non è il CSV delle operazioni di Trade Republic.")

    lots: dict[str, Lot] = {}
    days, doubts = [], []

    try:
        rows = sorted(reader, key=lambda r: r.get("datetime") or r["date"])

        for row in rows:
            days.append(date.fromisoformat(row["date"]))

            if not row["symbol"] or not row["shares"]:
                continue

            name = _clean(row["name"]) or row["symbol"]

            # In dividendi e cedole la quantità è solo informativa.
            if row["category"] == "CASH":
                continue

            if row["category"] != "TRADING" or row["type"] not in ("BUY", "SELL"):
                doubts.append(name)
                continue

            shares, amount = abs(float(row["shares"])), abs(float(row["amount"]))
            old = lots.get(row["symbol"])
            held, average = (old.quantita, old.prezzo) if old else (0.0, 0.0)

            if row["type"] == "BUY":
                total = held + shares
                average = (held * average + amount) / total
            else:
                total = held - shares

                if total < -RESTO:
                    raise ExportError(
                        f"C'è una vendita di {name} senza il suo acquisto: "
                        "esporta le operazioni dal primo giorno."
                    )

            lots[row["symbol"]] = Lot(
                isin=row["symbol"],
                nome=name,
                classe=row["asset_class"],
                quantita=max(total, 0.0),
                prezzo=average,
                ultimo=amount / shares,
            )
    except ExportError:
        raise
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        raise ExportError("Una riga del file non è leggibile.") from None

    if not lots:
        raise ExportError("Nel file non ci sono acquisti di titoli.")

    return Export(
        aperte=[lot for lot in lots.values() if lot.quantita > RESTO],
        vendute=[lot for lot in lots.values() if lot.quantita <= RESTO],
        dal=min(days),
        al=max(days),
        dubbi=list(dict.fromkeys(doubts)),
    )


def choose_symbol(isin: str, symbols: list[str]) -> str | None:
    """
    Tra le quotazioni dello stesso titolo preferisce quella più adatta:
    New York per le società USA, una borsa in euro per il resto.
    """

    def rank(symbol: str) -> int:
        euro = symbol.endswith(personal.SUFFISSI_EURO)

        if isin.startswith("US"):
            return 0 if "." not in symbol else 1 if euro else 2

        return 0 if euro else 1

    return min(symbols, key=rank, default=None)


def find_ticker(isin: str) -> str | None:
    """Codice Yahoo Finance a partire dall'ISIN."""

    if isin in ISIN_NOTI:
        return ISIN_NOTI[isin]

    import yfinance as yf

    with personal.silent_yfinance():
        try:
            found = yf.Search(isin, max_results=8, news_count=0).quotes
        except Exception:  # noqa: BLE001 - il motivo non va nei log pubblici
            return None

    return choose_symbol(isin, [q["symbol"] for q in found if q.get("symbol")])


def _ticker_of(lot: Lot, holdings: list[Holding]) -> str | None:
    # Un titolo già importato tiene il suo codice: niente doppioni.
    for holding in holdings:
        if holding.nome.lower() == lot.nome.lower():
            return holding.ticker

    return find_ticker(lot.isin)


def merge(data: PersonalData, export: Export) -> ImportResult:
    """
    Aggiorna le posizioni con quelle del file.

    I livelli d'uscita già scelti restano. Le posizioni che nel file non
    compaiono restano: possono essere presso un altro broker.
    """

    tickers, skipped = {}, []

    for lot in export.aperte:
        if lot.classe in SENZA_PREZZI:
            skipped.append(f"{lot.nome} ({SENZA_PREZZI[lot.classe]})")
            continue

        ticker = _ticker_of(lot, data.posizioni)

        if ticker is None:
            skipped.append(lot.nome)
        else:
            tickers[lot.isin] = ticker

    quotes = personal.fetch_quotes(list(tickers.values()))
    current = {h.ticker: h for h in data.posizioni}
    updated, suspicious = {}, []

    for lot in export.aperte:
        ticker = tickers.get(lot.isin)

        if ticker is None:
            continue

        quote, old = quotes.get(ticker), current.get(ticker)

        if old:
            updated[ticker] = replace(
                old, nome=lot.nome, quantita=lot.quantita, prezzo=lot.prezzo
            )
        elif quote:
            updated[ticker] = Holding(
                ticker, lot.nome, lot.quantita, lot.prezzo, personal.proposed_stop(quote)
            )
        else:
            skipped.append(lot.nome)
            continue

        if quote and abs(quote.prezzo / lot.ultimo - 1) > SCARTO_MAX:
            suspicious.append(lot.nome)

    sold = set()

    if len(current) > sum(t in updated for t in current):
        sold = {_ticker_of(lot, data.posizioni) for lot in export.vendute}

    removed = [h for t, h in current.items() if t in sold and t not in updated]
    kept = [h for t, h in current.items() if t not in sold and t not in updated]

    return ImportResult(
        dati=PersonalData([*updated.values(), *kept], data.avvisi),
        quotazioni=quotes,
        tolte=[h.nome for h in removed],
        non_seguite=skipped,
        sospette=suspicious,
    )
