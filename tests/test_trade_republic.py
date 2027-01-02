import pytest

from financial_watchlist import personal as ps
from financial_watchlist import trade_republic as tr
from test_personal import quote, talk  # noqa: F401 - talk è una fixture

INTESTAZIONE = (
    '"datetime","date","account_type","category","type","asset_class","name",'
    '"symbol","shares","price","amount","fee","tax","currency","original_amount",'
    '"original_currency","fx_rate","description","transaction_id",'
    '"counterparty_name","counterparty_iban","payment_reference","mcc_code"'
)
APPLE, ETF, BOND = "US0378331005", "IE00B4L5Y983", "US912810TM09"


def row(day, kind, isin="", shares="", amount="", name="", classe="STOCK", cat="TRADING"):
    iban = "XX00PROVA" if cat == "CASH" else ""
    return (
        f'"{day}T10:00:00.000Z","{day}","DEFAULT","{cat}","{kind}","{classe}",'
        f'"{name}","{isin}","{shares}","","{amount}","-1.00","","EUR","","","",'
        f'"","id","ROSSI MARIO","{iban}","",""'
    )


def export(*rows):
    return "\n".join([INTESTAZIONE, *rows, ""])


FILE = export(
    row("2026-03-02", "TRANSFER_INSTANT_INBOUND", amount="900.00", cat="CASH"),
    row("2026-03-03", "BUY", APPLE, "1.0000000000", "-200.00", "Apple"),
    row("2026-03-04", "BUY", ETF, "2.5000000000", "-250.00", "Core MSCI World", "FUND"),
    row("2026-03-05", "BUY", BOND, "50.0000000000", "-30.00", "Nov. 2041", "BOND"),
    row("2026-03-06", "BUY", APPLE, "3.0000000000", "-660.00", "Apple"),
    row("2026-03-09", "DIVIDEND", APPLE, "4.0000000000", "0.80", "Apple", cat="CASH"),
    row("2026-03-10", "SELL", APPLE, "-1.0000000000", "230.00", "Apple"),
    row("2026-03-11", "BUY", "US88160R1014", "0.5000000000", "-100.00", "Tesla"),
    row("2026-03-12", "SELL", "US88160R1014", "-0.5000000000", "120.00", "Tesla"),
)


@pytest.fixture
def yahoo(monkeypatch):
    symbols = {APPLE: "AAPL", ETF: "EUNL.DE", "US88160R1014": "TSLA"}
    asked = []

    def find(isin):
        asked.append(isin)
        return symbols.get(isin)

    monkeypatch.setattr(tr, "find_ticker", find)

    return asked


def test_posizioni_dal_file():
    result = tr.parse_export("\ufeff" + FILE)
    lots = {lot.isin: lot for lot in result.aperte}

    # (200 + 660) / 4 = 215: la vendita non cambia il prezzo medio.
    assert lots[APPLE].quantita == pytest.approx(3)
    assert lots[APPLE].prezzo == pytest.approx(215)
    assert lots[APPLE].ultimo == pytest.approx(230)
    assert lots[ETF].prezzo == pytest.approx(100)
    assert [lot.nome for lot in result.vendute] == ["Tesla"]
    assert (result.dal.isoformat(), result.al.isoformat()) == ("2026-03-02", "2026-03-12")
    assert result.dubbi == []


def test_l_ordine_delle_righe_non_conta():
    head, *rows = FILE.strip().split("\n")

    assert tr.parse_export("\n".join([head, *reversed(rows)])) == tr.parse_export(FILE)


def test_riacquisto_dopo_la_vendita_riparte_da_zero():
    text = export(
        row("2026-01-02", "BUY", APPLE, "1", "-100", "Apple"),
        row("2026-01-03", "SELL", APPLE, "-1", "150", "Apple"),
        row("2026-01-04", "BUY", APPLE, "2", "-400", "Apple"),
    )

    assert tr.parse_export(text).aperte[0].prezzo == pytest.approx(200)


@pytest.mark.parametrize(
    "text, reason",
    [
        ("a,b\n1,2\n", "Non è il CSV"),
        ("", "Non è il CSV"),
        (export(), "Nel file non ci sono"),
        (export(row("2026-01-02", "SELL", APPLE, "-1", "9", "Apple")), "senza il suo acquisto"),
        (export(row("2026-01-02", "BUY", APPLE, "uno", "-9", "Apple")), "non è leggibile"),
        (export(row("ieri", "BUY", APPLE, "1", "-9", "Apple")), "non è leggibile"),
    ],
)
def test_file_non_utilizzabile(text, reason):
    with pytest.raises(tr.ExportError, match=reason):
        tr.parse_export(text)


def test_movimento_sconosciuto_segnalato():
    text = export(
        row("2026-01-02", "BUY", APPLE, "1", "-100", "Apple"),
        row("2026-01-03", "SPLIT", APPLE, "3", "", "Apple", cat="CORPORATE_ACTION"),
    )

    assert tr.parse_export(text).dubbi == ["Apple"]


def test_scelta_della_quotazione():
    assert tr.choose_symbol(APPLE, ["APC.DE", "AAPL", "AAPL.MX"]) == "AAPL"
    assert tr.choose_symbol(ETF, ["IWDA.L", "SWDA.MI", "EUNL.DE"]) == "SWDA.MI"
    assert tr.choose_symbol(ETF, ["IWDA.L"]) == "IWDA.L"
    assert tr.choose_symbol(ETF, []) is None


def test_ricerca_su_yahoo(monkeypatch):
    import yfinance as yf

    class Search:
        def __init__(self, query, **kwargs):
            if query == BOND:
                raise ConnectionError(query)
            self.quotes = [{"symbol": "APC.F"}, {"symbol": "AAPL"}, {"index": "x"}]

    monkeypatch.setattr(yf, "Search", Search)

    assert tr.find_ticker(APPLE) == "AAPL"
    assert tr.find_ticker(BOND) is None
    assert tr.find_ticker("US02079K3059") == "GOOGL"


def test_invio_del_file_al_bot(talk, yahoo, caplog):  # noqa: F811
    caplog.set_level("INFO")
    talk.prices.update({"AAPL": quote(236.5, atr=4), "EUNL.DE": quote(110, atr=1)})
    talk("/posizione Eni 50 14,20", "/avvisa Nvidia sotto 120")
    replies = talk.file(FILE)

    assert "dal 02/03/2026 al 12/03/2026" in replies[0]
    assert "Nov. 2041 (obbligazione)" in replies[0] and "Tolte" not in replies[0]
    assert "+10,0% (+64 €)" in replies[0]
    assert "cancellato il file" in replies[1] and talk.server.deleted == [77]

    saved = ps.parse(talk.server.messages[talk.server.pinned]["text"])
    assert saved.posizioni == [
        ps.Holding("AAPL", "Apple", 3, 215, 224.5),
        ps.Holding("EUNL.DE", "Core MSCI World", 2.5, 100, 107),
        ps.Holding("ENI.MI", "Eni", 50, 14.2, 14.1),
    ]
    assert len(saved.avvisi) == 1

    # File nuovo: Apple venduta, ETF incrementato, livelli d'uscita conservati.
    talk("/uscita EUNL.DE 95")
    yahoo.clear()
    replies = talk.file(
        FILE
        + row("2026-04-01", "SELL", APPLE, "-3", "700", "Apple") + "\n"
        + row("2026-04-02", "BUY", ETF, "2.5", "-300", "Core MSCI World", "FUND") + "\n"
    )

    assert "Tolte perché vendute: Apple" in replies[0]
    saved = ps.parse(talk.server.messages[talk.server.pinned]["text"])
    assert saved.posizioni == [
        ps.Holding("EUNL.DE", "Core MSCI World", 5, 110, 95),
        ps.Holding("ENI.MI", "Eni", 50, 14.2, 14.1),
    ]
    assert ETF not in yahoo and APPLE not in yahoo

    for word in ("ROSSI", "XX00", "Apple", "AAPL", APPLE, "Esportazione"):
        assert word not in caplog.text


def test_quotazione_sospetta_e_titolo_non_trovato(talk, yahoo):  # noqa: F811
    talk.prices["AAPL"] = quote(23, atr=1)
    replies = talk.file(FILE)

    assert "da controllare: Apple" in replies[0]
    assert "Nov. 2041 (obbligazione), Core MSCI World" in replies[0]


def test_file_sbagliato_non_cambia_nulla(talk, yahoo):  # noqa: F811
    talk("/posizione Eni 50 14,20")
    before = talk.server.messages[talk.server.pinned]["text"]

    assert "Non ho cambiato nulla" in talk.file("a,b\n1,2\n")[0]
    assert "esportalo di nuovo" in talk.file(FILE.replace("Apple", "é").encode("latin-1"))[0]
    assert "solo il CSV" in talk.file("x", name="foto.pdf")[0]
    assert talk.server.messages[talk.server.pinned]["text"] == before
    assert talk.server.deleted == []


def test_file_con_un_altro_messaggio_fissato(talk, yahoo):  # noqa: F811
    talk("/posizione Eni 50 14,20")
    ours = talk.server.pinned
    before = talk.server.messages[ours]["text"]
    talk.server.messages[900] = talk.server._incoming(899, "Lista della spesa")
    talk.server.pinned = 900

    reply = talk.file(FILE)[0]

    assert "altro messaggio fissato" in reply and "Non ho cambiato nulla" in reply
    assert talk.server.messages[ours]["text"] == before
    assert talk.server.pinned == 900 and talk.server.deleted == []


def test_errore_imprevisto_senza_dettagli_nei_log(talk, yahoo, monkeypatch, caplog):  # noqa: F811
    def broken(*args):
        raise RuntimeError("Apple 3 azioni")

    monkeypatch.setattr(tr, "merge", broken)

    assert "Non sono riuscito" in talk.file(FILE)[0]
    assert "RuntimeError" in caplog.text and "Apple" not in caplog.text
