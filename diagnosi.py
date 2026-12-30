from datetime import date
from financial_watchlist import personal as ps
import yfinance as yf
ts=["ENI.MI","NVDA","ANF","ADS.DE","NESN.SW","SHEL.L","INESISTENTE1"]
q=ps.fetch_quotes(ts)
print("EURUSD",yf.Ticker("EURUSD=X").fast_info["last_price"])
for t in ts: print(t,q.get(t), yf.Ticker(t).fast_info["last_price"] if t in q else None)
print(ps.fetch_notes(ts[:4],date.today()))
