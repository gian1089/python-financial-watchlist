"""Messaggi Telegram (HTML) per segnali e portafoglio simulato."""

import html
from datetime import date

from financial_watchlist.longshort.daily import DailyResult, Signal
from financial_watchlist.longshort.engine import direction
from financial_watchlist.longshort.market import MARKETS
from financial_watchlist.longshort.params import LONG, SIDES, Strategy
from financial_watchlist.longshort.portfolio import ClosedTrade, OpenView, State

ICONA_LATO = {"long": "🔼", "short": "🔽"}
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
    at_gap = signal.importo_eur * strategy.salto_stress_pct
    strong = "più forte" if signal.forza >= 0 else "più debole"
    jump = "ribasso" if signal.lato == LONG else "rialzo"

    lines = [
        f"{ICONA_LATO[signal.lato]} <b>{signal.lato.upper()} · {_escape(signal.nome)}</b>"
        f" ({_escape(signal.ticker)})",
        f"Prezzo {_number(signal.prezzo)} {currency} · stop {_number(signal.stop)}"
        f" ({_signed(-direction(signal.lato) * signal.stop_pct * 100)}%)"
        f" · massimo {signal.sedute_max} sedute",
        f"{_number(signal.importo_eur, 0)} € · allo stop perde circa {_number(at_stop, 0)} €"
        f", con un salto del {strategy.salto_stress_pct:.0%} al {jump}"
        f" circa {_number(at_gap, 0)} €",
        f"Perché: {strong} dell'indice di {_number(abs(signal.forza) * 100, 0)} punti"
        " in tre mesi, tendenza e mercato nella stessa direzione",
    ]

    if signal.conti:
        lines.append(f"Prossimi conti: {_day(signal.conti)}")

    return "\n".join(lines)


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
    lines += [format_open(v) for v in views]

    return "\n".join(lines)


def format_daily(result: DailyResult, state: State, strategy: Strategy) -> str:
    lines = ["<b>📈 Long e short</b>"]

    for code, colour in result.termometro.items():
        lines.append(
            f"{ICONA_TERMOMETRO[colour]} {MARKETS[code].nome}: mercato {colour}"
            f" · dati al {_day(result.sedute[code])}"
        )

    lines += [f"⚠️ {_escape(error)}" for error in result.errori]

    verified = [s for s in result.segnali if s.verificato]
    trial = [s for s in result.segnali if not s.verificato]

    if verified:
        lines += ["", "<b>Segnali</b>"]
        for signal in verified:
            lines += [format_signal(signal, strategy), ""]

    if trial:
        lines += [
            "",
            "<b>🧪 Solo simulazione, da non seguire</b>",
            "<i>Sullo storico queste regole non hanno dimostrato un vantaggio.</i>",
            "",
        ]
        for signal in trial:
            lines += [format_signal(signal, strategy), ""]

    if not result.segnali:
        lines += ["", "Nessun segnale nuovo oggi.", ""]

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
