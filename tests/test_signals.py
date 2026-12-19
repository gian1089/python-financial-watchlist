
import pandas as pd
import pytest

from financial_watchlist.signals import evaluate_buy_signal


def create_signal_data(**overrides):
    """Crea un DataFrame sintetico con 200 sedute."""

    data = pd.DataFrame({
        "Close": [110.0] * 200,
        "SMA_20": [105.0] * 200,
        "SMA_50": [103.0] * 200,
        "SMA_200": [100.0] * 200,
        "RSI_14": [60.0] * 200,
        "MACD": [2.0] * 200,
        "MACD_SIGNAL": [1.0] * 200,
    })

    # RSI della seduta precedente
    data.loc[198, "RSI_14"] = 55.0

    # Modifica i valori dell'ultima seduta
    for column, value in overrides.items():
        data.loc[199, column] = value

    return data


def test_all_conditions_positive():
    data = create_signal_data()

    judgment, message, score = evaluate_buy_signal(data)

    assert score == 7
    assert judgment == "POSSIBILE ACQUISTO - CONFERMARE"
    assert message


@pytest.mark.parametrize(
    "overrides, expected_score, expected_judgment",
    [
        # 1. Prezzo sotto SMA20, ma sopra SMA50
        (
            {"Close": 103.0, "SMA_20": 105.0, "SMA_50": 102.0, "SMA_200": 100.0}, 
            6,
            "POSSIBILE ACQUISTO - CONFERMARE",
        ),

        # 2. Prezzo sotto SMA50, ma sopra SMA20
        (
            {"Close": 103.0, "SMA_20": 100.0, "SMA_50": 105.0},
            6,
            "POSSIBILE ACQUISTO - CONFERMARE",
        ),

        # 3. SMA50 sotto SMA200
        (
            {"SMA_50": 99.0},
            6,
            "ATTENDERE CONFERMA",
        ),

        # 4. Prezzo sotto SMA200
        (
            {
                "Close": 99.0,
                "SMA_20": 90.0,
                "SMA_50": 95.0,
                "SMA_200": 100.0,
            },
            5,
            "NESSUN INGRESSO - MONITORARE",
        ),

        # 5. MACD sotto Signal
        (
            {"MACD": 0.0, "MACD_SIGNAL": 1.0},
            6,
            "POSSIBILE ACQUISTO - CONFERMARE",
        ),

        # 6. RSI fuori dalla fascia 45-68
        (
            {"RSI_14": 70.0},
            6,
            "POSSIBILE ACQUISTO - CONFERMARE",
        ),

        # 7. RSI non in miglioramento
        (
            {"RSI_14": 60.0},
            6,
            "POSSIBILE ACQUISTO - CONFERMARE",
        ),
    ],
)
def test_individual_conditions(overrides, expected_score, expected_judgment):
    data = create_signal_data(**overrides)

    # Per il test RSI non in miglioramento,
    # la seduta precedente deve avere RSI superiore a quello attuale.
    if overrides == {"RSI_14": 60.0}:
        data.loc[198, "RSI_14"] = 65.0

    judgment, message, score = evaluate_buy_signal(data)

    assert score == expected_score
    assert judgment == expected_judgment


def test_wait_for_confirmation():
    data = create_signal_data(
        SMA_20=115.0,
        MACD=0.0,
        MACD_SIGNAL=1.0,
    )
    data.loc[198, "RSI_14"] = 65.0

    judgment, message, score = evaluate_buy_signal(data)

    assert score == 4
    assert judgment == "ATTENDERE CONFERMA"


def test_weak_market():
    data = create_signal_data(
        Close=90.0,
        SMA_20=100.0,
        SMA_50=105.0,
        SMA_200=110.0,
        RSI_14=30.0,
        MACD=0.0,
        MACD_SIGNAL=1.0,
    )
    data.loc[198, "RSI_14"] = 35.0

    judgment, message, score = evaluate_buy_signal(data)

    assert judgment == "DEBOLE - NON ANTICIPARE"


def test_no_entry_to_monitor():
    data = create_signal_data(
        Close=90.0,
        SMA_20=100.0,
        SMA_50=105.0,
        SMA_200=110.0,
        RSI_14=40.0,
        MACD=2.0,
        MACD_SIGNAL=1.0,
    )
    data.loc[198, "RSI_14"] = 45.0

    judgment, message, score = evaluate_buy_signal(data)

    assert judgment == "NESSUN INGRESSO - MONITORARE"


def test_missing_columns():
    data = create_signal_data().drop(columns=["SMA_200"])

    judgment, message, score = evaluate_buy_signal(data)

    assert judgment == "DATI INSUFFICIENTI"
    assert score == 0


def test_less_than_200_sessions():
    data = create_signal_data().tail(199)

    judgment, message, score = evaluate_buy_signal(data)

    assert judgment == "DATI INSUFFICIENTI"
    assert score == 0


def test_missing_latest_indicator():
    data = create_signal_data()
    data.loc[199, "RSI_14"] = float("nan")

    judgment, message, score = evaluate_buy_signal(data)

    assert judgment == "DATI INSUFFICIENTI"
    assert score == 0


def test_missing_previous_rsi():
    data = create_signal_data()
    data.loc[198, "RSI_14"] = float("nan")

    judgment, message, score = evaluate_buy_signal(data)

    assert judgment == "DATI INSUFFICIENTI"
    assert score == 0


def test_build_conditions_matches_score():
    from financial_watchlist.signals import build_conditions

    data = create_signal_data(Close=103.0, SMA_20=105.0, RSI_14=50.0)

    conditions = build_conditions(data.iloc[-1], data.iloc[-2])
    _, _, score = evaluate_buy_signal(data)

    assert len(conditions) == 7
    assert all(isinstance(value, bool) for value in conditions.values())
    assert conditions["Prezzo sopra SMA20"] is False
    assert conditions["RSI in miglioramento"] is False
    assert sum(conditions.values()) == score
