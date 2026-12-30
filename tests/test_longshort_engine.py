import re
from dataclasses import replace
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from financial_watchlist.longshort import backtest as bt
from financial_watchlist.longshort.engine import Bars, follow_position, run_signals
from financial_watchlist.longshort.market import (
    MARKETS,
    build_prices,
    drop_incomplete,
    load_universe,
)
from financial_watchlist.longshort.params import (
    LONG,
    SHORT,
    Costs,
    SideParams,
    Strategy,
    load_strategy,
    save_strategy,
)
from financial_watchlist.longshort.strategy import (
    ROSSO,
    VERDE,
    compute_features,
    entry_signals,
)
from longshort_data import make_prices, raw_prices, trend


def bars(rows):
    o, h, l, c = np.array(rows, float).T

    return Bars(pd.bdate_range("2024-01-01", periods=len(o)).to_numpy(), o, h, l, c)


# --- operazione singola ----------------------------------------------------


def test_long_stop_dentro_la_seduta_esce_al_prezzo_di_stop():
    result = follow_position(
        bars([(100, 101, 99, 100), (100, 101, 94, 96)]), 0, LONG, 0.05, 20
    )

    assert (result.uscita, result.motivo, result.chiusa) == (1, "stop", True)
    assert result.prezzo == pytest.approx(95)


def test_long_salto_al_ribasso_esce_all_apertura_non_allo_stop():
    result = follow_position(
        bars([(100, 101, 99, 100), (82, 84, 80, 83)]), 0, LONG, 0.05, 20
    )

    assert result.prezzo == 82
    assert result.motivo == "salto oltre lo stop"


def test_short_salto_al_rialzo_perde_piu_dello_stop():
    result = follow_position(
        bars([(100, 101, 99, 100), (125, 130, 124, 128)]), 0, SHORT, 0.05, 20
    )

    assert result.prezzo == 125


def test_short_stop_e_sopra_il_prezzo():
    result = follow_position(
        bars([(100, 101, 99, 100), (100, 106, 99, 104)]), 0, SHORT, 0.05, 20
    )

    assert result.prezzo == pytest.approx(105)


def test_uscita_per_durata_e_posizione_in_corso():
    flat = bars([(100, 101, 99, 100)] * 5)

    done = follow_position(flat, 0, LONG, 0.05, 5)
    running = follow_position(flat, 0, LONG, 0.05, 6)

    assert (done.uscita, done.motivo, done.chiusa) == (4, "durata massima", True)
    assert (running.uscita, running.chiusa) == (4, False)


# --- costi e importo -------------------------------------------------------


def test_costi_long_italia_e_short_usa():
    costs = Costs(
        commissione_eur=2.5, spread_pct=0.001, cambio_pct=0.002,
        finanziamento_short_annuo=0.073,
    )

    assert costs.round_trip(LONG, "IT", 30, 500) == pytest.approx(0.012)
    assert costs.round_trip(SHORT, "US", 10, 500) == pytest.approx(0.018)


def test_importo_limitato_dalla_perdita_massima():
    strategy = Strategy(importo_max_eur=500, perdita_max_eur=40)

    assert strategy.size_eur(0.05) == 500
    assert strategy.size_eur(0.16) == pytest.approx(250)

    with pytest.raises(ValueError):
        strategy.size_eur(0)


def test_strategia_salvata_e_riletta(tmp_path):
    strategy = Strategy(long=SideParams(True, False, 3.0, 40, "x"), perdita_max_eur=25)
    path = tmp_path / "s.json"
    save_strategy(strategy, path)

    assert load_strategy(path) == strategy
    assert load_strategy(tmp_path / "manca.json") == Strategy()


# --- segnali ---------------------------------------------------------------


def test_long_solo_con_mercato_verde_e_short_solo_con_mercato_rosso():
    stocks = {"SU": trend(400, 0.002), "GIU": trend(400, -0.002)}
    up = make_prices(stocks, trend(400, 0.0005))
    down = make_prices(stocks, trend(400, -0.0005))
    fu, fd = compute_features(up), compute_features(down)

    assert fu.regime.iloc[-1] == VERDE and fd.regime.iloc[-1] == ROSSO

    wide = 10.0
    assert entry_signals(up, fu, LONG, wide).iloc[-1].to_dict() == {
        "SU": True, "GIU": False,
    }
    assert not entry_signals(up, fu, SHORT, wide).to_numpy().any()
    assert entry_signals(down, fd, SHORT, wide).iloc[-1].to_dict() == {
        "SU": False, "GIU": True,
    }
    assert not entry_signals(down, fd, LONG, wide).to_numpy().any()


def test_indice_a_ridosso_delle_medie_e_giallo():
    """Caso reale del 29/12/2026: S&P 500 a mezzo punto dalla sua media."""

    from financial_watchlist.longshort.strategy import GIALLO, market_regime

    dates = pd.bdate_range("2025-01-01", periods=300)
    flat = pd.Series(7400.0, dates)

    for last in (7393.4, 7412.0):
        index = flat.copy()
        index.iloc[-1] = last
        assert market_regime(index).iloc[-1] == GIALLO


def test_prezzo_troppo_esteso_non_da_segnale():
    prices = make_prices({"SU": trend(400, 0.01)}, trend(400, 0.0005), spread=0.001)
    features = compute_features(prices)

    assert features.estensione["SU"].iloc[-1] > 1
    assert not entry_signals(prices, features, LONG, 1.0)["SU"].iloc[-1]


def test_i_segnali_non_guardano_il_futuro():
    days = 700
    stocks = {f"T{i}": trend(days, 0.0003, noise=0.015, seed=i) for i in range(6)}
    index = trend(days, 0.0002, noise=0.008, seed=99)
    full = make_prices(stocks, index)
    cut = 520
    partial = make_prices({k: v[:cut] for k, v in stocks.items()}, index[:cut])

    for side in (LONG, SHORT):
        a = entry_signals(full, compute_features(full), side, 1.0).iloc[:cut]
        b = entry_signals(partial, compute_features(partial), side, 1.0)
        pd.testing.assert_frame_equal(a, b, check_freq=False)


def test_ingresso_all_apertura_successiva_e_una_posizione_per_titolo():
    prices = make_prices({"A": trend(60, 0.001)}, trend(60, 0.001))
    signals = pd.DataFrame(True, prices.close.index, ["A"])
    atr = prices.close * 0.02
    trades = run_signals(
        prices, signals, atr, LONG, SideParams(stop_atr=2.5, sedute_max=10), Costs(), 500
    )
    dates = list(prices.close.index)

    assert trades
    for t in trades:
        assert dates.index(t.ingresso) == dates.index(t.segnale) + 1
        assert t.prezzo_ingresso == prices.open.loc[t.ingresso, "A"]
    for first, second in zip(trades, trades[1:]):
        assert second.ingresso > first.uscita


# --- dati ------------------------------------------------------------------


def test_seduta_in_corso_esclusa():
    data = pd.DataFrame({"x": [1, 2]}, index=pd.to_datetime(["2026-12-28", "2026-12-29"]))
    us = MARKETS["US"]

    during = datetime(2026, 12, 29, 18, 0, tzinfo=timezone.utc)
    after = datetime(2026, 12, 29, 21, 30, tzinfo=timezone.utc)

    assert len(drop_incomplete(data, us, during)) == 1
    assert len(drop_incomplete(data, us, after)) == 2


def test_titolo_senza_dati_viene_scartato():
    raw = raw_prices({"A": trend(30, 0.001), "^GSPC": trend(30, 0.001)})
    for field in ("Open", "High", "Low", "Close"):
        raw[(field, "VUOTO")] = np.nan

    prices = build_prices(raw, MARKETS["US"], datetime(2030, 1, 1, tzinfo=timezone.utc))

    assert list(prices.close.columns) == ["A"]


def test_universo():
    data = load_universe()

    assert (data["Mercato"] == "IT").sum() == 40
    assert (data["Mercato"] == "US").sum() > 480
    assert data.loc[data["Ticker"] == "ANF", "Gruppo"].item() == "retail"
    assert data.loc[data["Mercato"] == "IT", "Ticker"].str.endswith(".MI").all()


# --- prova sullo storico ---------------------------------------------------


def test_divisione_dei_periodi_scarta_le_operazioni_a_cavallo():
    cut = bt.INIZIO_VERIFICA
    day = pd.Timedelta(days=1)
    trades = pd.DataFrame(
        {
            "segnale": [cut - 30 * day, cut - 5 * day, cut],
            "uscita": [cut - 10 * day, cut + 5 * day, cut + 9 * day],
        }
    )
    first, second = bt.split(trades)

    assert list(first.index) == [0]
    assert list(second.index) == [2]


def test_verdetto():
    base = bt.Stats(netto_medio=0.001, t=1)

    assert bt.verdict(LONG, bt.Stats(netto_medio=0.01, t=2.5), base) == (True, [])
    assert not bt.verdict(LONG, bt.Stats(netto_medio=0.01, t=1.2), base)[0]
    assert not bt.verdict(LONG, bt.Stats(netto_medio=-0.01, t=-1), base)[0]
    assert not bt.verdict(LONG, bt.Stats(netto_medio=0.0005, t=3), base)[0]
    assert not bt.verdict(LONG, bt.Stats(), base)[0]


def test_su_prezzi_casuali_i_lati_restano_spenti():
    """Senza alcun vantaggio reale nei dati la prova non deve trovarne uno."""

    days = 5200
    common = np.random.default_rng(5).normal(0, 0.01, days)
    index = 100 * np.exp(np.cumsum(common))
    stocks = {
        f"T{i}": 100 * np.exp(
            np.cumsum(common + np.random.default_rng(100 + i).normal(0, 0.012, days))
        )
        for i in range(12)
    }
    prices = make_prices(stocks, index, start="2005-01-03")
    data = [bt.MarketData(prices, compute_features(prices))]
    strategy = Strategy()
    results = [bt.evaluate_side(data, side, strategy) for side in (LONG, SHORT)]

    assert not any(r.acceso for r in results)

    report = bt.render(data, results, strategy)
    assert "LONG: SPENTO" in report and "SHORT: SPENTO" in report
    assert not re.search(r"\bnan\b", report)


def test_statistica_mensile_non_conta_i_doppioni():
    dates = pd.to_datetime(["2020-01-05", "2020-02-05", "2020-03-05", "2020-04-05"])
    single = pd.DataFrame({"ingresso": dates, "netto": [0.02, -0.01, 0.03, 0.01]})
    repeated = pd.concat([single] * 50, ignore_index=True)

    assert bt.monthly_t(single) == pytest.approx(bt.monthly_t(repeated))


def test_strategia_sostituibile():
    assert replace(Strategy(), importo_max_eur=100).size_eur(0.05) == 100


def test_voto_uguale_a_quello_della_watchlist():
    from financial_watchlist.indicators import calculate_indicators
    from financial_watchlist.longshort.score import technical_scores
    from financial_watchlist.signals import evaluate_buy_signal

    stocks = {f"T{i}": trend(320, 0.0004, noise=0.015, seed=i) for i in range(25)}
    prices = make_prices(stocks, trend(320, 0.0005))
    scores = technical_scores(prices.close)

    for ticker in stocks:
        single = pd.DataFrame(
            {
                "High": prices.high[ticker],
                "Low": prices.low[ticker],
                "Close": prices.close[ticker],
            }
        )
        for end in (260, 320):
            expected = evaluate_buy_signal(calculate_indicators(single.iloc[:end]))[2]
            assert scores[ticker].iloc[end - 1] == expected

    assert scores.iloc[150].isna().all()


def test_tabella_dei_voti_confronta_con_la_media_dei_titoli():
    stocks = {f"T{i}": trend(700, 0.0003, noise=0.01, seed=i) for i in range(20)}
    prices = make_prices(stocks, trend(700, 0.0003), start="2017-06-01")
    table = bt.vote_table([bt.MarketData(prices, compute_features(prices))])

    assert table["casi"].sum() % 20 == 0
    assert table["voto"].between(0, 7).all()
    weighted = (table["diff"] * table["casi"]).sum() / table["casi"].sum()
    assert abs(weighted) < 0.02
