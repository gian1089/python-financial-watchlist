import asyncio
import json
from datetime import date, time
from types import SimpleNamespace

import pandas as pd
import pytest

from financial_watchlist import personal as ps
from financial_watchlist.agenda import load_agenda, needs_update, upcoming
from financial_watchlist.personal_messages import (
    format_agenda,
    format_personal,
    format_triggered,
)

OGGI = date(2026, 12, 30)


def quote(price, change=0.01, atr=0.5):
    return ps.Quote(price, change, atr, OGGI)


# --- agenda ------------------------------------------------------------------


def test_agenda_converte_gli_orari_anche_quando_cambia_l_ora_legale():
    events = {(e.giorno, e.testo): e.ora for e in load_agenda()}

    assert events[(date(2027, 1, 13), "Inflazione USA (CPI)")] == time(14, 30)
    # Dal 14 al 28 marzo gli USA sono già in ora legale e l'Europa no.
    assert events[(date(2027, 3, 17), "Decisione sui tassi della Fed")] == time(19, 0)
    assert events[(date(2027, 6, 9), "Decisione sui tassi della Fed")] == time(20, 0)
    assert events[(date(2027, 2, 4), "Decisione sui tassi della BCE")] == time(14, 15)


def test_agenda_prossimi_giorni():
    events = load_agenda()
    text = format_agenda(upcoming(events, OGGI), OGGI)

    assert "domani: Borsa Italiana chiusa (San Silvestro)" in text
    assert "ven 01/01: Borse USA chiuse (Capodanno)" in text
    assert "Lavoro USA" not in text
    assert not needs_update(events, OGGI)
    assert needs_update(events, date(2027, 12, 20)) and needs_update([], OGGI)


# --- numeri e comandi --------------------------------------------------------


@pytest.mark.parametrize(
    "text, value",
    [("14,20", 14.2), ("14.2", 14.2), ("1.234,50", 1234.5), ("50", 50), ("0,125", 0.125)],
)
def test_numeri(text, value):
    assert ps.parse_number(text) == value


@pytest.mark.parametrize("text", ["1.234", "abc", "0", "-5", ",", "1,2,3"])
def test_numeri_non_validi(text):
    with pytest.raises(ValueError):
        ps.parse_number(text)


def test_lettura_dei_comandi():
    assert ps.parse_holding("Eni 50 14,20") == ("Eni", 50, 14.2, None)
    assert ps.parse_holding("Palo Alto Networks 2 a 470 uscita 430") == (
        "Palo Alto Networks", 2, 470, 430,
    )
    assert ps.parse_holding("3M 10 120 100") == ("3M", 10, 120, 100)
    assert ps.parse_alert("Nvidia sotto 120") == ("Nvidia", "sotto", 120)
    assert ps.parse_alert("Banca Generali SOPRA 60,5 €") == ("Banca Generali", "sopra", 60.5)

    for text in ("Eni", "Eni 50", ""):
        with pytest.raises(ValueError):
            ps.parse_holding(text)

    with pytest.raises(ValueError):
        ps.parse_alert("Nvidia 120")


def test_titolo_per_nome_o_codice():
    assert ps.resolve_ticker("eni") == ("ENI.MI", "Eni")
    assert ps.resolve_ticker("ENEL") == ("ENEL.MI", "Enel")
    assert ps.resolve_ticker("nvda")[0] == "NVDA"
    assert ps.resolve_ticker("Palo Alto")[0] == "PANW"
    assert ps.resolve_ticker("abercrombie")[0] == "ANF"
    assert ps.resolve_ticker("ADS.DE") == ("ADS.DE", "ADS.DE")

    with pytest.raises(ValueError, match="può essere"):
        ps.resolve_ticker("american")

    with pytest.raises(ValueError, match="Non trovo"):
        ps.resolve_ticker("società inventata")


def test_ogni_nome_dell_universo_si_ritrova():
    from financial_watchlist.longshort.market import load_universe

    universe = load_universe()

    for row in universe.itertuples(index=False):
        assert ps.resolve_ticker(row.Ticker, universe)[0] == row.Ticker


# --- salvataggio -------------------------------------------------------------


def sample():
    return ps.PersonalData(
        [
            ps.Holding("ENI.MI", "Eni", 50, 14.2, 13.1),
            ps.Holding("NVDA", "Nvidia", 0.3571, 131.25, 118, avvisato=True),
        ],
        [ps.PriceAlert("ANF", "Abercrombie & Fitch", "sotto", 150)],
    )


def test_i_dati_salvati_si_rileggono_identici():
    assert ps.parse(ps.dump(sample())) == sample()
    assert ps.parse(ps.dump(ps.PersonalData())) == ps.PersonalData()


# --- prezzi ------------------------------------------------------------------


def test_quotazione_in_euro():
    dates = pd.bdate_range("2026-11-02", periods=30, tz="America/New_York")
    history = pd.DataFrame(
        {"High": 111.0, "Low": 109.0, "Close": 110.0}, index=dates
    )
    history.loc[dates[-1], ["High", "Low", "Close"]] = [122.0, 120.0, 121.0]
    result = ps.build_quote(history, 1.1)

    assert result.prezzo == pytest.approx(110)
    assert result.variazione == pytest.approx(0.1)
    assert result.seduta == dates[-1].date()


def test_quotazioni_fuori_da_euro_e_usa(monkeypatch):
    yf = pytest.importorskip("yfinance")
    prices = {"VOD.L": 88.0, "NESN.SW": 94.0, "EURGBP=X": 0.88, "EURCHF=X": 0.94}
    currencies = {"VOD.L": "GBp", "NESN.SW": "CHF"}

    class FakeTicker:
        """Senza fast_info, che yfinance ha annunciato di voler togliere."""

        def __init__(self, symbol):
            self.symbol = symbol

        @property
        def info(self):
            return {"currency": currencies[self.symbol]}

        def history(self, **kwargs):
            price = prices[self.symbol]
            return pd.DataFrame(
                {"High": price, "Low": price, "Close": price},
                index=pd.bdate_range("2026-11-02", periods=30),
            )

    monkeypatch.setattr(yf, "Ticker", FakeTicker)
    quotes = ps.fetch_quotes(["VOD.L", "NESN.SW"])

    # Londra quota in pence: 88 pence sono 0,88 sterline, cioè 1 euro.
    assert quotes["VOD.L"].prezzo == pytest.approx(1)
    assert quotes["NESN.SW"].prezzo == pytest.approx(100)


def test_avvisi_e_livello_d_uscita():
    data = sample()
    quotes = {"ENI.MI": quote(13.0), "NVDA": quote(125), "ANF": quote(149.9)}
    updated, triggered = ps.check_prices(data, quotes)

    assert [t.voce.ticker for t in triggered] == ["ANF", "ENI.MI"]
    assert updated.avvisi == []
    # Eni ha appena avvisato, Nvidia è risalita e si riarma.
    assert [h.avvisato for h in updated.posizioni] == [True, False]
    assert ps.check_prices(updated, quotes)[1] == []

    texts = [format_triggered(t) for t in triggered]
    assert "Abercrombie &amp; Fitch" in texts[0] and "Ho tolto l'avviso" in texts[0]
    assert "Il bot non vende" in texts[1]


def test_senza_prezzo_non_scatta_nulla():
    assert ps.check_prices(sample(), {}) == (sample(), [])


def test_messaggio_delle_posizioni():
    quotes = {"ENI.MI": quote(15.62), "ANF": quote(180)}
    text = format_personal(sample(), quotes, {"ENI.MI": "conti il 25/02"})

    assert "+10,0% (+71 €)" in text and "conti il 25/02" in text
    assert "Prezzo non disponibile ora" in text
    assert "manca −16,7%" in text
    assert "/posizione" in format_personal(ps.PersonalData(), {})


# --- il bot vero, con un server Telegram finto --------------------------------


class FakeTelegram:
    """Quanto basta della Bot API per una conversazione in una chat privata."""

    def __init__(self, texts):
        self.updates = [
            {"update_id": 100 + i, "message": self._incoming(i, t)}
            for i, t in enumerate(texts)
        ]
        self.messages, self.pinned, self.calls = {}, None, []
        self.files, self.deleted = {}, []
        self.next_id = 500

    BOT = {"id": 9, "is_bot": True, "first_name": "Bot", "username": "prova_bot"}

    @staticmethod
    def _incoming(i, text, chat_id=1):
        message = {
            "message_id": i + 1,
            "date": 1798600000,
            "chat": {"id": chat_id, "type": "private", "first_name": "G"},
            "from": {"id": chat_id, "is_bot": False, "first_name": "G"},
            "text": text,
        }
        if text.startswith("/"):
            message["entities"] = [
                {"type": "bot_command", "offset": 0, "length": len(text.split()[0])}
            ]
        return message

    def handle(self, method, p):
        self.calls.append(method)

        if method == "getMe":
            return self.BOT
        if method == "getUpdates":
            start = int(p.get("offset", 0))
            self.updates = [u for u in self.updates if u["update_id"] >= start]
            return self.updates[: int(p.get("limit", 100))]
        if method == "getChat":
            chat = {
                "id": 1, "type": "private", "first_name": "G", "accent_color_id": 0,
                "max_reaction_count": 1,
                "accepted_gift_types": {
                    k: True for k in (
                        "unlimited_gifts", "limited_gifts", "unique_gifts",
                        "premium_subscription", "gifts_from_channels",
                    )
                },
            }
            if self.pinned:
                chat["pinned_message"] = self.messages[self.pinned]
            return chat
        if method == "sendMessage":
            assert len(p["text"]) <= 4096
            self.next_id += 1
            self.messages[self.next_id] = {
                "message_id": self.next_id, "date": 1798600000, "from": self.BOT,
                "chat": {"id": int(p["chat_id"]), "type": "private", "first_name": "G"},
                "text": p["text"],
            }
            return self.messages[self.next_id]
        if method == "getFile":
            return {
                "file_id": p["file_id"], "file_unique_id": "u",
                "file_path": f"documents/{p['file_id']}",
            }
        if method == "deleteMessage":
            self.deleted.append(int(p["message_id"]))
            return True
        if method == "pinChatMessage":
            self.pinned = int(p["message_id"])
            return True
        if method == "editMessageText":
            self.messages[int(p["message_id"])]["text"] = p["text"]
            return self.messages[int(p["message_id"])]
        if method in ("sendChatAction", "setMyCommands"):
            return True

        raise AssertionError(method)

    @property
    def texts(self):
        return [m["text"] for i, m in self.messages.items() if i != self.pinned]


@pytest.fixture
def talk(monkeypatch):
    pytest.importorskip("telegram")
    from telegram.request import HTTPXRequest

    from financial_watchlist import telegram_bot as tb

    prices = {"ENI.MI": quote(15.0, atr=0.3), "NVDA": quote(140.0, atr=4)}
    monkeypatch.setattr(
        ps, "fetch_quotes", lambda ts: {t: prices[t] for t in ts if t in prices}
    )
    monkeypatch.setattr(ps, "fetch_notes", lambda *a: {})
    server = FakeTelegram([])

    async def do_request(self, url, method, request_data=None, **kwargs):
        if "/file/" in url:
            return 200, server.files[url.rsplit("/", 1)[1]]

        params = request_data.parameters if request_data else {}
        result = server.handle(url.rsplit("/", 1)[1], params)
        return 200, json.dumps({"ok": True, "result": result}).encode()

    monkeypatch.setattr(HTTPXRequest, "do_request", do_request)
    settings = tb.load_settings({"TELEGRAM_BOT_TOKEN": "9:X", "TELEGRAM_CHAT_ID": "1"})

    def send(*texts):
        base = 100 + len(server.calls)
        server.updates = [
            {"update_id": base + i, "message": server._incoming(i, t)}
            for i, t in enumerate(texts)
        ]
        before = len(server.texts)
        asyncio.run(tb.listen_once(settings))
        assert not server.updates, "messaggi non confermati"
        return server.texts[before:]

    def send_file(content, name="Esportazione operazioni.csv"):
        server.files["f1"] = content.encode() if isinstance(content, str) else content
        message = server._incoming(0, "")
        del message["text"]
        message["message_id"] = 77
        message["document"] = {
            "file_id": "f1", "file_unique_id": "u", "file_name": name,
            "file_size": len(server.files["f1"]),
        }
        server.updates = [{"update_id": 100 + len(server.calls), "message": message}]
        before = len(server.texts)
        asyncio.run(tb.listen_once(settings))
        assert not server.updates, "messaggi non confermati"
        return server.texts[before:]

    send.file = send_file
    send.server, send.prices, send.tb, send.settings = server, prices, tb, settings

    return send


def test_conversazione_completa(talk):
    replies = talk("/posizione Eni 50 14,20", "/avvisa Nvidia sotto 120")

    assert "Posizione inserita" in replies[0] and "+5,6% (+40 €)" in replies[0]
    assert "calcolato io" in replies[0] and "14,10 €" in replies[0]
    assert "Avviso attivo" in replies[1]
    saved = ps.parse(talk.server.messages[talk.server.pinned]["text"])
    assert saved.posizioni == [ps.Holding("ENI.MI", "Eni", 50, 14.2, 14.1)]
    assert saved.avvisi == [ps.PriceAlert("NVDA", "Nvidia", "sotto", 120)]

    # Nessun messaggio e nessun prezzo raggiunto: silenzio.
    assert talk() == []

    talk.prices["NVDA"] = quote(119.0)
    talk.prices["ENI.MI"] = quote(14.0)
    fired = talk()
    assert len(fired) == 2 and "🔔" in fired[0] and "livello d'uscita" in fired[1]
    assert talk() == []

    replies = talk("/uscita Eni 13", "/posizioni", "/chiudi Eni", "/posizioni")
    assert "13,00 €" in replies[0] and "Eni" in replies[1]
    assert "tolto" in replies[2] and "Non ne hai ancora" in replies[3]
    assert talk.server.calls.count("pinChatMessage") == 1


def test_bot_sempre_acceso_controlla_gli_avvisi(talk):
    talk("/posizione Eni 50 14,20", "/avvisa Nvidia sotto 120")
    talk.prices["NVDA"] = quote(119.0)
    talk.prices["ENI.MI"] = quote(14.0)
    before = len(talk.server.texts)

    async def check_twice():
        application = talk.tb.build_application(talk.settings)
        talk.tb.schedule_price_alerts(application)
        (job,) = application.job_queue.get_jobs_by_name("avvisi-di-prezzo")

        async with application:
            context = SimpleNamespace(
                bot=application.bot, bot_data=application.bot_data
            )
            await job.callback(context)
            await job.callback(context)

    asyncio.run(check_twice())
    fired = talk.server.texts[before:]

    # Il secondo controllo non ripete gli avvisi.
    assert len(fired) == 2 and "🔔" in fired[0] and "livello d'uscita" in fired[1]


def test_comandi_e_controllo_periodico_non_si_sovrappongono(talk):
    from telegram import Update

    async def overlap():
        application = talk.tb.build_application(talk.settings)

        async with application:
            context = SimpleNamespace(
                bot=application.bot, bot_data=application.bot_data
            )
            update = Update.de_json(
                {
                    "update_id": 1,
                    "message": talk.server._incoming(0, "/avvisa Nvidia sotto 120"),
                },
                application.bot,
            )

            async with application.bot_data["personal_lock"]:
                tasks = [
                    asyncio.create_task(talk.tb.price_alerts_job(context)),
                    asyncio.create_task(application.process_update(update)),
                ]
                await asyncio.sleep(0.05)
                assert talk.server.pinned is None
                assert not any(task.done() for task in tasks)

            await asyncio.wait_for(asyncio.gather(*tasks), timeout=10)

    asyncio.run(overlap())

    assert "Avviso attivo" in talk.server.texts[-1]


def test_un_altro_messaggio_fissato_non_azzera_i_dati(talk):
    server = talk.server
    talk("/posizione Eni 50 14,20", "/avvisa Nvidia sotto 120")
    ours = server.pinned
    saved = server.messages[ours]["text"]

    # Telegram mostra al bot solo il messaggio fissato più recente.
    note = server._incoming(899, "Lista della spesa")
    server.messages[900], server.pinned = note, 900
    talk.prices["NVDA"] = quote(119.0)

    service = server._incoming(900, "")
    del service["text"]
    service["pinned_message"] = note
    server.updates = [{"update_id": 9000, "message": service}]
    before = len(server.texts)
    asyncio.run(talk.tb.listen_once(talk.settings))
    warned = server.texts[before:]
    assert len(warned) == 1 and "altro messaggio fissato" in warned[0]

    replies = talk(
        "/posizioni", "/posizione Eni 10 15", "/uscita Eni 13", "/chiudi Eni",
        "/avvisa Nvidia sotto 100", "/togli Nvidia",
    )
    assert len(replies) == 6
    assert all("altro messaggio fissato" in text for text in replies)

    brief = asyncio.run(_brief(talk))
    assert "altro messaggio fissato" in brief and "Prossimi 7 giorni" in brief

    # Nulla è stato riscritto, e tolto l'altro messaggio tutto riparte.
    assert server.messages[ours]["text"] == saved
    assert server.calls.count("pinChatMessage") == 1
    server.pinned = ours
    assert "🔔" in talk()[0]


async def _brief(talk):
    async with talk.tb.build_application(talk.settings) as application:
        return await talk.tb.build_brief(application.bot, 1, OGGI)


def test_fissare_un_messaggio_piu_vecchio_non_disturba(talk):
    talk("/posizione Eni 50 14,20")
    service = talk.server._incoming(900, "")
    del service["text"]
    service["pinned_message"] = talk.server._incoming(0, "Vecchio appunto")
    talk.server.updates = [{"update_id": 9000, "message": service}]
    before = len(talk.server.texts)
    asyncio.run(talk.tb.listen_once(talk.settings))

    assert talk.server.texts[before:] == []


@pytest.mark.parametrize("value", [0.0045, 0.000004, 0.0000003])
def test_un_prezzo_minimo_non_diventa_zero(value):
    data = ps.PersonalData(
        [ps.Holding("X.MI", "X", 1000, value, value)],
        [ps.PriceAlert("X.MI", "X", "sotto", value)],
    )

    assert ps.parse(ps.dump(data)) == data


def test_uscita_di_un_titolo_sotto_il_centesimo(talk):
    talk.prices["ENI.MI"] = quote(0.008, atr=0.002)

    # Uscita proposta dal bot: metà del prezzo, non zero.
    assert "Posizione inserita" in talk("/posizione Eni 1000 0,009")[0]
    # Uscita scelta a mano, in entrambi i comandi.
    assert "Posizione aggiornata" in talk("/posizione Eni 1000 0,009 0,003")[0]
    assert "✅" in talk("/uscita Eni 0,0035")[0]

    saved = ps.parse(talk.server.messages[talk.server.pinned]["text"])
    assert saved.posizioni == [ps.Holding("ENI.MI", "Eni", 1000, 0.009, 0.0035)]
    assert "Eni" in talk("/posizioni")[0]


def test_uscita_proposta_resta_sotto_il_prezzo():
    assert ps.proposed_stop(quote(0.008, atr=0.002)) == pytest.approx(0.004)
    assert ps.proposed_stop(quote(0.009, atr=0.001)) == pytest.approx(0.006)
    # Per i prezzi normali restano due decimali.
    assert ps.proposed_stop(quote(15.0, atr=0.3333)) == 14.0


def test_errori_spiegati_con_un_esempio(talk):
    replies = talk(
        "/posizione Eni", "/avvisa Nvidia sotto 200", "/chiudi Eni",
        "/posizione Sconosciuta 5 10", "/agenda", "/aiuto",
    )

    assert "Esempio: <code>/posizione Eni 50 14,20</code>" in replies[0]
    assert "è già a 140,00 €" in replies[1]
    assert "non è tra le tue posizioni" in replies[2]
    assert "Non trovo il prezzo" in replies[3]
    assert "Prossimi 7 giorni" in replies[4] and "/avvisa" in replies[5]
    assert talk.server.pinned is None


def test_chat_estranea_ignorata(talk):
    server = talk.server
    server.updates = [
        {"update_id": 900, "message": server._incoming(0, "/posizioni", chat_id=66)}
    ]
    asyncio.run(talk.tb.listen_once(talk.settings))

    assert server.texts == [] and not server.updates


def test_resoconto_non_blocca_l_invio_se_i_dati_non_si_leggono(talk, monkeypatch, caplog):
    async def broken(*args):
        raise RuntimeError("ENI.MI 50 azioni")

    monkeypatch.setattr(talk.tb, "load_personal", broken)
    text = asyncio.run(talk.tb.build_brief(None, 1, OGGI))

    assert "Non sono riuscito" in text and "Prossimi 7 giorni" in text
    assert "ENI" not in caplog.text


def test_nei_log_non_finisce_nulla_di_personale(talk, caplog):
    caplog.set_level("INFO")
    talk("/posizione Eni 50 14,20", "/avvisa Nvidia sotto 120", "/posizioni")

    for word in ("ENI", "Eni", "NVDA", "Nvidia", "14,2", "120"):
        assert word not in caplog.text
