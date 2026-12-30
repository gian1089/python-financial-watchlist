import warnings; warnings.filterwarnings("ignore")
from datetime import datetime, timezone, timedelta
import pandas as pd, yfinance as yf
from financial_watchlist.longshort.market import *
from financial_watchlist.longshort.strategy import *
now=datetime.now(timezone.utc); u=load_universe(); start=(now.date()-timedelta(days=500)).isoformat()
def show(tag,s):
    s=s.dropna(); a,b=s.rolling(50).mean(),s.rolling(200).mean(); r=market_regime(s)
    print("##",tag,len(s)); print(pd.DataFrame({"idx":s,"sma50":a,"sma200":b,"reg":r}).tail(6).round(2).to_string())
for t in ("^GSPC","FTSEMIB.MI","SPY"):
    d=yf.download(t,start=start,auto_adjust=True,progress=False)["Close"].iloc[:,0]; show("solo "+t,d)
    print("sedute mancanti/NaN:",d.isna().sum(), "ultimi:",d.tail(3).to_dict())
for code in ("IT","US"):
    p=fetch_prices(u,code,now,start=start); show("bot "+code,p.index)
    f=compute_features(p); print(code,p.close.shape, REGIME_NOMI[int(f.regime.iloc[-1])])
    for side in ("long","short"):
        e=entry_signals(p,f,side,1.0); print(side,"ultime 4 sedute:",e.sum(axis=1).tail(4).to_dict())
        old=[c for c in e.columns if c in {"NVDA","INTC","LRCX","AMAT","NOW","LMT","PG","SO"}]; print(e[old].tail(3).to_string())
    c=[x for x in ("NVDA","INTC","SNDK","LMT","PG") if x in p.close]; print(p.close[c].tail(5).round(2).to_string())
