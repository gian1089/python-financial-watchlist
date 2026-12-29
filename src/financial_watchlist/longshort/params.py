"""Parametri della strategia, letti da data/strategia.json."""

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from financial_watchlist.config import COMMISSIONE_DEFAULT, DATA_DIR

FILE_STRATEGIA = DATA_DIR / "strategia.json"

LONG = "long"
SHORT = "short"
SIDES = (LONG, SHORT)


@dataclass(frozen=True)
class SideParams:
    """
    Regole di uscita di un lato e interruttori.

    attivo    le regole hanno superato la prova sullo storico
    simulato  segui comunque i segnali nel portafoglio simulato
    """

    attivo: bool = False
    simulato: bool = True
    stop_atr: float = 2.5
    sedute_max: int = 20
    nota: str = ""


@dataclass(frozen=True)
class Costs:
    """Ipotesi di costo. Vanno adattate al proprio broker."""

    commissione_eur: float = COMMISSIONE_DEFAULT  # per ordine
    spread_pct: float = 0.0005  # per lato
    cambio_pct: float = 0.0015  # per lato, solo titoli USA
    finanziamento_short_annuo: float = 0.06  # sul controvalore, giorni di calendario

    def round_trip(self, side: str, market: str, days: int, size_eur: float) -> float:
        """Costo totale dell'operazione, in frazione del controvalore."""

        cost = 2 * self.commissione_eur / size_eur + 2 * self.spread_pct

        if market == "US":
            cost += 2 * self.cambio_pct

        if side == SHORT:
            cost += self.finanziamento_short_annuo * max(days, 0) / 365

        return cost


@dataclass(frozen=True)
class Strategy:
    long: SideParams = field(default_factory=SideParams)
    short: SideParams = field(default_factory=SideParams)
    costi: Costs = field(default_factory=Costs)
    importo_max_eur: float = 500.0
    perdita_max_eur: float = 40.0
    salto_stress_pct: float = 0.15
    posizioni_max: int = 10
    segnali_max_per_lato: int = 3
    estensione_max_atr: float = 1.0
    giorni_blocco_conti: int = 10

    def side(self, side: str) -> SideParams:
        return self.long if side == LONG else self.short

    def size_eur(self, stop_pct: float) -> float:
        """Importo che, uscendo allo stop, perde al massimo perdita_max_eur."""

        if stop_pct <= 0:
            raise ValueError("La distanza dello stop deve essere positiva.")

        return min(self.importo_max_eur, self.perdita_max_eur / stop_pct)


def load_strategy(path: Path = FILE_STRATEGIA) -> Strategy:
    path = Path(path)

    if not path.exists():
        return Strategy()

    raw = json.loads(path.read_text(encoding="utf-8"))

    for key, cls in (("long", SideParams), ("short", SideParams), ("costi", Costs)):
        if key in raw:
            raw[key] = cls(**raw[key])

    return Strategy(**raw)


def save_strategy(strategy: Strategy, path: Path = FILE_STRATEGIA) -> None:
    Path(path).write_text(
        json.dumps(asdict(strategy), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
