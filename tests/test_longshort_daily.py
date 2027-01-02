import asyncio
import copy
import functools
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from financial_watchlist.longshort import daily
from financial_watchlist.longshort.daily import DailyResult, process
from financial_watchlist.longshort.events import load_events, planned_event
from financial_watchlist.longshort.messages import (
    format_daily,
    format_ratings,
    format_rules,
)
from financial_watchlist.longshort.params import LONG, SHORT, SideParams, Strategy
from financial_watchlist.longshort.portfolio import (
    Position,
    State,
    load_state,
    save_state,
    update_portfolio,
)
from longshort_data import make_prices, trend

NO_EVENTS = pd.DataFrame(columns=["Ticker", "Gruppo", "Inizio", "Fine", "Descrizione"])


def universe(*tickers, group=""):
    return pd.DataFrame(
        {"Ticker": tickers, "Nome": tickers, "Mercato": "US", "Gruppo": group}
    )


def strategy(**kw):
    # Il limite di estensione è largo perché i trend sintetici sono lisci.
    return Strategy(
        long=SideParams(attivo=True), short=SideParams(attivo=False),
        estensione_max_atr=10, **kw,
    )


def uptrend(days=400, **stocks):
    names = stocks or {"A": 0.002, "B": 0.0015, "C": 0.001}
    return make_prices(
        {k: trend(days, v) for k, v in names.items()}, trend(days, 0.0005)
    )


def run(state, prices, strat=None, earnings=lambda t, d: None, events=NO_EVENTS):
    names = list(prices.close.columns)
    return process(
        state, {"US": prices}, universe(*names), strat or strategy(),
        events=events, earnings=earnings,
    )


def test_segnale_apre_posizione_e_la_stessa_seduta_non_si_ripete():
    state, prices = State(), uptrend()
    first = run(state, prices)

    assert [s.ticker for s in first.segnali] == ["A", "B", "C"]
    assert all(s.stop < s.prezzo and s.verificato for s in first.segnali)
    assert len(state.aperte) == 3

    again = run(state, prices)

    assert again.nuove == [] and again.segnali == []
    assert len(state.aperte) == 3


def test_segnali_registrati_valgono_solo_per_l_ultima_seduta():
    def again(state, days):
        prices = uptrend(days)
        return process(
            state, {"US": prices}, universe("A", "B", "C"), strategy(),
            events=NO_EVENTS, earnings=lambda t, d: None, ripeti=True,
        )

    state = State()
    first = run(state, uptrend(399))

    assert [s.ticker for s in again(state, 399).segnali] == ["A", "B", "C"]
    assert len(first.segnali) == len(state.aperte) == 3

    # Seduta nuova: le posizioni di ieri sono entrate, non sono più segnali.
    later = again(state, 400)
    assert later.nuove == ["US"] and later.segnali == []
    assert len(state.aperte) == 3 and not any(v.in_attesa for v in later.aperte)


def test_limiti_per_lato_e_posizioni_massime():
    state = State()
    result = run(state, uptrend(), strategy(segnali_max_per_lato=2))
    assert len(result.segnali) == 2

    result = run(State(), uptrend(), strategy(posizioni_max=1))
    assert len(result.segnali) == 1


def test_lato_non_superato_solo_simulazione_e_spento():
    down = make_prices({"G": trend(400, -0.002)}, trend(400, -0.0005))
    trial = run(State(), down)

    assert [(s.lato, s.verificato) for s in trial.segnali] == [(SHORT, False)]
    assert trial.segnali[0].stop > trial.segnali[0].prezzo

    off = Strategy(short=SideParams(simulato=False), estensione_max_atr=10)
    assert run(State(), down, off).segnali == []


def test_conti_vicini_bloccano_il_segnale():
    def earnings(ticker, today):
        return today + timedelta(days=5 if ticker == "A" else 60)

    result = run(State(), uptrend(), earnings=earnings)

    assert [s.ticker for s in result.segnali] == ["B", "C"]
    assert "A: conti il" in result.scartati[0]


def test_finestra_vendite_natalizie_a_cavallo_dell_anno():
    events = load_events()

    assert planned_event(events, "WMT", "retail", date(2026, 12, 29), 10)
    assert planned_event(events, "WMT", "retail", date(2027, 1, 12), 10)
    assert planned_event(events, "WMT", "retail", date(2027, 1, 21), 10) is None
    assert planned_event(events, "WMT", "retail", date(2026, 11, 1), 10) is None
    assert planned_event(events, "AAPL", "", date(2027, 1, 12), 10) is None


def test_posizione_segue_i_prezzi_e_si_chiude():
    days = 300
    prices = make_prices({"A": trend(days, 0.001)}, trend(days, 0.001))
    signal_day = prices.close.index[250]
    position = Position(
        "A", "Alfa", "US", LONG, signal_day.date().isoformat(), 0.1, 20, 500
    )
    costs = strategy().costi

    waiting = State(aperte=[position])
    early = make_prices({"A": trend(days, 0.001)[:251]}, trend(days, 0.001)[:251])
    _, views = update_portfolio(waiting, {"US": early}, costs)
    assert views[0].in_attesa

    _, views = update_portfolio(
        waiting,
        {"US": make_prices({"A": trend(days, 0.001)[:256]}, trend(days, 0.001)[:256])},
        costs,
    )
    assert views[0].sedute == 5 and not views[0].in_attesa

    closed, views = update_portfolio(waiting, {"US": prices}, costs)
    assert not views and not waiting.aperte
    assert closed[0].motivo == "durata massima"
    assert closed[0].netto_eur == pytest.approx(closed[0].netto_pct * 500, abs=0.01)
    assert waiting.totale_eur == closed[0].netto_eur


def test_confronto_con_l_indice_negli_stessi_giorni():
    from financial_watchlist.longshort.messages import format_portfolio

    index = 7000 * np.exp(np.cumsum(np.full(300, 0.001)))
    prices = make_prices({"A": trend(300, 0.0)}, index)
    day = prices.close.index[270].date().isoformat()
    state = State(
        inizio=day, aperte=[Position("A", "Alfa", "US", LONG, day, 0.1, 60, 500)]
    )
    _, views = update_portfolio(state, {"US": prices}, strategy().costi)

    # Dalla chiusura del segnale all'ultima: 29 sedute.
    assert views[0].indice_eur == pytest.approx(500 * (np.exp(0.029) - 1))
    text = format_portfolio(state, views)
    assert "indietro di" in text and "S&P 500" in text.replace("&amp;", "&")


def test_mercato_non_disponibile_non_perde_le_posizioni():
    position = Position("A", "Alfa", "IT", LONG, "2026-01-05", 0.1, 20, 500)
    state = State(aperte=[position])
    closed, views = update_portfolio(state, {}, strategy().costi)

    assert not closed and state.aperte == [position]


def test_stato_salvato_e_riletto(tmp_path):
    state = State()
    run(state, uptrend())
    save_state(state, tmp_path / "p.json")

    assert load_state(tmp_path / "p.json") == state
    assert load_state(tmp_path / "manca.json") == State()


def test_messaggi():
    state = State()
    strat = strategy()
    text = format_daily(run(state, uptrend()), state, strat)

    assert "LONG · A" in text and "mercato VERDE" in text
    assert "entra alla prossima apertura" in text
    assert "da non seguire" not in text

    down = make_prices({"G&G": trend(400, -0.002)}, trend(400, -0.0005))
    state = State()
    text = format_daily(run(state, down), state, strat)

    assert "da non seguire" in text and "G&amp;G" in text
    assert "salto di prezzo contrario del 15%" in text

    empty = format_daily(DailyResult(errori=["Italia: <x>"]), State(), strat)
    assert "Nessun titolo nuovo" in empty and "&lt;x&gt;" in empty
    assert "solo simulazione" in format_rules(strat)

    flat = make_prices({"A": trend(400, 0.001)}, np.full(400, 7400.0))
    state = State()
    yellow = format_daily(run(state, flat), state, strat)
    assert "mercato GIALLO" in yellow and "non cerca segnali nuovi" in yellow


def test_tutti_i_titoli_con_un_voto_compaiono_nel_messaggio():
    from financial_watchlist.telegram_bot import split_message

    names = {f"Società & Figli {i}": 0.0002 * (i % 9 - 3) for i in range(300)}
    result = run(State(), uptrend(**names))
    text = format_ratings(result)

    assert result.controllati == 300 and not result.senza_prezzo
    assert text.count("Società &amp; Figli") == 300

    for chunk in split_message(text):
        assert chunk.count("<blockquote expandable>") == chunk.count("</blockquote>")
        assert chunk.count("<i>") == chunk.count("</i>")


def test_titoli_senza_storia_sufficiente_sono_segnalati():
    short = trend(400, 0.001)
    short[:300] = np.nan
    prices = make_prices({"A": trend(400, 0.001), "NUOVO": short}, trend(400, 0.0005))
    result = run(State(), prices)

    assert result.senza_prezzo == ["NUOVO"] and result.controllati == 1
    assert "Senza dati sufficienti: NUOVO" in format_daily(result, State(), strategy())


# --- invio da GitHub Actions -----------------------------------------------


@pytest.fixture
def bot(monkeypatch):
    pytest.importorskip("telegram")
    from financial_watchlist import telegram_bot as tb

    sent, saved = [], []

    class FakeBot:
        def __init__(self, token):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def send_message(self, chat_id, text, **kwargs):
            sent.append((chat_id, text, kwargs))

    monkeypatch.setattr(tb, "Bot", FakeBot)
    monkeypatch.setattr(tb, "save_state", saved.append)
    monkeypatch.setattr(tb, "load_state", State)
    monkeypatch.setattr(tb, "run_watchlist", lambda: pd.DataFrame())

    async def brief(*args):
        return "resoconto"

    monkeypatch.setattr(tb, "build_brief", brief)
    tb.sent, tb.saved = sent, saved

    return tb


def settings(tb):
    return tb.load_settings({"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "7"})


def test_invio_salva_lo_stato_solo_se_ci_sono_sedute_nuove(bot, monkeypatch):
    new = DailyResult(
        sedute={"IT": date(2026, 12, 29)}, nuove=["IT"], termometro={"IT": "VERDE"}
    )
    monkeypatch.setattr(bot, "run_daily", lambda *a: new)

    assert asyncio.run(bot.send_signals_once(settings(bot))) is True
    assert len(bot.sent) == 4 and len(bot.saved) == 1
    assert bot.sent[0][1] == "resoconto"

    bot.sent.clear()
    new.nuove = []
    assert asyncio.run(bot.send_signals_once(settings(bot))) is False
    assert not bot.sent and len(bot.saved) == 1


def test_comando_segnali_dopo_il_giro_serale(bot, monkeypatch):
    prices, strat = uptrend(), strategy()
    state = State()
    evening = run(state, prices, strat)
    saved = copy.deepcopy(state)

    monkeypatch.setattr(daily, "load_universe", lambda: universe("A", "B", "C"))
    monkeypatch.setattr(daily, "load_prices", lambda *a: ({"US": prices}, []))
    monkeypatch.setattr(
        daily, "process",
        functools.partial(process, events=NO_EVENTS, earnings=lambda t, d: None),
    )
    monkeypatch.setattr(bot, "load_state", lambda: state)
    monkeypatch.setattr(bot, "load_strategy", lambda: strat)
    texts = []

    async def write(text, **kwargs):
        texts.append(text)
        return SimpleNamespace(edit_text=write)

    async def ask():
        context = SimpleNamespace(
            bot_data={"settings": settings(bot), "lock": asyncio.Lock()}
        )
        update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=7),
            effective_message=SimpleNamespace(reply_text=write),
        )
        await bot.signals_command(update, context)

    asyncio.run(ask())

    # Stesso messaggio della sera, e il portafoglio resta com'era.
    assert texts[1] == format_daily(evening, saved, strat)
    assert "LONG · A" in texts[1] and "Nessun titolo nuovo" not in texts[1]
    assert state == saved and not bot.saved


def test_errore_di_telegram_non_salva_lo_stato(bot, monkeypatch):
    new = DailyResult(
        sedute={"US": date(2026, 12, 29)}, nuove=["US"], termometro={"US": "ROSSO"}
    )
    monkeypatch.setattr(bot, "run_daily", lambda *a: new)

    async def broken(*args, **kwargs):
        raise ConnectionError("rete")

    monkeypatch.setattr(bot, "_send_to_chats", broken)

    with pytest.raises(ConnectionError):
        asyncio.run(bot.send_signals_once(settings(bot)))

    assert not bot.saved


def test_nessun_prezzo_fa_fallire_il_giro(bot, monkeypatch):
    monkeypatch.setattr(bot, "run_daily", lambda *a: DailyResult(errori=["giù"]))

    with pytest.raises(RuntimeError, match="giù"):
        asyncio.run(bot.send_signals_once(settings(bot)))


def test_report_avviato_dopo_mezzanotte_vale_per_il_giorno_prima(bot):
    late = datetime(2026, 12, 29, 2, 3)

    assert bot.reference_day(late) == date(2026, 12, 28)
    assert bot.reference_day(late.replace(hour=18)) == date(2026, 12, 29)
    assert bot.is_quiet_hour(late) and not bot.is_quiet_hour(late.replace(hour=18))
