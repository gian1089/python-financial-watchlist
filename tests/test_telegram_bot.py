
import asyncio
from datetime import date, time, timedelta

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("telegram")

from financial_watchlist import telegram_bot as tb
from financial_watchlist.data_provider import MarketDataError
from financial_watchlist.indicators import calculate_indicators
from financial_watchlist.signals import evaluate_buy_signal


# ---------------------------------------------------------------------------
# Oggetti di supporto
# ---------------------------------------------------------------------------


class FakeMessage:
    """Sostituisce un messaggio Telegram registrando le risposte."""

    def __init__(self, text=""):
        self.text = text
        self.replies = []
        self.edits = []

    async def reply_text(self, text, **kwargs):
        self.replies.append(text)
        sent = FakeMessage(text)
        self.last_sent = sent
        return sent

    async def edit_text(self, text, **kwargs):
        self.edits.append(text)


class FakeChat:
    def __init__(self, chat_id):
        self.id = chat_id
        self.actions = []

    async def send_action(self, action, **kwargs):
        self.actions.append(action)


class FakeUpdate:
    def __init__(self, chat_id=1, text=""):
        self.effective_chat = FakeChat(chat_id)
        self.effective_message = FakeMessage(text)


class FakeContext:
    def __init__(self, settings, args=None):
        self.args = args or []
        self.bot_data = {"settings": settings, "lock": asyncio.Lock()}


def make_settings(chat_ids=(1,), report_time=None):
    return tb.BotSettings(
        token="123456:TEST-TOKEN",
        chat_ids=tuple(chat_ids),
        report_time=report_time,
        timezone=tb.ZoneInfo("Europe/Rome"),
    )


def run(handler, update, context):
    asyncio.run(handler(update, context))


def make_market_data(rows=260, trend=0.2):
    """Serie storica sintetica con trend e piccole oscillazioni."""

    index = pd.date_range(
        end="2026-12-18", periods=rows, freq="B", tz="Europe/Rome"
    )

    steps = np.arange(rows)
    close = 100 + steps * trend + np.sin(steps / 3) * 2

    return pd.DataFrame(
        {
            "Open": close,
            "High": close + 1,
            "Low": close - 1,
            "Close": close,
        },
        index=index,
    )


def make_result(ticker="ENI.MI", rows=260, info=None):
    analysis = calculate_indicators(make_market_data(rows))
    judgment, message, score = evaluate_buy_signal(analysis)

    return {
        "ticker": ticker,
        "info": info if info is not None else {"longName": "Eni S.p.A.", "currency": "EUR"},
        "analysis": analysis,
        "judgment": judgment,
        "message": message,
        "score": int(score),
    }


def make_report(day="2026-12-18 00:00:00+01:00"):
    rows = [
        ("ISP.MI", "Intesa Sanpaolo", 3, "NESSUN INGRESSO - MONITORARE"),
        ("ENI.MI", "Eni", 6, "POSSIBILE ACQUISTO - CONFERMARE"),
        ("ENEL.MI", "A&B <Energia>", 4, "ATTENDERE CONFERMA"),
    ]

    data = [
        {
            "Ticker": ticker,
            "Nome": name,
            "Data": day,
            "Prezzo": 1234.5,
            "Score": score,
            "Giudizio": judgment,
            "Motivazione": "",
            "Stato": "OK",
        }
        for ticker, name, score, judgment in rows
    ]

    data.append({
        "Ticker": "XYZ.MI",
        "Nome": "",
        "Data": "",
        "Prezzo": None,
        "Score": None,
        "Giudizio": "NON DISPONIBILE",
        "Motivazione": "Nessun dato storico disponibile per XYZ.MI",
        "Stato": "ERRORE",
    })

    return pd.DataFrame(data)


# ---------------------------------------------------------------------------
# Configurazione
# ---------------------------------------------------------------------------


def test_load_settings_reads_environment():
    settings = tb.load_settings({
        "TELEGRAM_BOT_TOKEN": " 123:ABC ",
        "TELEGRAM_CHAT_ID": "111, -100222, 111",
        "TELEGRAM_REPORT_TIME": "18.30",
    })

    assert settings.token == "123:ABC"
    assert settings.chat_ids == (111, -100222)
    assert settings.report_time.hour == 18
    assert settings.report_time.minute == 30
    assert str(settings.report_time.tzinfo) == "Europe/Rome"


def test_load_settings_defaults():
    settings = tb.load_settings({"TELEGRAM_BOT_TOKEN": "123:ABC"})

    assert settings.chat_ids == ()
    assert settings.report_time.replace(tzinfo=None) == time(18, 0)


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"TELEGRAM_BOT_TOKEN": "123:ABC", "TELEGRAM_CHAT_ID": "abc"},
        {"TELEGRAM_BOT_TOKEN": "123:ABC", "TELEGRAM_REPORT_TIME": "25:00"},
        {"TELEGRAM_BOT_TOKEN": "123:ABC", "TELEGRAM_REPORT_TIME": "sera"},
        {"TELEGRAM_BOT_TOKEN": "123:ABC", "TELEGRAM_TIMEZONE": "Marte/Base"},
    ],
)
def test_load_settings_rejects_invalid_values(env):
    with pytest.raises(ValueError):
        tb.load_settings(env)


def test_report_time_can_be_disabled():
    settings = tb.load_settings({
        "TELEGRAM_BOT_TOKEN": "123:ABC",
        "TELEGRAM_REPORT_TIME": "off",
    })

    assert settings.report_time is None


# ---------------------------------------------------------------------------
# Formattazione
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected",
    [("eni.mi", "ENI.MI"), (" AAPL ", "AAPL"), ("eurusd=x", "EURUSD=X"), ("^ftse", "^FTSE")],
)
def test_normalize_ticker_accepts_valid_tickers(raw, expected):
    assert tb.normalize_ticker(raw) == expected


@pytest.mark.parametrize("raw", ["", "ENI MI", "<b>", "A" * 25])
def test_normalize_ticker_rejects_invalid_tickers(raw):
    with pytest.raises(ValueError):
        tb.normalize_ticker(raw)


def test_format_number_uses_italian_separators():
    assert tb.format_number(1234.5) == "1.234,50"
    assert tb.format_number(0.12345, 3) == "0,123"
    assert tb.format_number(None) == "n.d."
    assert tb.format_number(float("nan")) == "n.d."


def test_format_report_sorts_by_score_and_lists_errors_last():
    text = tb.format_report(make_report())

    positions = [text.index(ticker) for ticker in ("ENI.MI", "ENEL.MI", "ISP.MI", "XYZ.MI")]

    assert positions == sorted(positions)
    assert "dati al 18/12/2026" in text
    assert "🟢 <b>ENI.MI</b> Eni — <b>6/7</b>" in text
    assert "1.234,50" in text
    assert "Nessun dato storico" in text


def test_format_report_escapes_html():
    text = tb.format_report(make_report())

    assert "A&amp;B &lt;Energia&gt;" in text
    assert "<Energia>" not in text


def test_format_report_empty_watchlist():
    empty = pd.DataFrame(columns=["Ticker", "Nome", "Stato"])

    assert "vuota" in tb.format_report(empty)


def test_format_analysis_lists_the_seven_conditions():
    text = tb.format_analysis(make_result())

    assert "<b>ENI.MI</b> · Eni S.p.A." in text
    assert "Dati al 18/12/2026" in text
    assert "EUR" in text
    assert "/7</b>" in text
    assert text.count("✅") + text.count("❌") == 7


def test_format_analysis_with_insufficient_data():
    result = make_result(rows=60)

    assert result["judgment"] == "DATI INSUFFICIENTI"

    text = tb.format_analysis(result, name="Eni")

    assert "200 sedute" in text
    assert "✅" not in text and "❌" not in text


def test_split_message_keeps_every_line():
    text = "\n".join(f"riga {number:03d} " + "x" * 20 for number in range(300))

    chunks = tb.split_message(text, limit=1000)

    assert len(chunks) > 1
    assert all(len(chunk) <= 1000 for chunk in chunks)
    assert "\n".join(chunks) == text


def test_should_send_report_skips_days_without_new_data():
    report = make_report(day="2026-12-18 00:00:00+01:00")

    assert tb.should_send_report(report, date(2026, 12, 18))
    assert not tb.should_send_report(report, date(2026, 12, 19))

    errors_only = report[report["Stato"] != "OK"]

    assert tb.should_send_report(errors_only, date(2026, 12, 19))


# ---------------------------------------------------------------------------
# Autorizzazione e comandi
# ---------------------------------------------------------------------------


def test_unconfigured_bot_tells_the_chat_id():
    update = FakeUpdate(chat_id=987654)

    run(tb.help_command, update, FakeContext(make_settings(chat_ids=())))

    assert "987654" in update.effective_message.replies[0]


def test_unauthorized_chat_is_ignored():
    update = FakeUpdate(chat_id=2)

    run(tb.help_command, update, FakeContext(make_settings(chat_ids=(1,))))

    assert update.effective_message.replies == []


def test_help_lists_commands():
    update = FakeUpdate()

    run(tb.help_command, update, FakeContext(make_settings()))

    assert "/report" in update.effective_message.replies[0]
    assert "/aggiungi" in update.effective_message.replies[0]


def test_report_command_edits_status_message(monkeypatch):
    monkeypatch.setattr(tb, "run_watchlist", lambda: make_report())

    update = FakeUpdate()

    run(tb.report_command, update, FakeContext(make_settings()))

    status = update.effective_message.last_sent

    assert "Analizzo" in update.effective_message.replies[0]
    assert "ENI.MI" in status.edits[0]


def test_analyze_command_requires_ticker():
    update = FakeUpdate()

    run(tb.analyze_command, update, FakeContext(make_settings()))

    assert "/analizza ENI.MI" in update.effective_message.replies[0]


def test_text_message_with_ticker_runs_analysis(monkeypatch):
    calls = []

    def fake_analyze(ticker):
        calls.append(ticker)
        return make_result(ticker)

    monkeypatch.setattr(tb, "analyze_ticker", fake_analyze)
    monkeypatch.setattr(
        tb,
        "load_watchlist",
        lambda: pd.DataFrame({"Ticker": ["ENI.MI"], "Nome": ["Eni"]}),
    )

    update = FakeUpdate(text="eni.mi")

    run(tb.text_message, update, FakeContext(make_settings()))

    assert calls == ["ENI.MI"]
    assert "<b>ENI.MI</b> · Eni\n" in update.effective_message.replies[0]


def test_analyze_command_handles_unknown_ticker(monkeypatch):
    def fake_analyze(ticker):
        raise ValueError(f"Nessun dato storico disponibile per {ticker}")

    monkeypatch.setattr(tb, "analyze_ticker", fake_analyze)

    update = FakeUpdate()

    run(tb.analyze_command, update, FakeContext(make_settings(), args=["xyz.mi"]))

    assert "Nessun dato per <b>XYZ.MI</b>" in update.effective_message.replies[0]


def test_analyze_command_handles_provider_errors(monkeypatch):
    def fake_analyze(ticker):
        raise MarketDataError("timeout")

    monkeypatch.setattr(tb, "analyze_ticker", fake_analyze)

    update = FakeUpdate()

    run(tb.analyze_command, update, FakeContext(make_settings(), args=["ENI.MI"]))

    assert "non risponde" in update.effective_message.replies[0]


def test_add_command_verifies_ticker_and_uses_yahoo_name(monkeypatch):
    added = []

    def fake_add(ticker, name):
        added.append((ticker, name))
        return pd.DataFrame({"Ticker": [ticker], "Nome": [name]})

    monkeypatch.setattr(tb, "load_watchlist", lambda: pd.DataFrame(columns=["Ticker", "Nome"]))
    monkeypatch.setattr(tb, "analyze_ticker", lambda ticker: make_result(ticker))
    monkeypatch.setattr(tb, "add_ticker", fake_add)

    update = FakeUpdate()

    run(tb.add_command, update, FakeContext(make_settings(), args=["eni.mi"]))

    assert added == [("ENI.MI", "Eni S.p.A.")]
    assert "aggiunto" in update.effective_message.replies[0]


def test_add_command_keeps_name_given_by_user(monkeypatch):
    added = []

    def fake_add(ticker, name):
        added.append((ticker, name))
        return pd.DataFrame({"Ticker": [ticker], "Nome": [name]})

    monkeypatch.setattr(tb, "load_watchlist", lambda: pd.DataFrame(columns=["Ticker", "Nome"]))
    monkeypatch.setattr(tb, "analyze_ticker", lambda ticker: make_result(ticker))
    monkeypatch.setattr(tb, "add_ticker", fake_add)

    update = FakeUpdate()

    run(tb.add_command, update, FakeContext(make_settings(), args=["ENI.MI", "Eni", "SpA"]))

    assert added == [("ENI.MI", "Eni SpA")]


def test_add_command_rejects_unknown_ticker(monkeypatch):
    def fake_analyze(ticker):
        raise ValueError("Nessun dato storico")

    def fake_add(ticker, name):
        raise AssertionError("Il ticker non doveva essere aggiunto")

    monkeypatch.setattr(tb, "load_watchlist", lambda: pd.DataFrame(columns=["Ticker", "Nome"]))
    monkeypatch.setattr(tb, "analyze_ticker", fake_analyze)
    monkeypatch.setattr(tb, "add_ticker", fake_add)

    update = FakeUpdate()

    run(tb.add_command, update, FakeContext(make_settings(), args=["XYZ.MI"]))

    assert "non trova" in update.effective_message.replies[0]


def test_add_command_detects_duplicates(monkeypatch):
    monkeypatch.setattr(
        tb,
        "load_watchlist",
        lambda: pd.DataFrame({"Ticker": ["ENI.MI"], "Nome": ["Eni"]}),
    )

    update = FakeUpdate()

    run(tb.add_command, update, FakeContext(make_settings(), args=["eni.mi"]))

    assert "già nella Watchlist" in update.effective_message.replies[0]


def test_remove_command_reports_missing_ticker(monkeypatch):
    def fake_remove(ticker):
        raise ValueError(f"{ticker} non è presente nella Watchlist.")

    monkeypatch.setattr(tb, "remove_ticker", fake_remove)

    update = FakeUpdate()

    run(tb.remove_command, update, FakeContext(make_settings(), args=["abc.mi"]))

    assert "ABC.MI non è presente" in update.effective_message.replies[0]


def test_list_command_shows_watchlist(monkeypatch):
    monkeypatch.setattr(
        tb,
        "load_watchlist",
        lambda: pd.DataFrame({"Ticker": ["ENI.MI", "ISP.MI"], "Nome": ["Eni", ""]}),
    )

    update = FakeUpdate()

    run(tb.list_command, update, FakeContext(make_settings()))

    reply = update.effective_message.replies[0]

    assert "(2 titoli)" in reply
    assert "<b>ENI.MI</b> Eni" in reply


# ---------------------------------------------------------------------------
# Avvio e riepilogo
# ---------------------------------------------------------------------------


def test_build_application_schedules_daily_report():
    settings = make_settings(report_time=time(18, 0, tzinfo=tb.ZoneInfo("Europe/Rome")))

    application = tb.build_application(settings)

    jobs = application.job_queue.get_jobs_by_name("riepilogo-giornaliero")

    assert len(jobs) == 1
    assert application.bot_data["settings"] is settings


def test_build_application_without_report_time_has_no_job():
    application = tb.build_application(make_settings(report_time=None))

    assert application.job_queue.get_jobs_by_name("riepilogo-giornaliero") == ()


def test_send_report_once_requires_chat_id():
    with pytest.raises(ValueError):
        asyncio.run(tb.send_report_once(make_settings(chat_ids=())))


def test_send_report_once_skips_when_market_closed(monkeypatch):
    # Tre giorni fa: vecchio a qualunque ora giri il test, anche di mattina.
    old = pd.Timestamp.now(tz="Europe/Rome").normalize() - timedelta(days=3)

    monkeypatch.setattr(tb, "run_watchlist", lambda: make_report(day=str(old)))

    def fail_bot(*args, **kwargs):
        raise AssertionError("Non doveva contattare Telegram")

    monkeypatch.setattr(tb, "Bot", fail_bot)

    assert asyncio.run(tb.send_report_once(make_settings())) is False
