"""Messaggi Telegram (HTML) per segnali e portafoglio simulato."""

import html
from datetime import date

from financial_watchlist.longshort.daily import DailyResult, Signal
from financial_watchlist.longshort.engine import direction
from financial_watchlist.longshort.market import MARKETS
from financial_watchlist.longshort.params import SIDES, Strategy
from financial_watchlist.longshort.portfolio import ClosedTrade, OpenView, State
from financial_watchlist.longshort.score import VOTO_MASSIMO

ICONA_LATO = {"long": "🔼", "short": "🔽"}
NOTA_VOTO = (
    "Il voto descrive il momento e non prevede il futuro: dal 2017 i titoli da "
    "7/7 non sono saliti più degli altri nelle 20 sedute successive."
)

ICONA_TERMOMETRO = {"VERDE": "🟢", "GIALLO": "🟡", "ROSSO": "🔴"}


def _escape(value) -> str:
    return html.escape(str(value), quote=False)


def _number(value: float, decimals: int = 2) -> str:
    text = f"{value:,.{decimals}f}"

    return text.replace(",", "§").replace(".", ",").replace("§", ".")


def _signed(value: float, decimals: int = 1) -> str:
    return ("+" if value >= 0 else "−") + _number(abs(value), decimals)


def _day(value) -> str:
    return (value if isinstance(value, date) else date.fromisoformat(value)).strftime(
        "%d/%m"
    )


def format_signal(signal: Signal, strategy: Strategy) -> str:
    currency = MARKETS[signal.mercato].valuta
    at_stop = signal.importo_eur * signal.stop_pct
    report = f" · conti il {_day(signal.conti)}" if signal.conti else ""

    return (
        f"{ICONA_LATO[signal.lato]} <b>{signal.lato.upper()} · {_escape(signal.nome)}</b>"
        f" ({_escape(signal.ticker)}) · {_number(signal.prezzo)} {currency}\n"
        f"Stop {_number(signal.stop)}"
        f" ({_signed(-direction(signal.lato) * signal.stop_pct * 100)}%),"
        f" perdita circa {_number(at_stop, 0)} € su {_number(signal.importo_eur, 0)} €"
        f" · forza {_signed(signal.forza * 100, 0)}{report}"
    )


def format_signals(signals: list[Signal], strategy: Strategy) -> list[str]:
    lines = []

    for signal in signals:
        lines += [format_signal(signal, strategy), ""]

    gap = strategy.importo_max_eur * strategy.salto_stress_pct
    lines += [
        "<i>Forza: punti in più o in meno dell'indice in tre mesi. "
        f"Con un salto di prezzo contrario del {strategy.salto_stress_pct:.0%} "
        f"{_number(strategy.importo_max_eur, 0)} € ne perdono circa "
        f"{_number(gap, 0)}, anche con lo stop.</i>",
        "",
    ]

    return lines


def format_open(view: OpenView) -> str:
    p = view.posizione
    label = f"{ICONA_LATO[p.lato]} {_escape(p.nome)}"

    if view.in_attesa:
        return f"{label}: entra alla prossima apertura"

    return (
        f"{label}: {_signed(view.netto_pct * 100)}% ({_signed(view.netto_eur, 0)} €)"
        f" · seduta {view.sedute} di {p.sedute_max}"
    )


def format_closed(trade: ClosedTrade) -> str:
    icon = "✅" if trade.netto_eur > 0 else "❌"

    return (
        f"{icon} {trade.lato.upper()} {_escape(trade.nome)}: "
        f"{_signed(trade.netto_pct * 100)}% ({_signed(trade.netto_eur, 0)} €)"
        f" · {_escape(trade.motivo)}"
    )


def format_comparison(state: State, views: list[OpenView]) -> str:
    """Le regole contro gli stessi soldi nell'S&P 500 negli stessi giorni."""

    items = [i for i in [*state.chiuse, *views] if i.indice_eur is not None]

    if not items:
        return ""

    rules = sum(i.netto_eur for i in items)
    index = sum(i.indice_eur for i in items)
    gap = rules - index
    verdict = "avanti" if gap >= 0 else "indietro"

    return (
        f"📏 Stessi soldi nell'S&amp;P 500, stessi giorni: {_signed(index, 0)} € "
        f"(senza costi). Le regole sono <b>{verdict} di {_number(abs(gap), 0)} €</b>"
    )


def format_portfolio(state: State, views: list[OpenView]) -> str:
    if not state.inizio:
        return "<b>💼 Portafoglio simulato</b>\nNessuna operazione ancora."

    running = sum(v.netto_eur for v in views if not v.in_attesa)
    won = sum(t.netto_eur > 0 for t in state.chiuse)
    lines = [
        f"<b>💼 Portafoglio simulato</b> dal {_day(state.inizio)}",
        f"Chiuse: {len(state.chiuse)}, in utile {won}, "
        f"totale {_signed(state.totale_eur, 0)} € · Aperte: {len(views)}, "
        f"{_signed(running, 0)} €",
    ]
    comparison = format_comparison(state, views)

    if comparison:
        lines.append(comparison)

    lines += [format_open(v) for v in views]

    return "\n".join(lines)


def format_daily(result: DailyResult, state: State, strategy: Strategy) -> str:
    count = len(result.segnali)
    lines = [
        "<b>📈 Long e short</b>",
        f"<b>{result.controllati}</b> titoli controllati · "
        f"<b>{count}</b> {'segnale nuovo' if count == 1 else 'segnali nuovi'} · "
        f"<b>{len(result.aperte)}</b> posizioni simulate",
    ]

    for code, colour in result.termometro.items():
        lines.append(
            f"{ICONA_TERMOMETRO[colour]} {MARKETS[code].nome}: mercato {colour}"
            f" · dati al {_day(result.sedute[code])}"
        )

    lines += [f"⚠️ {_escape(error)}" for error in result.errori]

    if result.senza_prezzo:
        names = ", ".join(result.senza_prezzo[:5])
        more = len(result.senza_prezzo) - 5
        lines.append(
            f"⚠️ Senza dati sufficienti: {_escape(names)}"
            + (f" e altri {more}" if more > 0 else "")
        )

    verified = [s for s in result.segnali if s.verificato]
    trial = [s for s in result.segnali if not s.verificato]

    if verified:
        lines += ["", "<b>Segnali</b>", ""]
        lines += format_signals(verified, strategy)

    if trial:
        lines += [
            "",
            "<b>🧪 Solo simulazione, da non seguire</b>",
            "<i>Sullo storico queste regole non hanno dimostrato un vantaggio.</i>",
            "",
        ]
        lines += format_signals(trial, strategy)

    if not result.segnali:
        if result.termometro and set(result.termometro.values()) == {"GIALLO"}:
            reason = "Mercato incerto: oggi il bot non cerca segnali nuovi."
        else:
            reason = "Nessun titolo nuovo ha superato tutti i filtri."

        lines += ["", reason, ""]

    if result.scartati:
        lines += [
            "<b>Scartati per eventi vicini</b>",
            *(f"• {_escape(item)}" for item in result.scartati[:6]),
            "",
        ]

    if result.chiuse:
        lines += ["<b>Chiuse dall'ultimo aggiornamento</b>"]
        lines += [format_closed(t) for t in result.chiuse] + [""]

    lines += [
        format_portfolio(state, result.aperte),
        "",
        "<i>Segnali automatici con importi simulati: nessun ordine viene inviato "
        "e non sono una raccomandazione di investimento.</i>",
    ]

    return "\n".join(lines)


def format_ratings(result: DailyResult) -> str:
    """
    Tutti i titoli controllati, raggruppati per voto.

    Ogni gruppo è un riquadro richiudibile su una riga sola: chi divide i
    messaggi lunghi spezza tra le righe, e un tag non resta mai aperto.
    """

    lines = [
        f"<b>🏷 Tutti i {result.controllati} titoli, per voto</b>",
        "<i>Il voto conta quante delle 7 condizioni tecniche sono favorevoli. "
        "Accanto al nome c'è la forza: i punti in più o in meno dell'indice in "
        "tre mesi. Tocca un riquadro per aprirlo.</i>",
    ]

    for code, rated in result.voti.items():
        lines += ["", f"<b>{MARKETS[code].nome}</b> · {len(rated)} titoli"]

        for vote in range(VOTO_MASSIMO, -1, -1):
            group = [
                f"{_escape(r.nome)} {_signed(r.forza * 100, 0)}"
                for r in rated
                if r.voto == vote
            ]

            if not group:
                continue

            lines.append(f"<b>{vote}/{VOTO_MASSIMO}</b> · {len(group)}")
            lines += [
                f"<blockquote expandable>{block}</blockquote>"
                for block in _blocks(group)
            ]

    lines += ["", f"<i>{NOTA_VOTO}</i>"]

    return "\n".join(lines)


def _blocks(items: list[str], limit: int = 3000) -> list[str]:
    """Unisce le voci con una virgola in blocchi sotto il limite."""

    blocks, current = [], ""

    for item in items:
        candidate = f"{current}, {item}" if current else item

        if current and len(candidate) > limit:
            blocks.append(current)
            current = item
        else:
            current = candidate

    return blocks + [current] if current else blocks


def format_rules(strategy: Strategy) -> str:
    """Stato degli interruttori, per il comando /regole."""

    lines = ["<b>⚙️ Regole long e short</b>"]

    for side in SIDES:
        params = strategy.side(side)

        if params.attivo:
            status = "acceso"
        elif params.simulato:
            status = "solo simulazione"
        else:
            status = "spento"

        lines += [
            "",
            f"{ICONA_LATO[side]} <b>{side.upper()}</b>: {status}",
            f"Stop {_number(params.stop_atr, 1)} ATR, massimo {params.sedute_max} sedute",
        ]

        if params.nota:
            lines.append(f"<i>Prova sullo storico: {_escape(params.nota)}</i>")

    lines += [
        "",
        f"Importo massimo {_number(strategy.importo_max_eur, 0)} €, "
        f"perdita massima allo stop {_number(strategy.perdita_max_eur, 0)} €",
    ]

    return "\n".join(lines)
