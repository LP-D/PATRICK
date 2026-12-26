import yfinance as yf
t=["SPY","EFA","EEM","IEF","TLT","LQD","TIP","GLD","VNQ","DBC","SHY"]
d=yf.download(t,start="2003-01-01",end="2026-12-24",auto_adjust=True,progress=False)["Close"][t]
d.to_csv("etf_daily.csv"); print(d.apply(lambda s:s.first_valid_index()), d.tail(2))
