"""
Bot Telegram per consultare la Watchlist dal telefono.

Comandi disponibili:
    /report              analizza tutta la Watchlist
    /analizza TICKER     dettaglio di un singolo titolo
    /lista               titoli presenti nella Watchlist
    /aggiungi TICKER     aggiunge un titolo (nome facoltativo)
    /rimuovi TICKER      rimuove un titolo
    /segnali             segnali long e short dell'ultima seduta
    /portafoglio         portafoglio simulato
    /regole              stato delle regole long e short
    /posizioni           le tue posizioni e gli avvisi di prezzo
    /posizione           inserisce una posizione: Eni 50 14,20
    /uscita              cambia il livello d'uscita: Eni 13,10
    /chiudi              toglie una posizione: Eni
    /avvisa              avviso di prezzo: Nvidia sotto 120
    /togli               toglie un avviso: Nvidia
    /agenda              borse chiuse e dati importanti in arrivo
    /aiuto               elenco dei comandi

Scrivere solo il ticker (es. ENI.MI) equivale a /analizza.
Inviare il CSV delle operazioni di Trade Republic aggiorna le posizioni.

Se resta acceso, il bot controlla da solo gli avvisi di prezzo e i
livelli d'uscita ogni quarto d'ora.

Il bot può inoltre inviare un riepilogo automatico nei giorni feriali
e, con l'opzione --invia-report, inviare un solo report e terminare
(utile con GitHub Actions o con un'operazione pianificata).
L'opzione --invia-segnali fa lo stesso con l'aggiunta dei segnali
long e short, e aggiorna il portafoglio simulato.
L'opzione --ascolta risponde ai messaggi arrivati nel frattempo,
controlla gli avvisi di prezzo e termina: pianificata ogni mezz'ora
sostituisce un bot sempre acceso.

Configurazione tramite variabili d'ambiente o file .env:
    TELEGRAM_BOT_TOKEN    token ottenuto da @BotFather (obbligatorio)
    TELEGRAM_CHAT_ID      chat autorizzate, separate da virgola
    TELEGRAM_REPORT_TIME  orario del riepilogo (default 18:00, "off" per disattivarlo)
    TELEGRAM_TIMEZONE     fuso orario (default Europe/Rome)
"""

import argparse
import asyncio
import functools
import html
import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pandas as pd
from telegram import Bot, BotCommand, Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from financial_watchlist import personal, trade_republic
from financial_watchlist.agenda import load_agenda, needs_update, upcoming
from financial_watchlist.analyzer import analyze_ticker
from financial_watchlist.config import PROJECT_ROOT
from financial_watchlist.data_provider import MarketDataError
from financial_watchlist.longshort.daily import DailyResult, run_daily
from financial_watchlist.longshort.messages import (
    format_daily,
    format_portfolio,
    format_ratings,
    format_rules,
)
from financial_watchlist.longshort.params import load_strategy
from financial_watchlist.longshort.portfolio import State, load_state, save_state
from financial_watchlist.personal_messages import (
    AIUTO_PERSONALE,
    format_agenda,
    format_alert,
    format_brief,
    format_holding,
    format_import,
    format_personal,
    format_triggered,
)
from financial_watchlist.report import run_watchlist
from financial_watchlist.signals import build_conditions
from financial_watchlist.watchlist import (
    add_ticker,
    load_watchlist,
    remove_ticker,
)

logger = logging.getLogger(__name__)

# Limite Telegram: 4096 caratteri per messaggio.
MAX_MESSAGE_LENGTH = 4000

# Un'esportazione con migliaia di operazioni resta ben sotto.
MAX_FILE_BYTES = 5_000_000

DEFAULT_REPORT_TIME = "18:00"
DEFAULT_TIMEZONE = "Europe/Rome"

# Ogni quanto il bot sempre acceso controlla avvisi e livelli d'uscita.
ALERTS_INTERVAL = timedelta(minutes=15)

# Lunedì-venerdì (in python-telegram-bot 0 = domenica).
WEEKDAYS = (1, 2, 3, 4, 5)

TICKER_PATTERN = re.compile(r"^\^?[A-Z0-9][A-Z0-9.\-=]{0,19}$")

JUDGMENT_ICONS = {
    "POSSIBILE ACQUISTO - CONFERMARE": "🟢",
    "ATTENDERE CONFERMA": "🟡",
    "NESSUN INGRESSO - MONITORARE": "⚪",
    "DEBOLE - NON ANTICIPARE": "🔴",
    "DATI INSUFFICIENTI": "⚠️",
    "NON DISPONIBILE": "⚠️",
}

BOT_COMMANDS = [
    ("report", "Analizza tutta la Watchlist"),
    ("analizza", "Dettaglio di un titolo, es. /analizza ENI.MI"),
    ("lista", "Titoli nella Watchlist"),
    ("aggiungi", "Aggiunge un titolo, es. /aggiungi ENI.MI Eni"),
    ("rimuovi", "Rimuove un titolo, es. /rimuovi ENI.MI"),
    ("segnali", "Segnali long e short dell'ultima seduta"),
    ("portafoglio", "Portafoglio simulato"),
    ("regole", "Stato delle regole long e short"),
    ("posizioni", "Le tue posizioni e gli avvisi"),
    ("posizione", "Inserisce una posizione, es. /posizione Eni 50 14,20"),
    ("uscita", "Cambia il livello d'uscita, es. /uscita Eni 13,10"),
    ("chiudi", "Toglie una posizione, es. /chiudi Eni"),
    ("avvisa", "Avviso di prezzo, es. /avvisa Nvidia sotto 120"),
    ("togli", "Toglie un avviso, es. /togli Nvidia"),
    ("agenda", "Borse chiuse e dati importanti in arrivo"),
    ("aiuto", "Elenco dei comandi"),
]

DISCLAIMER = (
    "<i>Valutazione tecnica automatica: non è una raccomandazione "
    "di investimento.</i>"
)


# ---------------------------------------------------------------------------
# Configurazione
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BotSettings:
    """Parametri di funzionamento del bot."""

    token: str
    chat_ids: tuple[int, ...]
    report_time: time | None
    timezone: ZoneInfo


def _parse_chat_ids(raw: str) -> tuple[int, ...]:
    chat_ids = []

    for part in raw.replace(";", ",").split(","):
        part = part.strip()

        if not part:
            continue

        try:
            chat_ids.append(int(part))
        except ValueError:
            raise ValueError(
                f"TELEGRAM_CHAT_ID non valido: '{part}' non è un numero."
            ) from None

    return tuple(dict.fromkeys(chat_ids))


def _parse_report_time(raw: str, timezone: ZoneInfo) -> time | None:
    raw = raw.strip().lower()

    if raw in {"", "off", "no", "0", "false"}:
        return None

    match = re.fullmatch(r"(\d{1,2})[:.](\d{2})", raw)

    if not match:
        raise ValueError(
            f"TELEGRAM_REPORT_TIME non valido: '{raw}'. Usa il formato HH:MM."
        )

    hour, minute = int(match.group(1)), int(match.group(2))

    if hour > 23 or minute > 59:
        raise ValueError(
            f"TELEGRAM_REPORT_TIME non valido: '{raw}'. Usa il formato HH:MM."
        )

    return time(hour, minute, tzinfo=timezone)


def load_settings(env: Mapping[str, str] | None = None) -> BotSettings:
    """Legge la configurazione dalle variabili d'ambiente."""

    env = os.environ if env is None else env

    token = env.get("TELEGRAM_BOT_TOKEN", "").strip()

    if not token:
        raise ValueError(
            "Manca TELEGRAM_BOT_TOKEN: crea il bot con @BotFather "
            "e inserisci il token nel file .env."
        )

    timezone_name = env.get("TELEGRAM_TIMEZONE", "").strip() or DEFAULT_TIMEZONE

    try:
        timezone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(
            f"TELEGRAM_TIMEZONE non valido: '{timezone_name}'."
        ) from None

    return BotSettings(
        token=token,
        chat_ids=_parse_chat_ids(env.get("TELEGRAM_CHAT_ID", "")),
        report_time=_parse_report_time(
            env.get("TELEGRAM_REPORT_TIME", DEFAULT_REPORT_TIME),
            timezone,
        ),
        timezone=timezone,
    )


# ---------------------------------------------------------------------------
# Formattazione dei messaggi
# ---------------------------------------------------------------------------


def normalize_ticker(raw: str) -> str:
    """Restituisce il ticker in maiuscolo oppure solleva ValueError."""

    ticker = raw.strip().upper()

    if not TICKER_PATTERN.fullmatch(ticker):
        raise ValueError(
            f"'{raw.strip()}' non sembra un ticker valido. "
            "Esempi: ENI.MI, ISP.MI, AAPL."
        )

    return ticker


def _escape(value) -> str:
    return html.escape(str(value), quote=False)


def _is_missing(value) -> bool:
    return value is None or (not isinstance(value, str) and pd.isna(value))


def _text(value) -> str:
    return "" if _is_missing(value) else str(value).strip()


def format_number(value, decimals: int = 2) -> str:
    """Formatta un numero all'italiana: 1.234,56."""

    if _is_missing(value):
        return "n.d."

    text = f"{float(value):,.{decimals}f}"

    return text.replace(",", "§").replace(".", ",").replace("§", ".")


def _parse_date(value) -> date | None:
    if _is_missing(value) or value == "":
        return None

    try:
        return pd.Timestamp(value).date()
    except (ValueError, TypeError):
        return None


def format_date(value) -> str:
    parsed = _parse_date(value)

    return parsed.strftime("%d/%m/%Y") if parsed else "n.d."


def _judgment_label(judgment: str) -> str:
    return str(judgment).capitalize()


def _icon(judgment: str) -> str:
    return JUDGMENT_ICONS.get(str(judgment), "•")


def latest_report_date(report: pd.DataFrame) -> date | None:
    """Data più recente tra i titoli analizzati correttamente."""

    if report.empty:
        return None

    ok_rows = report[report["Stato"] == "OK"]

    dates = [_parse_date(value) for value in ok_rows["Data"]]
    dates = [value for value in dates if value is not None]

    return max(dates) if dates else None


def format_report(report: pd.DataFrame, title: str = "Watchlist") -> str:
    """Riepilogo della Watchlist, ordinato per score."""

    if report.empty:
        return (
            "La Watchlist è vuota.\n"
            "Aggiungi un titolo con /aggiungi TICKER, es. /aggiungi ENI.MI"
        )

    ok_rows = report[report["Stato"] == "OK"].copy()
    error_rows = report[report["Stato"] != "OK"]

    ok_rows["_score"] = pd.to_numeric(ok_rows["Score"], errors="coerce")
    ok_rows = ok_rows.sort_values("_score", ascending=False, kind="stable")

    header = f"<b>📊 {_escape(title)}</b>"

    report_date = latest_report_date(report)

    if report_date:
        header += f" · dati al {report_date.strftime('%d/%m/%Y')}"

    lines = [header]

    counts = {}

    for judgment in ok_rows["Giudizio"]:
        icon = _icon(judgment)
        counts[icon] = counts.get(icon, 0) + 1

    if len(error_rows):
        counts["⚠️"] = counts.get("⚠️", 0) + len(error_rows)

    if counts:
        lines.append(" · ".join(f"{icon} {count}" for icon, count in counts.items()))

    for _, row in ok_rows.iterrows():
        name = f" {_escape(_text(row['Nome']))}" if _text(row["Nome"]) else ""
        score = "n.d." if _is_missing(row["_score"]) else f"{int(row['_score'])}/7"

        lines.append("")
        lines.append(
            f"{_icon(row['Giudizio'])} <b>{_escape(row['Ticker'])}</b>{name}"
            f" — <b>{score}</b>"
        )
        lines.append(
            f"{_escape(_judgment_label(row['Giudizio']))}"
            f" · {format_number(row['Prezzo'])}"
        )

    for _, row in error_rows.iterrows():
        reason = _text(row["Motivazione"]) or "errore sconosciuto"

        if len(reason) > 150:
            reason = reason[:147] + "..."

        lines.append("")
        lines.append(f"⚠️ <b>{_escape(row['Ticker'])}</b> — non disponibile")
        lines.append(f"<i>{_escape(reason)}</i>")

    lines.append("")
    lines.append("Dettaglio: /analizza TICKER")
    lines.append(DISCLAIMER)

    return "\n".join(lines)


def format_analysis(result: dict, name: str = "") -> str:
    """Scheda di dettaglio di un singolo titolo."""

    analysis: pd.DataFrame = result["analysis"]
    info = result.get("info") or {}
    judgment = result["judgment"]

    latest = analysis.iloc[-1]

    name = name or info.get("longName") or info.get("shortName") or ""
    currency = info.get("currency") or ""

    title = f"{_icon(judgment)} <b>{_escape(result['ticker'])}</b>"

    if name:
        title += f" · {_escape(name)}"

    lines = [
        title,
        f"Dati al {format_date(analysis.index[-1])}",
        "",
        f"<b>{result['score']}/7</b> · {_escape(_judgment_label(judgment))}",
        "",
        f"Prezzo: <b>{format_number(latest.get('Close'))}</b>"
        + (f" {_escape(currency)}" if currency else ""),
        "SMA 20 · 50 · 200: "
        f"{format_number(latest.get('SMA_20'))} · "
        f"{format_number(latest.get('SMA_50'))} · "
        f"{format_number(latest.get('SMA_200'))}",
    ]

    rsi_line = f"RSI 14: {format_number(latest.get('RSI_14'), 1)}"

    if len(analysis) >= 2:
        rsi_line += (
            f" (seduta prec. {format_number(analysis.iloc[-2].get('RSI_14'), 1)})"
        )

    lines.append(rsi_line)
    lines.append(
        f"MACD: {format_number(latest.get('MACD'), 3)}"
        f" · Signal {format_number(latest.get('MACD_SIGNAL'), 3)}"
    )
    lines.append(f"ATR 14: {format_number(latest.get('ATR_14'))}")

    if judgment != "DATI INSUFFICIENTI" and len(analysis) >= 2:
        conditions = build_conditions(analysis.iloc[-1], analysis.iloc[-2])

        lines.append("")

        for condition, passed in conditions.items():
            lines.append(f"{'✅' if passed else '❌'} {_escape(condition)}")
    else:
        lines.append("")
        lines.append(f"<i>{_escape(result['message'])}</i>")

    lines.append("")
    lines.append(DISCLAIMER)

    return "\n".join(lines)


def format_watchlist(data: pd.DataFrame) -> str:
    if data.empty:
        return (
            "La Watchlist è vuota.\n"
            "Aggiungi un titolo con /aggiungi TICKER, es. /aggiungi ENI.MI"
        )

    lines = [f"<b>📋 Watchlist</b> ({len(data)} titoli)", ""]

    for _, row in data.iterrows():
        name = f" {_escape(_text(row['Nome']))}" if _text(row["Nome"]) else ""
        lines.append(f"• <b>{_escape(row['Ticker'])}</b>{name}")

    return "\n".join(lines)


def format_help() -> str:
    lines = ["<b>Financial Watchlist</b>", ""]

    for command, description in BOT_COMMANDS:
        lines.append(f"/{command} — {_escape(description)}")

    lines.append("")
    lines.append("Puoi anche scrivere solo il ticker, es. <code>ENI.MI</code>.")
    lines.append("")
    lines.append(f"<b>Posizioni e avvisi</b>\n{AIUTO_PERSONALE}")
    lines.append("")
    lines.append(DISCLAIMER)

    return "\n".join(lines)


def split_message(text: str, limit: int = MAX_MESSAGE_LENGTH) -> list[str]:
    """Divide un testo lungo in più messaggi, spezzando tra le righe."""

    if len(text) <= limit:
        return [text]

    chunks = []
    current = ""

    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]

        candidate = f"{current}\n{line}" if current else line

        if len(candidate) > limit:
            chunks.append(current)
            current = line
        else:
            current = candidate

    if current:
        chunks.append(current)

    return chunks


# ---------------------------------------------------------------------------
# Gestori dei comandi
# ---------------------------------------------------------------------------


async def _run_blocking(context: ContextTypes.DEFAULT_TYPE, func, *args, **kwargs):
    """
    Esegue una funzione bloccante (Yahoo Finance, lettura/scrittura CSV)
    in un thread separato, una operazione alla volta.
    """

    lock: asyncio.Lock = context.bot_data["lock"]

    async with lock:
        return await asyncio.to_thread(func, *args, **kwargs)


async def _reply(update: Update, text: str) -> None:
    for chunk in split_message(text):
        await update.effective_message.reply_text(chunk, parse_mode=ParseMode.HTML)


def authorized(handler):
    """Consente l'uso del bot solo alle chat configurate."""

    @functools.wraps(handler)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        settings: BotSettings = context.bot_data["settings"]
        chat = update.effective_chat

        if chat is None:
            return None

        if chat.id in settings.chat_ids:
            return await handler(update, context)

        if not settings.chat_ids and update.effective_message:
            # Primo avvio: il bot comunica l'id da inserire nella configurazione.
            await update.effective_message.reply_text(
                f"Il tuo chat id è <code>{chat.id}</code>.\n\n"
                "Inseriscilo in TELEGRAM_CHAT_ID nel file .env "
                "e riavvia il bot.",
                parse_mode=ParseMode.HTML,
            )
        else:
            logger.warning("Messaggio ignorato da una chat non autorizzata.")

        return None

    return wrapper


@authorized
async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _reply(update, format_help())


@authorized
async def report_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    status = await update.effective_message.reply_text("⏳ Analizzo la Watchlist…")

    report = await _run_blocking(context, run_watchlist)

    chunks = split_message(format_report(report))

    await status.edit_text(chunks[0], parse_mode=ParseMode.HTML)

    for chunk in chunks[1:]:
        await update.effective_message.reply_text(chunk, parse_mode=ParseMode.HTML)


async def _analyze_and_reply(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    raw_ticker: str,
) -> None:
    try:
        ticker = normalize_ticker(raw_ticker)
    except ValueError as error:
        await _reply(update, _escape(error))
        return

    await update.effective_chat.send_action(ChatAction.TYPING)

    try:
        result = await _run_blocking(context, analyze_ticker, ticker)
    except MarketDataError:
        await _reply(
            update,
            "Yahoo Finance non risponde in questo momento. Riprova tra poco.",
        )
        return
    except ValueError as error:
        await _reply(
            update,
            f"Nessun dato per <b>{_escape(ticker)}</b>: {_escape(error)}\n"
            "Controlla il ticker: per Borsa Italiana finisce con .MI.",
        )
        return

    # Usa il nome della Watchlist, se il titolo è presente.
    watchlist = await _run_blocking(context, load_watchlist)
    names = dict(zip(watchlist["Ticker"], watchlist["Nome"]))

    await _reply(update, format_analysis(result, name=names.get(ticker, "")))


@authorized
async def analyze_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await _reply(update, "Indica il ticker, es. <code>/analizza ENI.MI</code>")
        return

    await _analyze_and_reply(update, context, context.args[0])


@authorized
async def text_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = (update.effective_message.text or "").strip()

    if TICKER_PATTERN.fullmatch(text.upper()):
        await _analyze_and_reply(update, context, text)
    else:
        await _reply(update, "Non ho capito. Scrivi un ticker (es. ENI.MI) o /aiuto.")


@authorized
async def list_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    data = await _run_blocking(context, load_watchlist)

    await _reply(update, format_watchlist(data))


@authorized
async def add_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await _reply(
            update,
            "Indica il ticker e, se vuoi, il nome:\n"
            "<code>/aggiungi ENI.MI Eni</code>",
        )
        return

    try:
        ticker = normalize_ticker(context.args[0])
    except ValueError as error:
        await _reply(update, _escape(error))
        return

    name = " ".join(context.args[1:]).strip()

    watchlist = await _run_blocking(context, load_watchlist)

    if ticker in watchlist["Ticker"].values:
        await _reply(update, f"<b>{_escape(ticker)}</b> è già nella Watchlist.")
        return

    await update.effective_chat.send_action(ChatAction.TYPING)

    # Verifica che Yahoo Finance conosca il ticker prima di aggiungerlo.
    try:
        result = await _run_blocking(context, analyze_ticker, ticker)
    except MarketDataError:
        await _reply(
            update,
            "Yahoo Finance non risponde, non posso verificare il ticker. "
            "Riprova tra poco.",
        )
        return
    except ValueError:
        await _reply(
            update,
            f"Yahoo Finance non trova <b>{_escape(ticker)}</b>. "
            "Controlla il ticker: per Borsa Italiana finisce con .MI.",
        )
        return

    info = result.get("info") or {}
    name = name or info.get("longName") or info.get("shortName") or ""

    try:
        data = await _run_blocking(context, add_ticker, ticker, name)
    except ValueError as error:
        await _reply(update, _escape(error))
        return

    label = f"<b>{_escape(ticker)}</b>" + (f" ({_escape(name)})" if name else "")

    await _reply(
        update,
        f"✅ {label} aggiunto. Titoli in Watchlist: {len(data)}.\n\n"
        f"Oggi: {_icon(result['judgment'])} {result['score']}/7 · "
        f"{_escape(_judgment_label(result['judgment']))}",
    )


@authorized
async def remove_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await _reply(update, "Indica il ticker, es. <code>/rimuovi ENI.MI</code>")
        return

    ticker = context.args[0].strip().upper()

    try:
        data = await _run_blocking(context, remove_ticker, ticker)
    except ValueError as error:
        await _reply(update, _escape(error))
        return

    await _reply(
        update,
        f"🗑 <b>{_escape(ticker)}</b> rimosso. Titoli in Watchlist: {len(data)}.",
    )


def preview_daily(ripeti: bool = False) -> tuple[DailyResult, State]:
    """
    Calcola segnali e portafoglio senza salvarli.

    Con ripeti=True comprende i segnali già registrati nell'ultima seduta.

    Lo stato lo scrive solo --invia-segnali: così consultare il bot
    non altera il portafoglio simulato.
    """

    state = load_state()

    now = datetime.now(timezone.utc)

    return run_daily(state, load_strategy(), now, ripeti=ripeti), state


@authorized
async def signals_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    status = await update.effective_message.reply_text("⏳ Cerco i segnali…")

    result, state = await _run_blocking(context, preview_daily, ripeti=True)
    chunks = split_message(format_daily(result, state, load_strategy()))
    chunks += split_message(format_ratings(result))

    await status.edit_text(chunks[0], parse_mode=ParseMode.HTML)

    for chunk in chunks[1:]:
        await update.effective_message.reply_text(chunk, parse_mode=ParseMode.HTML)


@authorized
async def portfolio_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_chat.send_action(ChatAction.TYPING)

    result, state = await _run_blocking(context, preview_daily)

    await _reply(update, format_portfolio(state, result.aperte))


@authorized
async def rules_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _reply(update, format_rules(load_strategy()))


# ---------------------------------------------------------------------------
# Dati personali: vivono in un messaggio fissato nella chat, mai nel repository
# ---------------------------------------------------------------------------


class OtherPinnedMessage(ValueError):
    """Un messaggio fissato da altri copre quello con i dati."""

    def __init__(self) -> None:
        super().__init__(
            "C'è un altro messaggio fissato in questa chat e copre quello con i "
            "tuoi dati. Toglilo dai fissati e riprova: finché resta lì non leggo "
            "posizioni e avvisi e non controllo i prezzi. Non ho cancellato nulla."
        )


async def load_personal(bot: Bot, chat_id: int) -> tuple[personal.PersonalData, object]:
    """
    Legge i dati dal messaggio fissato. Restituisce anche il messaggio.

    Telegram mostra solo il messaggio fissato più recente: se è di altri non
    si può sapere se sotto ci sono dei dati, quindi non si riparte da zero.
    """

    message = (await bot.get_chat(chat_id)).pinned_message

    if message is None:
        return personal.PersonalData(), None

    if (
        not (message.text or "").startswith(personal.INTESTAZIONE)
        or message.from_user is None
        or message.from_user.id != bot.id
    ):
        raise OtherPinnedMessage

    return personal.parse(message.text), message


async def save_personal(
    bot: Bot, chat_id: int, data: personal.PersonalData, message
) -> None:
    text = personal.dump(data)

    if len(text) > MAX_MESSAGE_LENGTH:
        raise ValueError("Hai raggiunto il massimo di posizioni e avvisi.")

    if message is None:
        sent = await bot.send_message(chat_id, text, disable_notification=True)
        await bot.pin_chat_message(
            chat_id, sent.message_id, disable_notification=True
        )
    elif text != message.text:
        await bot.edit_message_text(
            text, chat_id=chat_id, message_id=message.message_id
        )


def personal_command(example: str):
    """Risponde con l'errore e un esempio quando il comando non è leggibile."""

    def decorator(handler):
        @authorized
        @functools.wraps(handler)
        async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            try:
                async with context.bot_data["personal_lock"]:
                    await handler(update, context, " ".join(context.args or []))
            except OtherPinnedMessage as error:
                await _reply(update, f"⚠️ {_escape(error)}")
            except ValueError as error:
                await _reply(
                    update, f"{_escape(error)}\nEsempio: <code>{example}</code>"
                )

        return wrapper

    return decorator


async def _quote_of(context, ticker: str) -> personal.Quote:
    quotes = await _run_blocking(context, personal.fetch_quotes, [ticker])

    if ticker not in quotes:
        raise ValueError(f"Non trovo il prezzo di {ticker}: controlla il titolo.")

    return quotes[ticker]


@personal_command("/posizione Eni 50 14,20")
async def holding_command(update, context, text: str) -> None:
    name, quantity, price, stop = personal.parse_holding(text)
    ticker, label = await _run_blocking(context, personal.resolve_ticker, name)
    quote = await _quote_of(context, ticker)

    proposed = stop is None

    if proposed:
        stop = personal.proposed_stop(quote)

    data, message = await load_personal(context.bot, update.effective_chat.id)
    replaced = any(h.ticker == ticker for h in data.posizioni)
    holding = personal.Holding(
        ticker, label, quantity, price, personal.round_stop(stop)
    )
    data.posizioni = [h for h in data.posizioni if h.ticker != ticker] + [holding]
    await save_personal(context.bot, update.effective_chat.id, data, message)

    lines = [
        "✅ Posizione aggiornata." if replaced else "✅ Posizione inserita.",
        format_holding(holding, quote),
    ]

    if abs(quote.prezzo / price - 1) > 0.4:
        lines.append(
            "⚠️ Il prezzo che hai scritto è molto lontano da quello attuale: "
            "controlla che sia in euro e per una sola azione."
        )

    if proposed:
        lines.append(
            "<i>Il livello d'uscita l'ho calcolato io da quanto oscilla il titolo: "
            "è indicativo. Per cambiarlo: /uscita</i>"
        )

    await _reply(update, "\n".join(lines))


@personal_command("/uscita Eni 13,10")
async def stop_command(update, context, text: str) -> None:
    name, _, price = text.strip().rpartition(" ")

    if not name:
        raise ValueError("Scrivi titolo e livello d'uscita in euro.")

    stop = personal.parse_number(price)
    ticker, label = await _run_blocking(context, personal.resolve_ticker, name)
    data, message = await load_personal(context.bot, update.effective_chat.id)

    if not any(h.ticker == ticker for h in data.posizioni):
        raise ValueError(f"{label} non è tra le tue posizioni.")

    data.posizioni = [
        replace(h, uscita=stop, avvisato=False) if h.ticker == ticker else h
        for h in data.posizioni
    ]
    await save_personal(context.bot, update.effective_chat.id, data, message)
    await _reply(
        update,
        f"✅ {_escape(label)}: livello d'uscita a {format_number(stop)} €.",
    )


async def _remove_entry(update, context, text: str, kind: str, missing: str) -> None:
    if not text.strip():
        raise ValueError("Scrivi il titolo da togliere.")

    ticker, label = await _run_blocking(context, personal.resolve_ticker, text)
    data, message = await load_personal(context.bot, update.effective_chat.id)
    items = getattr(data, kind)
    kept = [item for item in items if item.ticker != ticker]

    if len(kept) == len(items):
        raise ValueError(f"{label} {missing}")

    setattr(data, kind, kept)
    await save_personal(context.bot, update.effective_chat.id, data, message)
    await _reply(update, f"🗑 {_escape(label)}: tolto.")


@personal_command("/chiudi Eni")
async def close_command(update, context, text: str) -> None:
    await _remove_entry(
        update, context, text, "posizioni", "non è tra le tue posizioni."
    )


@personal_command("/togli Nvidia")
async def unalert_command(update, context, text: str) -> None:
    await _remove_entry(update, context, text, "avvisi", "non ha avvisi attivi.")


@personal_command("/avvisa Nvidia sotto 120")
async def alert_command(update, context, text: str) -> None:
    name, way, price = personal.parse_alert(text)
    ticker, label = await _run_blocking(context, personal.resolve_ticker, name)
    quote = await _quote_of(context, ticker)
    alert = personal.PriceAlert(ticker, label, way, price)

    if alert.reached(quote.prezzo):
        raise ValueError(
            f"{label} è già a {format_number(quote.prezzo)} €, "
            f"cioè {way} {format_number(price)} €."
        )

    data, message = await load_personal(context.bot, update.effective_chat.id)
    data.avvisi = [
        a for a in data.avvisi if (a.ticker, a.verso) != (ticker, way)
    ] + [alert]
    await save_personal(context.bot, update.effective_chat.id, data, message)
    await _reply(update, "✅ Avviso attivo.\n" + format_alert(alert, quote))


@authorized
async def holdings_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        data, _ = await load_personal(context.bot, update.effective_chat.id)
    except OtherPinnedMessage as error:
        await _reply(update, f"⚠️ {_escape(error)}")
        return

    today = datetime.now(context.bot_data["settings"].timezone).date()
    quotes = await _run_blocking(context, personal.fetch_quotes, data.tickers)
    notes = await _run_blocking(
        context, personal.fetch_notes, [h.ticker for h in data.posizioni], today
    )

    await _reply(update, format_personal(data, quotes, notes))


@authorized
async def pinned_notice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Avvisa subito se il messaggio appena fissato copre i dati personali."""

    try:
        await load_personal(context.bot, update.effective_chat.id)
    except OtherPinnedMessage as error:
        await _reply(update, f"⚠️ {_escape(error)}")


@authorized
async def document_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Aggiorna le posizioni dal CSV delle operazioni di Trade Republic."""

    message, chat_id = update.effective_message, update.effective_chat.id
    document = message.document

    if not (document.file_name or "").lower().endswith(".csv"):
        await _reply(
            update, "So leggere solo il CSV delle operazioni di Trade Republic."
        )
        return

    if (document.file_size or 0) > MAX_FILE_BYTES:
        await _reply(update, "Il file è troppo grande per essere un'esportazione.")
        return

    try:
        content = await (await document.get_file()).download_as_bytearray()
        export = trade_republic.parse_export(bytes(content).decode("utf-8-sig"))

        async with context.bot_data["personal_lock"]:
            data, pinned = await load_personal(context.bot, chat_id)
            result = await _run_blocking(context, trade_republic.merge, data, export)
            await save_personal(context.bot, chat_id, result.dati, pinned)
    except UnicodeDecodeError:
        await _reply(update, "Non riesco a leggere il file: esportalo di nuovo.")
        return
    except ValueError as error:
        await _reply(update, f"{_escape(error)}\nNon ho cambiato nulla.")
        return
    except Exception as error:  # noqa: BLE001 - il motivo non va nei log pubblici
        logger.error("File non elaborato (%s).", type(error).__name__)
        await _reply(update, "⚠️ Non sono riuscito a leggere il file. Riprova tra poco.")
        return

    await _reply(update, format_import(export, result))

    # Il file contiene IBAN e nomi: meglio non lasciarlo nella chat.
    try:
        await context.bot.delete_message(chat_id, message.message_id)
        await _reply(update, "🔒 Ho cancellato il file da questa chat: contiene IBAN e nomi.")
    except TelegramError:
        await _reply(update, "🔒 Cancella tu il file da questa chat: contiene IBAN e nomi.")


def build_agenda(today: date) -> str:
    events = load_agenda()

    return format_agenda(upcoming(events, today), today, needs_update(events, today))


@authorized
async def agenda_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    today = datetime.now(context.bot_data["settings"].timezone).date()

    await _reply(update, build_agenda(today))


async def _on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("Errore non gestito nel bot", exc_info=context.error)

    if isinstance(update, Update) and update.effective_message:
        await update.effective_message.reply_text(
            "⚠️ Qualcosa è andato storto. Riprova tra poco."
        )


# ---------------------------------------------------------------------------
# Riepilogo automatico
# ---------------------------------------------------------------------------


def reference_day(now: datetime) -> date:
    """
    Giorno di borsa a cui si riferisce un report inviato adesso.

    GitHub può avviare un workflow serale anche dopo mezzanotte: fino a
    mezzogiorno il giorno di riferimento è quello precedente.
    """

    return now.date() if now.hour >= 12 else now.date() - timedelta(days=1)


def is_quiet_hour(now: datetime) -> bool:
    """Di notte i messaggi arrivano senza suoneria."""

    return now.hour >= 22 or now.hour < 8


def should_send_report(report: pd.DataFrame, today: date) -> bool:
    """
    Evita di ripetere il report nei giorni di borsa chiusa:
    lo invia se ci sono dati di oggi oppure se nessun titolo
    è stato analizzato (così gli errori vengono segnalati).
    """

    report_date = latest_report_date(report)

    return report_date is None or report_date >= today


async def _send_to_chats(
    bot: Bot, chat_ids, text: str, silent: bool = False
) -> None:
    for chat_id in chat_ids:
        for chunk in split_message(text):
            await bot.send_message(
                chat_id,
                chunk,
                parse_mode=ParseMode.HTML,
                disable_notification=silent,
            )


async def daily_report_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: BotSettings = context.bot_data["settings"]

    report = await _run_blocking(context, run_watchlist)

    today = reference_day(datetime.now(settings.timezone))

    if not should_send_report(report, today):
        logger.info("Nessun dato di oggi (borsa chiusa?): riepilogo non inviato.")
        return

    await _send_to_chats(
        context.bot,
        settings.chat_ids,
        format_report(report, title="Riepilogo di fine giornata"),
    )


async def send_report_once(settings: BotSettings, force: bool = False) -> bool:
    """Invia un solo report alle chat configurate (per GitHub Actions)."""

    if not settings.chat_ids:
        raise ValueError("Imposta TELEGRAM_CHAT_ID per inviare il report.")

    report = await asyncio.to_thread(run_watchlist)

    today = reference_day(datetime.now(settings.timezone))

    if not force and not should_send_report(report, today):
        logger.info("Nessun dato di oggi (borsa chiusa?): report non inviato.")
        return False

    async with Bot(settings.token) as bot:
        await _send_to_chats(
            bot,
            settings.chat_ids,
            format_report(report, title="Riepilogo di fine giornata"),
        )

    return True


async def build_brief(bot: Bot, chat_id: int, today: date) -> str:
    """Resoconto personale: posizioni, avvisi e agenda."""

    try:
        data, _ = await load_personal(bot, chat_id)
        quotes = await asyncio.to_thread(personal.fetch_quotes, data.tickers)
        notes = await asyncio.to_thread(
            personal.fetch_notes, [h.ticker for h in data.posizioni], today
        )
        section = format_personal(data, quotes, notes)
    except OtherPinnedMessage as error:
        section = f"⚠️ {_escape(error)}"
    except Exception:  # noqa: BLE001 - il motivo non va nei log pubblici
        logger.error("Resoconto personale non disponibile.")
        section = "⚠️ Non sono riuscito a leggere le tue posizioni."

    return format_brief(today, build_agenda(today), section)


async def check_price_alerts(bot: Bot, chat_id: int) -> int:
    """Controlla avvisi e livelli d'uscita. Restituisce quanti sono scattati."""

    data, message = await load_personal(bot, chat_id)

    if not data.tickers:
        return 0

    quotes = await asyncio.to_thread(personal.fetch_quotes, data.tickers)
    updated, triggered = personal.check_prices(data, quotes)

    for item in triggered:
        await bot.send_message(
            chat_id, format_triggered(item), parse_mode=ParseMode.HTML
        )

    if updated != data:
        await save_personal(bot, chat_id, updated, message)

    return len(triggered)


async def price_alerts_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Controllo periodico degli avvisi, per il bot sempre acceso."""

    for chat_id in context.bot_data["settings"].chat_ids:
        try:
            async with context.bot_data["personal_lock"], context.bot_data["lock"]:
                await check_price_alerts(context.bot, chat_id)
        except Exception as error:  # noqa: BLE001 - il motivo non va nei log
            logger.error("Avvisi non controllati (%s).", type(error).__name__)


def schedule_price_alerts(application: Application) -> None:
    """
    Pianifica il controllo periodico degli avvisi.

    Serve solo al bot sempre acceso: --ascolta li controlla a ogni giro.
    """

    if not application.bot_data["settings"].chat_ids:
        return

    if application.job_queue is None:
        logger.warning(
            "Avvisi di prezzo non controllati: installa "
            'python-telegram-bot con l\'extra "job-queue".'
        )
        return

    application.job_queue.run_repeating(
        price_alerts_job,
        interval=ALERTS_INTERVAL,
        first=timedelta(seconds=10),
        name="avvisi-di-prezzo",
    )


async def listen_once(settings: BotSettings) -> int:
    """
    Risponde ai messaggi in attesa, controlla i prezzi e termina.

    Telegram conserva i messaggi non letti per 24 ore: basta passare più
    spesso di così. Ogni messaggio viene confermato dopo la risposta.
    """

    if not settings.chat_ids:
        raise ValueError("Imposta TELEGRAM_CHAT_ID per ascoltare i messaggi.")

    application = build_application(replace(settings, report_time=None))

    async with application:
        bot = application.bot
        updates = await bot.get_updates(timeout=0, allowed_updates=["message"])

        if updates:
            await _post_init(application)

        for update in updates:
            await application.process_update(update)
            await bot.get_updates(offset=update.update_id + 1, limit=1, timeout=0)

        for chat_id in settings.chat_ids:
            try:
                await check_price_alerts(bot, chat_id)
            except Exception as error:  # noqa: BLE001 - come sopra
                logger.error("Avvisi non controllati (%s).", type(error).__name__)

    logger.info("Messaggi elaborati: %d.", len(updates))

    return len(updates)


async def send_signals_once(settings: BotSettings, force: bool = False) -> bool:
    """
    Aggiorna il portafoglio simulato e invia report e segnali.

    Se tutte le sedute sono già state elaborate non invia nulla, quindi si
    può pianificare più volte al giorno come rete di sicurezza. Lo stato
    viene salvato solo dopo l'invio: un errore di Telegram non fa perdere
    il messaggio, che riparte al giro successivo.
    """

    if not settings.chat_ids:
        raise ValueError("Imposta TELEGRAM_CHAT_ID per inviare i segnali.")

    strategy = load_strategy()
    state = load_state()
    result = await asyncio.to_thread(
        run_daily, state, strategy, datetime.now(timezone.utc)
    )

    if not result.sedute:
        raise RuntimeError("Prezzi non disponibili: " + "; ".join(result.errori))

    if not result.nuove and not force:
        logger.info("Nessuna seduta nuova: messaggio non inviato.")
        return False

    report = await asyncio.to_thread(run_watchlist)
    messages = [
        format_report(report, title="La tua lista"),
        format_daily(result, state, strategy),
        format_ratings(result),
    ]

    now = datetime.now(settings.timezone)
    silent = is_quiet_hour(now)

    async with Bot(settings.token) as bot:
        for chat_id in settings.chat_ids:
            brief = await build_brief(bot, chat_id, now.date())
            await _send_to_chats(bot, [chat_id], brief, silent=silent)

        for message in messages:
            await _send_to_chats(bot, settings.chat_ids, message, silent=silent)

    save_state(state)

    return True


# ---------------------------------------------------------------------------
# Avvio
# ---------------------------------------------------------------------------


async def _post_init(application: Application) -> None:
    # Menu dei comandi visibile nell'app Telegram.
    await application.bot.set_my_commands(
        [BotCommand(command, description) for command, description in BOT_COMMANDS]
    )


def build_application(settings: BotSettings) -> Application:
    """Crea l'applicazione Telegram con comandi e riepilogo automatico."""

    application = (
        Application.builder()
        .token(settings.token)
        .post_init(_post_init)
        .build()
    )

    application.bot_data["settings"] = settings
    application.bot_data["lock"] = asyncio.Lock()
    # Comandi e controllo periodico riscrivono lo stesso messaggio fissato:
    # uno alla volta. Va preso sempre prima di "lock".
    application.bot_data["personal_lock"] = asyncio.Lock()

    application.add_handler(CommandHandler(["start", "aiuto", "help"], help_command))
    application.add_handler(CommandHandler("report", report_command))
    application.add_handler(CommandHandler("analizza", analyze_command))
    application.add_handler(CommandHandler("lista", list_command))
    application.add_handler(CommandHandler("aggiungi", add_command))
    application.add_handler(CommandHandler("rimuovi", remove_command))
    application.add_handler(CommandHandler("segnali", signals_command))
    application.add_handler(CommandHandler("portafoglio", portfolio_command))
    application.add_handler(CommandHandler("regole", rules_command))
    application.add_handler(CommandHandler("posizioni", holdings_command))
    application.add_handler(CommandHandler("posizione", holding_command))
    application.add_handler(CommandHandler("uscita", stop_command))
    application.add_handler(CommandHandler("chiudi", close_command))
    application.add_handler(CommandHandler("avvisa", alert_command))
    application.add_handler(CommandHandler("togli", unalert_command))
    application.add_handler(CommandHandler("agenda", agenda_command))
    application.add_handler(MessageHandler(filters.Document.ALL, document_message))
    application.add_handler(
        MessageHandler(filters.StatusUpdate.PINNED_MESSAGE, pinned_notice)
    )
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, text_message)
    )
    application.add_error_handler(_on_error)

    if settings.report_time and application.job_queue is None:
        logger.warning(
            "Riepilogo automatico non disponibile: installa "
            'python-telegram-bot con l\'extra "job-queue".'
        )
    elif settings.report_time and settings.chat_ids:
        application.job_queue.run_daily(
            daily_report_job,
            time=settings.report_time,
            days=WEEKDAYS,
            name="riepilogo-giornaliero",
        )
        logger.info(
            "Riepilogo automatico alle %s, dal lunedì al venerdì.",
            settings.report_time.strftime("%H:%M"),
        )
    elif settings.report_time:
        logger.warning(
            "Riepilogo automatico disattivato: TELEGRAM_CHAT_ID non impostato."
        )

    return application


def _load_env_file() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return

    load_dotenv(PROJECT_ROOT / ".env")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Bot Telegram della Financial Watchlist."
    )
    parser.add_argument(
        "--invia-report",
        action="store_true",
        help="Invia un solo report alle chat configurate e termina.",
    )
    parser.add_argument(
        "--invia-segnali",
        action="store_true",
        help="Invia report e segnali long e short, aggiorna il portafoglio "
        "simulato e termina.",
    )
    parser.add_argument(
        "--ascolta",
        action="store_true",
        help="Risponde ai messaggi in attesa, controlla gli avvisi e termina.",
    )
    parser.add_argument(
        "--forza",
        action="store_true",
        help="Invia anche se non ci sono sedute nuove.",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # httpx registra gli URL delle richieste, che contengono il token.
    logging.getLogger("httpx").setLevel(logging.WARNING)

    _load_env_file()

    try:
        settings = load_settings()
    except ValueError as error:
        raise SystemExit(f"Configurazione non valida: {error}") from None

    if args.ascolta:
        # Su GitHub i log sono pubblici: niente titoli cercati in chat.
        for name in ("yfinance", "financial_watchlist.data_provider"):
            logging.getLogger(name).setLevel(logging.CRITICAL)
        logging.getLogger("financial_watchlist.analyzer").setLevel(logging.WARNING)

        asyncio.run(listen_once(settings))
        return

    if args.invia_report or args.invia_segnali:
        send = send_signals_once if args.invia_segnali else send_report_once

        try:
            asyncio.run(send(settings, force=args.forza))
        except ValueError as error:
            raise SystemExit(f"Configurazione non valida: {error}") from None
        return

    if not settings.chat_ids:
        logger.warning(
            "TELEGRAM_CHAT_ID non impostato: scrivi /start al bot "
            "per conoscere il tuo chat id."
        )

    logger.info("Bot avviato. Premi Ctrl+C per fermarlo.")

    application = build_application(settings)
    schedule_price_alerts(application)
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
