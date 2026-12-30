"""Messaggi Telegram (HTML) per agenda, posizioni e avvisi di prezzo."""

import html
from datetime import date

from financial_watchlist.agenda import GIORNI, Event
from financial_watchlist.personal import (
    SOTTO,
    Holding,
    PersonalData,
    PriceAlert,
    Quote,
    Triggered,
)
from financial_watchlist.trade_republic import Export, ImportResult

AIUTO_PERSONALE = (
    "Prezzi sempre in <b>euro</b>. Puoi scrivere il nome o il codice:\n"
    "<code>/posizione Eni 50 14,20</code> (quantità e prezzo medio)\n"
    "<code>/uscita Eni 13,10</code> (cambia il livello d'uscita)\n"
    "<code>/chiudi Eni</code>\n"
    "<code>/avvisa Nvidia sotto 120</code>\n"
    "<code>/togli Nvidia</code> (toglie l'avviso)\n"
    "Oppure mandami il CSV delle operazioni di <b>Trade Republic</b>: "
    "le posizioni le aggiorno io."
)


def _escape(value) -> str:
    return html.escape(str(value), quote=False)


def number(value: float, decimals: int = 2) -> str:
    text = f"{value:,.{decimals}f}"

    return text.replace(",", "§").replace(".", ",").replace("§", ".")


def signed(value: float, decimals: int = 1) -> str:
    return ("+" if value >= 0 else "−") + number(abs(value), decimals)


def _quantity(value: float) -> str:
    return number(value, 0) if value == int(value) else number(value, 4).rstrip("0")


def format_holding(
    holding: Holding, quote: Quote | None, note: str = ""
) -> str:
    title = f"<b>{_escape(holding.nome)}</b> · {_quantity(holding.quantita)} azioni"

    if quote is None:
        return f"⚪ {title}\nPrezzo non disponibile ora."

    gain = quote.prezzo / holding.prezzo - 1
    amount = holding.quantita * (quote.prezzo - holding.prezzo)
    distance = quote.prezzo / holding.uscita - 1
    icon = "🟢" if gain >= 0 else "🔴"

    if distance > 0:
        stop = f"uscita {number(holding.uscita)} € (dista {number(distance * 100, 0)}%)"
    else:
        stop = f"⚠️ sotto il livello d'uscita di {number(holding.uscita)} €"

    lines = [
        f"{icon} {title}",
        f"{number(quote.prezzo)} € · {signed(gain * 100)}% ({signed(amount, 0)} €)"
        f" · ultimo giorno {signed(quote.variazione * 100)}%",
        stop + (f" · {_escape(note)}" if note else ""),
    ]

    return "\n".join(lines)


def format_alert(alert: PriceAlert, quote: Quote | None) -> str:
    text = f"• {_escape(alert.nome)} {alert.verso} {number(alert.prezzo)} €"

    if quote is None:
        return text

    gap = alert.prezzo / quote.prezzo - 1

    return f"{text} (ora {number(quote.prezzo)} €, manca {signed(gap * 100, 1)}%)"


def format_personal(
    data: PersonalData,
    quotes: dict[str, Quote],
    notes: dict[str, str] | None = None,
) -> str:
    notes = notes or {}

    if not data.posizioni and not data.avvisi:
        return (
            "<b>👤 Le tue posizioni</b>\n"
            "Non ne hai ancora inserite. " + AIUTO_PERSONALE
        )

    lines = []

    if data.posizioni:
        lines.append("<b>👤 Le tue posizioni</b>")
        priced = [h for h in data.posizioni if h.ticker in quotes]

        for holding in data.posizioni:
            lines += [
                format_holding(
                    holding, quotes.get(holding.ticker), notes.get(holding.ticker, "")
                ),
                "",
            ]

        if len(priced) > 1:
            cost = sum(h.quantita * h.prezzo for h in priced)
            value = sum(h.quantita * quotes[h.ticker].prezzo for h in priced)
            lines += [
                f"Totale {number(value, 0)} € · {signed((value / cost - 1) * 100)}%"
                f" ({signed(value - cost, 0)} €)",
                "",
            ]

    if data.avvisi:
        lines.append("<b>⏳ Prezzi che aspetti</b>")
        lines += [format_alert(a, quotes.get(a.ticker)) for a in data.avvisi]

    return "\n".join(lines).rstrip()


def format_import(export: Export, result: ImportResult) -> str:
    """Esito della lettura del file di Trade Republic."""

    lines = [
        "✅ <b>Portafoglio letto da Trade Republic</b>",
        f"Operazioni dal {export.dal:%d/%m/%Y} al {export.al:%d/%m/%Y}.",
    ]

    if result.tolte:
        lines.append(f"🗑 Tolte perché vendute: {_escape(', '.join(result.tolte))}.")

    if result.non_seguite:
        lines.append(
            f"⚪ Non le seguo, perché non trovo il prezzo: "
            f"{_escape(', '.join(result.non_seguite))}."
        )

    if result.sospette:
        lines.append(
            f"⚠️ Prezzo lontano dalla tua ultima operazione, da controllare: "
            f"{_escape(', '.join(result.sospette))}."
        )

    if export.dubbi:
        lines.append(
            f"⚠️ Movimenti che non so leggere, controlla la quantità: "
            f"{_escape(', '.join(export.dubbi))}."
        )

    lines += [
        "",
        format_personal(result.dati, result.quotazioni),
        "",
        "<i>I livelli d'uscita nuovi sono indicativi, calcolati da quanto oscilla "
        "il titolo. Per cambiarli: /uscita</i>",
    ]

    return "\n".join(lines)


def format_agenda(events: list[Event], today: date, outdated: bool = False) -> str:
    lines = ["<b>🗓 Prossimi 7 giorni</b>"]

    if not events:
        lines.append("Nessun dato importante e borse aperte.")

    for event in events:
        icon = "🚪" if event.tipo == "chiusura" else "📊"
        lines.append(f"{icon} {event.label(today)}: {_escape(event.testo)}")

    if outdated:
        lines.append("⚠️ Il calendario sta per finire: va aggiunto l'anno nuovo.")

    return "\n".join(lines)


def format_brief(today: date, agenda: str, personal: str) -> str:
    header = f"<b>🗞 Resoconto · {GIORNI[today.weekday()]} {today:%d/%m}</b>"

    return "\n\n".join([header, personal, agenda])


def format_triggered(item: Triggered) -> str:
    entry = item.voce
    price = number(item.prezzo)
    name = _escape(entry.nome)

    if isinstance(entry, PriceAlert):
        side = "sceso" if entry.verso == SOTTO else "salito"

        return (
            f"🔔 <b>{name}</b> è {side} a {price} €: aspettavi "
            f"{entry.verso} {number(entry.prezzo)} €.\nHo tolto l'avviso."
        )

    return (
        f"⚠️ <b>{name}</b> è a {price} €, sotto il tuo livello d'uscita di "
        f"{number(entry.uscita)} €.\nIl bot non vende: decidi tu cosa fare."
    )
