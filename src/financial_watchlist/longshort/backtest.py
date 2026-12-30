"""
Prova sullo storico delle regole long e short.

Metodo, fissato prima di guardare i risultati:

1. Le uscite (distanza dello stop e durata) si scelgono solo sul primo
   periodo, provando poche combinazioni.
2. La combinazione scelta si misura una volta sola sul secondo periodo,
   che non ha avuto alcun ruolo nella scelta.
3. Un lato viene acceso solo se nel secondo periodo supera tutti i criteri
   di verdict(): guadagno medio netto positivo, statisticamente distinguibile
   dal caso, e migliore di ingressi fatti senza alcun criterio.

Limite noto: l'universo contiene i titoli che fanno parte degli indici oggi,
quindi i sopravvissuti. Il confronto con gli ingressi senza criterio sugli
stessi titoli serve proprio a non scambiare questo effetto per bravura.
"""

import argparse
import itertools
import logging
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from financial_watchlist.longshort.engine import Trade, run_signals
from financial_watchlist.longshort.market import (
    MARKETS,
    Prices,
    fetch_prices,
    load_universe,
)
from financial_watchlist.longshort.params import (
    LONG,
    SHORT,
    SIDES,
    SideParams,
    Strategy,
    load_strategy,
    save_strategy,
)
from financial_watchlist.longshort.score import VOTO_MASSIMO, technical_scores
from financial_watchlist.longshort.strategy import (
    Features,
    compute_features,
    entry_signals,
)

logger = logging.getLogger(__name__)

INIZIO = "2005-01-01"
INIZIO_VERIFICA = pd.Timestamp("2017-01-01")

STOP_PROVATI = (2.0, 2.5, 3.0)
DURATE_PROVATE = (10, 20, 40, 60)

T_MINIMO = 2.0

SEDUTE_VOTO = 20


@dataclass(frozen=True)
class Stats:
    operazioni: int = 0
    mesi: int = 0
    lordo_medio: float = float("nan")
    costo_medio: float = float("nan")
    netto_medio: float = float("nan")
    positive: float = float("nan")
    peggiore: float = float("nan")
    t: float = float("nan")


@dataclass
class MarketData:
    prices: Prices
    features: Features


@dataclass
class SideResult:
    lato: str
    scelta: SideParams
    griglia: pd.DataFrame
    scelta_periodo: Stats
    verifica: Stats
    riferimento: Stats
    acceso: bool
    motivi: list[str]
    operazioni: pd.DataFrame


def to_frame(trades: list[Trade]) -> pd.DataFrame:
    columns = list(Trade.__dataclass_fields__)

    return pd.DataFrame([vars(t) for t in trades], columns=columns)


def monthly_t(trades: pd.DataFrame, column: str = "netto") -> tuple[int, float]:
    """
    Statistica t sulle medie mensili.

    Le operazioni dello stesso mese si muovono insieme: contarle una per una
    farebbe sembrare solido un risultato che dipende da pochi episodi.
    """

    months = trades.groupby(trades["ingresso"].dt.to_period("M"))[column].mean()
    count = len(months)

    if count < 3 or months.std(ddof=1) == 0:
        return count, float("nan")

    return count, float(months.mean() / (months.std(ddof=1) / np.sqrt(count)))


def summarize(trades: pd.DataFrame) -> Stats:
    if trades.empty:
        return Stats()

    months, t = monthly_t(trades)

    return Stats(
        operazioni=len(trades),
        mesi=months,
        lordo_medio=float(trades["lordo"].mean()),
        costo_medio=float(trades["costo"].mean()),
        netto_medio=float(trades["netto"].mean()),
        positive=float((trades["netto"] > 0).mean()),
        peggiore=float(trades["netto"].min()),
        t=t,
    )


def split(trades: pd.DataFrame, cut: pd.Timestamp = INIZIO_VERIFICA):
    """
    Divide per periodo. Un'operazione a cavallo del confine viene scartata,
    così il periodo di scelta non vede nemmeno un giorno di quello di verifica.
    """

    first = trades[trades["uscita"] < cut]
    second = trades[trades["segnale"] >= cut]

    return first, second


def trades_for(
    data: list[MarketData],
    side: str,
    params: SideParams,
    strategy: Strategy,
    every_day: bool = False,
) -> pd.DataFrame:
    trades = []

    for item in data:
        if every_day:
            # Ingressi senza criterio: ogni titolo, appena si libera il posto.
            signals = item.features.sma200.notna() & item.prices.close.notna()
        else:
            signals = entry_signals(
                item.prices, item.features, side, strategy.estensione_max_atr
            )

        trades += run_signals(
            item.prices, signals, item.features.atr, side,
            params, strategy.costi, strategy.importo_max_eur,
        )

    return to_frame(trades)


def verdict(side: str, test: Stats, reference: Stats) -> tuple[bool, list[str]]:
    reasons = []

    if not test.netto_medio > 0:
        reasons.append("dopo i costi perde in media")

    elif not test.t >= T_MINIMO:
        reasons.append(
            f"il risultato non si distingue dal caso (t {test.t:.1f}, minimo {T_MINIMO:.0f})"
        )

    if not test.netto_medio > reference.netto_medio:
        reasons.append("non fa meglio di ingressi senza criterio sugli stessi titoli")

    return not reasons, reasons


def evaluate_side(data: list[MarketData], side: str, strategy: Strategy) -> SideResult:
    rows, results = [], {}

    for stop, sessions in itertools.product(STOP_PROVATI, DURATE_PROVATE):
        params = SideParams(stop_atr=stop, sedute_max=sessions)
        trades = trades_for(data, side, params, strategy)
        stats = summarize(split(trades)[0])

        results[(stop, sessions)] = trades
        rows.append(
            {"stop_atr": stop, "sedute_max": sessions, **vars(stats)}
        )

    grid = pd.DataFrame(rows)
    ranked = grid.dropna(subset=["t"])

    if ranked.empty:
        raise ValueError(f"Nessuna operazione {side} nel periodo di scelta.")

    best = ranked.loc[ranked["t"].idxmax()]
    chosen = SideParams(
        stop_atr=float(best["stop_atr"]), sedute_max=int(best["sedute_max"])
    )

    trades = results[(chosen.stop_atr, chosen.sedute_max)]
    first, second = split(trades)
    reference = split(trades_for(data, side, chosen, strategy, every_day=True))[1]

    test, base = summarize(second), summarize(reference)
    active, reasons = verdict(side, test, base)

    return SideResult(
        lato=side,
        scelta=replace(
            chosen,
            attivo=active,
            nota="" if active else "; ".join(reasons),
        ),
        griglia=grid,
        scelta_periodo=summarize(first),
        verifica=test,
        riferimento=base,
        acceso=active,
        motivi=reasons,
        operazioni=trades,
    )


def vote_table(
    data: list[MarketData],
    start: pd.Timestamp = INIZIO_VERIFICA,
    horizon: int = SEDUTE_VOTO,
) -> pd.DataFrame:
    """
    Cosa è successo dopo ogni voto tecnico.

    Per ogni voto misura il rendimento dall'apertura successiva alla chiusura
    di horizon sedute dopo, meno la media di tutti i titoli dello stesso
    mercato negli stessi giorni. Usa una seduta ogni horizon, così i periodi
    non si sovrappongono. I costi non sono inclusi.
    """

    samples = []

    for item in data:
        prices = item.prices
        scores = technical_scores(prices.close)
        after = prices.close.shift(-horizon) / prices.open.shift(-1) - 1
        days = scores.index[scores.index >= start][::horizon]

        for day in days:
            row = pd.DataFrame({"voto": scores.loc[day], "dopo": after.loc[day]})
            row = row.dropna()

            if row.empty:
                continue

            row["diff"] = row["dopo"] - row["dopo"].mean()
            means = row.groupby("voto")[["dopo", "diff"]].mean()
            means["casi"] = row.groupby("voto").size()
            samples.append(means.reset_index())

    if not samples:
        return pd.DataFrame(columns=["voto", "casi", "dopo", "diff", "t"])

    grouped = pd.concat(samples).groupby("voto")
    table = grouped.agg(casi=("casi", "sum"), dopo=("dopo", "mean"), diff=("diff", "mean"))
    table["t"] = table["diff"] / (grouped["diff"].std() / np.sqrt(grouped.size()))

    return table.reset_index()


def index_growth(prices: Prices, start: pd.Timestamp = INIZIO_VERIFICA) -> float:
    """Crescita annua composta dell'indice nel periodo di verifica."""

    series = prices.index[prices.index.index >= start]
    years = (series.index[-1] - series.index[0]).days / 365.25

    return float((series.iloc[-1] / series.iloc[0]) ** (1 / years) - 1)


# ---------------------------------------------------------------------------
# Rapporto
# ---------------------------------------------------------------------------


def _pct(value: float, decimals: int = 2) -> str:
    if value != value:
        return "n.d."

    return f"{value * 100:+.{decimals}f}%".replace(".", ",")


def _stats_row(label: str, s: Stats) -> str:
    t = "n.d." if s.t != s.t else f"{s.t:.1f}".replace(".", ",")

    return (
        f"| {label} | {s.operazioni} | {s.mesi} | {_pct(s.lordo_medio)} | "
        f"{_pct(-s.costo_medio)} | {_pct(s.netto_medio)} | "
        f"{_pct(s.positive, 0).lstrip('+')} | {_pct(s.peggiore, 0)} | {t} |"
    )


def yearly_table(trades: pd.DataFrame) -> str:
    if trades.empty:
        return "Nessuna operazione."

    grouped = trades.groupby(trades["ingresso"].dt.year)["netto"]
    lines = ["| Anno | Operazioni | Netto medio |", "|---|---|---|"]

    for year, values in grouped:
        lines.append(f"| {year} | {len(values)} | {_pct(values.mean())} |")

    return "\n".join(lines)


def render(
    data: list[MarketData], results: list[SideResult], strategy: Strategy
) -> str:
    costs = strategy.costi
    size = strategy.importo_max_eur
    lines = [
        "# Prova sullo storico: long e short",
        "",
        f"Generata il {datetime.now(timezone.utc):%d/%m/%Y}. "
        f"Scelta delle uscite su dati fino al {INIZIO_VERIFICA - pd.Timedelta(days=1):%d/%m/%Y}, "
        f"verifica dal {INIZIO_VERIFICA:%d/%m/%Y}.",
        "",
    ]

    for item in data:
        p = item.prices
        lines.append(
            f"- {p.market.nome}: {p.close.shape[1]} titoli, dati "
            f"{p.close.index[0]:%d/%m/%Y} - {p.last_session:%d/%m/%Y}, indice "
            f"{_pct(index_growth(p), 1)} l'anno nella verifica (senza dividendi)"
        )

    lines += [
        "",
        f"Costi ipotizzati su {size:.0f} EUR: {costs.commissione_eur} EUR per ordine, "
        f"spread {costs.spread_pct:.2%} e cambio {costs.cambio_pct:.2%} per lato (cambio solo USA), "
        f"finanziamento short {costs.finanziamento_short_annuo:.0%} l'anno.",
    ]

    header = (
        "| Periodo | Operazioni | Mesi | Lordo medio | Costi | Netto medio | "
        "In utile | Peggiore | t |\n|---|---|---|---|---|---|---|---|---|"
    )

    for r in results:
        lines += [
            "",
            f"## {r.lato.upper()}: {'ACCESO' if r.acceso else 'SPENTO'}",
            "",
            f"Uscite scelte: stop a {r.scelta.stop_atr} ATR, massimo {r.scelta.sedute_max} sedute.",
            "" if r.acceso else f"Motivo: {'; '.join(r.motivi)}.",
            "",
            header,
            _stats_row("Scelta", r.scelta_periodo),
            _stats_row("**Verifica**", r.verifica),
            _stats_row("Ingressi senza criterio (verifica)", r.riferimento),
            "",
            yearly_table(r.operazioni),
        ]

    lines += [
        "",
        "## Il voto tecnico prevede qualcosa?",
        "",
        f"Rendimento nelle {SEDUTE_VOTO} sedute dopo il voto, dal "
        f"{INIZIO_VERIFICA:%d/%m/%Y}, costi esclusi.",
        "",
        "| Voto | Casi | Rendimento medio | Differenza dalla media dei titoli | t |",
        "|---|---|---|---|---|",
    ]

    for row in vote_table(data).sort_values("voto", ascending=False).itertuples():
        lines.append(
            f"| {row.voto:.0f}/{VOTO_MASSIMO} | {row.casi} | {_pct(row.dopo)} | "
            f"{_pct(row.diff)} | {row.t:.1f} |"
        )

    lines += [
        "",
        "## Limiti",
        "",
        "- I titoli sono quelli negli indici oggi: chi è uscito o fallito non c'è. "
        "Il long ne risulta abbellito, lo short penalizzato.",
        "- Le date storiche delle trimestrali non sono disponibili, quindi il blocco "
        "a ridosso dei conti non è simulato.",
        "- Rendimenti in valuta locale, senza l'effetto del cambio euro/dollaro.",
        "- I risultati passati non garantiscono quelli futuri.",
        "",
    ]

    return "\n".join(lines)


def run(strategy: Strategy, now: datetime | None = None):
    now = now or datetime.now(timezone.utc)
    universe = load_universe()
    data = []

    for code in MARKETS:
        prices = fetch_prices(universe, code, now, start=INIZIO)
        data.append(MarketData(prices, compute_features(prices)))

    return data, [evaluate_side(data, side, strategy) for side in SIDES]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Prova sullo storico long e short.")
    parser.add_argument("--rapporto", type=Path, default=Path("prova_storica.md"))
    parser.add_argument(
        "--salva",
        action="store_true",
        help="Scrive in data/strategia.json le uscite scelte e gli interruttori.",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s - %(message)s")

    strategy = load_strategy()
    data, results = run(strategy)
    report = render(data, results, strategy)

    args.rapporto.write_text(report, encoding="utf-8")
    print(report)

    for r in results:
        print(f"\n### Griglia {r.lato} (periodo di scelta)")
        print(r.griglia.round(4).to_string(index=False))

    if args.salva:
        by_side = {r.lato: r.scelta for r in results}
        save_strategy(replace(strategy, long=by_side[LONG], short=by_side[SHORT]))


if __name__ == "__main__":
    main()
