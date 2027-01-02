# Financial Watchlist

Strumento Python per il monitoraggio e l'analisi tecnica di titoli azionari, con recupero dei dati di mercato, calcolo degli indicatori, valutazione dei segnali e generazione di report.

Il progetto nasce dal refactoring di uno script Python personale, con l'obiettivo di trasformarlo in un'applicazione modulare, manutenibile e verificabile attraverso test automatici.

## Funzionalità

- Gestione di una watchlist di titoli azionari tramite file CSV.
- Recupero dei dati storici di mercato tramite Yahoo Finance.
- Calcolo degli indicatori tecnici:
  - Simple Moving Average (SMA 20, 50 e 200).
  - Relative Strength Index (RSI 14).
  - Moving Average Convergence Divergence (MACD).
  - Average True Range (ATR 14).
- Valutazione tecnica basata su sette condizioni.
- Classificazione del quadro tecnico e produzione di una motivazione.
- Generazione di un report CSV consultabile anche con Excel.
- Gestione degli errori per singolo titolo, senza interrompere l'intera elaborazione.
- Test automatici con pytest.

## Architettura

Il codice è organizzato in moduli indipendenti all'interno della cartella `src`.

```text
src/
└── financial_watchlist/
    ├── __init__.py
    ├── config.py
    ├── data_provider.py
    ├── indicators.py
    ├── signals.py
    ├── analyzer.py
    ├── watchlist.py
    ├── report.py
    ├── api.py
    └── telegram_bot.py

tests/
├── test_analyzer.py
├── test_api.py
├── test_indicators.py
├── test_report.py
├── test_signals.py
├── test_telegram_bot.py
└── test_watchlist.py
```

### Principali moduli

| Modulo | Responsabilità |
|---|---|
| `config.py` | Parametri e percorsi del progetto |
| `data_provider.py` | Recupero dei dati di mercato |
| `indicators.py` | Calcolo degli indicatori tecnici |
| `signals.py` | Valutazione delle condizioni di acquisto |
| `analyzer.py` | Coordinamento dell'analisi del singolo titolo |
| `watchlist.py` | Lettura, aggiornamento e salvataggio della watchlist |
| `report.py` | Elaborazione della watchlist e generazione del report |
| `api.py` | API REST (FastAPI) |
| `telegram_bot.py` | Bot Telegram per usare la watchlist dal telefono |

## Logica di valutazione

La valutazione tecnica utilizza sette condizioni:

1. Prezzo superiore alla SMA 20.
2. Prezzo superiore alla SMA 50.
3. SMA 50 superiore alla SMA 200.
4. Prezzo superiore alla SMA 200.
5. MACD superiore alla linea Signal.
6. RSI compreso tra 45 e 68.
7. RSI in miglioramento rispetto alla seduta precedente.

Il punteggio risultante varia da 0 a 7.

Le classificazioni prodotte sono:

- `POSSIBILE ACQUISTO - CONFERMARE`
- `ATTENDERE CONFERMA`
- `DEBOLE - NON ANTICIPARE`
- `NESSUN INGRESSO - MONITORARE`
- `DATI INSUFFICIENTI`

La valutazione è basata su condizioni tecniche e non costituisce una raccomandazione finanziaria.

## Requisiti

- Python 3.12 o superiore.
- Connessione Internet per il recupero dei dati di mercato.
- Dipendenze elencate in `requirements.txt`.

## Installazione

Clonare il repository:

```bash
git clone <repository-url>
cd python-financial-watchlist
```

Creare e attivare un ambiente virtuale.

Windows PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

Installare le dipendenze:

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Configurare il percorso dei moduli:

```powershell
$env:PYTHONPATH = "$PWD\src"
```

## Configurazione della watchlist

Modificare il file:

`data/watchlist.csv`

Esempio:

```csv
Ticker,Nome
ENEL.MI,Enel
ISP.MI,Intesa Sanpaolo
ENI.MI,Eni
```

I ticker devono essere compatibili con Yahoo Finance.

## Esecuzione

Dalla cartella principale del progetto:

```powershell
python main.py
```

Il programma analizza i titoli presenti nella watchlist e genera il report:

`data/valutazione_titoli.csv`

Il report contiene prezzi, indicatori tecnici, punteggi, giudizi e motivazioni.

## Test automatici

Per eseguire l'intera suite:

```powershell
python -m pytest -v
```

Il progetto dispone attualmente di **181 test automatici**, relativi a indicatori, segnali, analisi, watchlist, generazione dei report, API, bot Telegram e motore long e short.

## Continuous Integration

Il progetto utilizza GitHub Actions per eseguire automaticamente i test a ogni push e pull request.

Il workflow è definito in:

`.github/workflows/tests.yml`

## Bot Telegram

Il bot permette di usare la watchlist dal telefono: report, analisi del singolo titolo e gestione della lista, più un riepilogo automatico nei giorni feriali.

### Configurazione

1. Su Telegram apri **@BotFather**, invia `/newbot` e segui le istruzioni: alla fine ricevi il token del bot.
2. Copia `.env.example` in `.env` e inserisci il token in `TELEGRAM_BOT_TOKEN`.
3. Installa le dipendenze (già incluse in `requirements.txt`, oppure `pip install -e ".[bot]"`).
4. Avvia il bot:

   ```powershell
   python bot.py
   ```

5. Scrivi `/start` al bot: ti risponde con il tuo chat id. Inseriscilo in `TELEGRAM_CHAT_ID` nel file `.env` e riavvia il bot.

Da quel momento il bot risponde solo alle chat indicate in `TELEGRAM_CHAT_ID` e ignora tutte le altre.

### Comandi

| Comando | Funzione |
|---|---|
| `/report` | Analizza tutta la watchlist, ordinata per score |
| `/analizza ENI.MI` | Scheda del titolo con indicatori e le 7 condizioni |
| `/lista` | Titoli presenti nella watchlist |
| `/aggiungi ENI.MI Eni` | Aggiunge un titolo, dopo averlo verificato su Yahoo Finance (il nome è facoltativo) |
| `/rimuovi ENI.MI` | Rimuove un titolo |
| `/segnali` | Segnali long e short dell'ultima seduta |
| `/portafoglio` | Portafoglio simulato |
| `/regole` | Stato delle regole long e short |
| `/posizioni` | Le tue posizioni e gli avvisi di prezzo |
| `/posizione Eni 50 14,20` | Inserisce una posizione: quantità e prezzo medio in euro |
| `/uscita Eni 13,10` | Cambia il livello d'uscita |
| `/chiudi Eni` | Toglie una posizione |
| *file CSV* | Aggiorna le posizioni dall'esportazione delle operazioni di Trade Republic |
| `/avvisa Nvidia sotto 120` | Avviso di prezzo, `sotto` o `sopra` |
| `/togli Nvidia` | Toglie l'avviso |
| `/agenda` | Borse chiuse e dati importanti dei prossimi 7 giorni |
| `/aiuto` | Elenco dei comandi |

Scrivere solo il ticker (es. `ENI.MI`) equivale a `/analizza`.

### Riepilogo automatico

Con il bot attivo, dal lunedì al venerdì all'orario di `TELEGRAM_REPORT_TIME` (default 18:00, dopo la chiusura di Borsa Italiana) arriva il riepilogo della watchlist. Nei giorni di borsa chiusa non viene inviato. Per disattivarlo: `TELEGRAM_REPORT_TIME=off`.

### Dove farlo girare

- **PC o computer Linux sempre acceso**: `python bot.py`. Gli avvisi di prezzo e i livelli d'uscita vengono controllati ogni quarto d'ora. Il bot contatta Telegram in uscita, quindi non serve aprire porte sul router e funziona da qualsiasi posto. Per Linux c'è un servizio systemd di esempio in `deploy/financial-watchlist-bot.service`.
- **Senza computer acceso**: il workflow `.github/workflows/telegram-report.yml` esegue `python bot.py --invia-segnali` su GitHub Actions dopo ogni giorno di borsa; con "Run workflow" il messaggio arriva subito. Basta aggiungere i secret `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID` al repository. I messaggi scritti al bot li gestisce `.github/workflows/telegram-ascolto.yml` con `python bot.py --ascolta`: passa ogni mezz'ora nei giorni feriali, quindi le risposte non sono immediate. La watchlist è quella del file `data/watchlist.csv` nel repository. GitHub può avviare i workflow pianificati con ore di ritardo: dalle 22 alle 8 i messaggi arrivano senza suoneria.

## Posizioni personali e agenda

- Il resoconto quotidiano si apre con le posizioni, gli avvisi di prezzo e l'agenda dei prossimi 7 giorni.
- **Privacy**: posizioni e avvisi non entrano mai nel repository. Il bot li scrive in un messaggio fissato nella chat privata e li rilegge da lì; nei log non compaiono titoli né importi. Se fissi un altro messaggio che copre quello dei dati, il bot avvisa e si ferma senza riscrivere nulla: basta toglierlo dai fissati.
- **Trade Republic**: inviando al bot il CSV delle operazioni (app, estratti conto) le posizioni si aggiornano da sole, con il prezzo medio ponderato senza commissioni. Serve l'esportazione dal primo giorno. I livelli d'uscita già scelti restano, le posizioni di altri broker non vengono toccate e il bot cancella il file dalla chat, perché contiene IBAN e nomi. Le obbligazioni non sono seguite: Yahoo Finance non ne ha i prezzi.
- Se non indichi un livello d'uscita, il bot ne propone uno a 3 ATR dal prezzo attuale. È indicativo e non è stato provato sullo storico. Il bot avvisa e non vende.
- Le date in `data/agenda.csv` vengono dai calendari ufficiali 2027 di NYSE, Borsa Italiana, Federal Reserve, BCE e Bureau of Labor Statistics. A fine anno vanno aggiornate: il bot lo ricorda.
- Il portafoglio simulato mostra quanto avrebbero reso gli stessi soldi nell'S&P 500 negli stessi giorni, senza costi.

## Segnali long e short

Il pacchetto `financial_watchlist.longshort` controlla 541 titoli (FTSE MIB, S&P 500 e Abercrombie & Fitch, in `data/universo.csv`), dà a ognuno il voto tecnico da 0 a 7, cerca i segnali e li segue in un **portafoglio simulato**. Non invia ordini a nessun broker.

| Lato | Condizioni di ingresso |
|---|---|
| Long | Indice sopra SMA50 e SMA50 sopra SMA200; prezzo > SMA50 > SMA200; più forte dell'indice in 63 sedute; non oltre 1 ATR sopra la SMA20 |
| Short | Indice sotto SMA50 e SMA50 sotto SMA200; prezzo < SMA50 < SMA200; più debole dell'indice in 63 sedute; non oltre 1 ATR sotto la SMA20 |

- Indice e medie devono distare almeno lo 0,5% tra loro; altrimenti il mercato è GIALLO e non partono segnali.
- L'ingresso simulato avviene all'apertura successiva. Se il prezzo salta oltre lo stop, l'uscita è al prezzo di apertura e non a quello di stop.
- I titoli con una trimestrale entro 10 giorni vengono scartati, come quelli con un evento in `data/eventi.csv` (per esempio gli aggiornamenti sulle vendite natalizie di gennaio).
- Importi, perdita massima, costi e interruttori sono in `data/strategia.json`. I costi sono ipotesi: vanno adattati al proprio broker.
- Lo stato del portafoglio è in `data/portafoglio_simulato.json`, aggiornato dal workflow.

### Prova sullo storico

`python -m financial_watchlist.longshort.backtest` sceglie stop e durata sui dati fino al 2016 e misura la scelta, una volta sola, su quelli dal 2017. Un lato passa ad `attivo` solo se dopo i costi guadagna, si distingue dal caso e fa meglio di ingressi senza criterio sugli stessi titoli.

Esito del 30/12/2026 su 541 titoli, per operazione da 500 EUR nel periodo di verifica:

| | Operazioni | Lordo | Netto | Ingressi senza criterio (netto) | Esito |
|---|---|---|---|---|---|
| Long | 9.945 | +2,34% | +0,79% | +1,30% | non superato |
| Short | 1.868 | −9,04% | −11,38% | −4,68% | non superato |

Nemmeno il voto tecnico prevede l'andamento: dal 2017 i titoli da 7/7 hanno reso +1,13% nelle 20 sedute successive, 0,02 punti meno della media di tutti i titoli.

Entrambi i lati restano quindi in sola simulazione. Riprovare molte varianti finché una supera la verifica non sarebbe una conferma: con abbastanza tentativi qualcuna passa per caso.

## Tecnologie utilizzate

- Python
- pandas
- NumPy
- yfinance
- FastAPI
- python-telegram-bot
- pytest
- Git e GitHub
- GitHub Actions

## Limiti e sviluppi futuri

Il progetto è in evoluzione. Le funzionalità attuali sono focalizzate sull'analisi tecnica e sul monitoraggio di una watchlist.

Possibili sviluppi:

- Miglioramento della gestione e validazione dei dati.
- Estensione delle funzionalità di analisi.
- Introduzione di un'interfaccia API.
- Visualizzazione grafica dei risultati.
- Miglioramento della documentazione e della copertura dei test.

## Disclaimer

Questo software è un progetto personale a scopo didattico e sperimentale.

I dati forniti da Yahoo Finance possono essere soggetti a ritardi, limitazioni o variazioni di disponibilità. Le valutazioni generate si basano su regole tecniche e non garantiscono risultati futuri.

Il software non costituisce consulenza finanziaria né un sistema automatico di esecuzione degli ordini.
