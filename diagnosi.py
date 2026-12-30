"""Ricerca per ISIN su Yahoo Finance, con titoli di esempio."""
from financial_watchlist import personal
from financial_watchlist import trade_republic as tr
import yfinance as yf

ESEMPI = {
    "US0378331005": "Apple", "US5949181045": "Microsoft", "US5801351017": "McDonald's",
    "US0846707026": "Berkshire Hathaway B", "US02079K3059": "Alphabet A",
    "IE00B4L5Y983": "iShares Core MSCI World", "IE00BK5BQT80": "Vanguard All-World Acc",
    "IE00BKM4GZ66": "iShares Core EM IMI", "IE00BFMXXD54": "Vanguard S&P 500 Acc",
    "IE00B53SZB19": "iShares Nasdaq 100", "IE00B1XNHC34": "iShares Clean Energy",
    "NL0010273215": "ASML", "DE0007164600": "SAP", "IT0003132476": "Eni",
}
for isin, nome in ESEMPI.items():
    try:
        trovati = [q.get("symbol") for q in yf.Search(isin, max_results=8, news_count=0).quotes]
    except Exception as e:
        trovati = type(e).__name__
    t = tr.find_ticker(isin)
    q = personal.fetch_quotes([t]).get(t) if t else None
    print(f"{nome} | {isin} | {trovati} | scelto {t} | {round(q.prezzo, 2) if q else None} EUR | {q.seduta if q else ''}", flush=True)
