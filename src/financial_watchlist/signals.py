
import pandas as pd


def build_conditions(
    latest: pd.Series,
    previous: pd.Series,
) -> dict[str, bool]:
    """
    Restituisce le sette condizioni tecniche con il relativo esito,
    calcolate sull'ultima seduta e su quella precedente.

    Presuppone che gli indicatori siano disponibili (non NaN):
    il controllo è a carico di evaluate_buy_signal.
    """

    price = latest["Close"]
    sma20 = latest["SMA_20"]
    sma50 = latest["SMA_50"]
    sma200 = latest["SMA_200"]
    rsi = latest["RSI_14"]
    macd = latest["MACD"]
    macd_signal = latest["MACD_SIGNAL"]

    previous_rsi = previous["RSI_14"]

    return {
        "Prezzo sopra SMA20": bool(price > sma20),
        "Prezzo sopra SMA50": bool(price > sma50),
        "SMA50 sopra SMA200": bool(sma50 > sma200),
        "Prezzo sopra SMA200": bool(price > sma200),
        "MACD sopra Signal": bool(macd > macd_signal),
        "RSI in fascia costruttiva (45-68)": bool(45 <= rsi <= 68),
        "RSI in miglioramento": bool(rsi > previous_rsi),
    }


def evaluate_buy_signal(data: pd.DataFrame) -> tuple[str, str, int]:
    """
    Valuta un possibile ingresso in acquisto sulla base di 7 condizioni
    tecniche, trasferite dalla logica del programma originale.

    Restituisce:
        tuple[str, str, int]:
            - giudizio
            - motivazione
            - score (da 0 a 7)
    """

    required_columns = {
        "Close",
        "SMA_20",
        "SMA_50",
        "SMA_200",
        "RSI_14",
        "MACD",
        "MACD_SIGNAL",
    }

    missing = required_columns - set(data.columns)

    if missing:
        return (
            "DATI INSUFFICIENTI",
            f"Colonne mancanti: {', '.join(sorted(missing))}",
            0,
        )

    if len(data) < 200:
        return (
            "DATI INSUFFICIENTI",
            "Servono almeno 200 sedute per valutare il trend lungo.",
            0,
        )

    latest = data.iloc[-1]
    previous = data.iloc[-2]

    # Verifica che i dati necessari siano disponibili
    latest_values = [
        latest["Close"],
        latest["SMA_20"],
        latest["SMA_50"],
        latest["SMA_200"],
        latest["RSI_14"],
        latest["MACD"],
        latest["MACD_SIGNAL"],
    ]

    if any(pd.isna(value) for value in latest_values):
        return (
            "DATI INSUFFICIENTI",
            "Alcuni indicatori dell'ultima seduta non sono disponibili.",
            0,
        )

    if pd.isna(previous["RSI_14"]):
        return (
            "DATI INSUFFICIENTI",
            "RSI della seduta precedente non disponibile.",
            0,
        )

    # Valori dell'ultima seduta
    price = latest["Close"]
    sma50 = latest["SMA_50"]
    sma200 = latest["SMA_200"]
    rsi = latest["RSI_14"]
    macd = latest["MACD"]
    macd_signal = latest["MACD_SIGNAL"]

    # Le sette condizioni originali
    conditions = build_conditions(latest, previous)

    score = sum(conditions.values())

    # Classificazione del segnale
    if (
        score >= 6
        and price > sma200
        and sma50 > sma200
    ):
        positive = [
            name for name, value in conditions.items() if value
        ]

        judgment = "POSSIBILE ACQUISTO - CONFERMARE"
        message = (
            f"Condizioni positive: {', '.join(positive)}. "
            "Il quadro tecnico è favorevole, ma l'ingresso "
            "deve essere confermato."
        )

    elif score >= 4 and price > sma200:
        negative = [
            name for name, value in conditions.items() if not value
        ]

        judgment = "ATTENDERE CONFERMA"
        message = (
            f"Condizioni ancora mancanti: {', '.join(negative)}."
        )

    elif rsi < 35 and macd < macd_signal:
        judgment = "DEBOLE - NON ANTICIPARE"
        message = (
            "RSI sotto 35 e MACD sotto la linea Signal: "
            "quadro tecnico debole."
        )

    else:
        judgment = "NESSUN INGRESSO - MONITORARE"
        message = "Le condizioni tecniche non confermano un ingresso."

    return judgment, message, score
