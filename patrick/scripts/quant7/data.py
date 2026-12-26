import io,zipfile,numpy as np,pandas as pd
from pathlib import Path
D=Path(__file__).parent/"data"
def french(z,start,daily=False):
    raw=zipfile.ZipFile(D/z).read(zipfile.ZipFile(D/z).namelist()[0]).decode("latin1").splitlines()
    i=next(k for k,l in enumerate(raw) if l.startswith(",") )
    j=i+1
    while j<len(raw) and raw[j][:6].strip().isdigit(): j+=1
    d=pd.read_csv(io.StringIO("\n".join(raw[i:j])),index_col=0)
    d.columns=[c.strip() for c in d.columns]
    d.index=pd.to_datetime(d.index.astype(str),format="%Y%m%d" if daily else "%Y%m")
    if not daily: d.index=d.index+pd.offsets.MonthEnd(0)
    d=d.replace([-99.99,-999],np.nan)/100
    return d[d.index>=start]
def universes():
    ff=french("F-F_Research_Data_Factors.zip","1926-07-01"); rf=ff["RF"]
    out={}
    for n,z in (("industries","10_Industry_Portfolios.zip"),("taille_valeur","25_Portfolios_5x5.zip")):
        R=french(z,"1963-07-01"); R["cash"]=rf; out[n]=R.dropna()
    p=pd.read_csv(D/"etf_daily.csv",index_col=0,parse_dates=True)
    m=p.resample("ME").last().pct_change(fill_method=None)
    m=m[m.index<="2026-10-31"]; m["cash"]=rf
    out["etf"]=m.dropna()
    return out
if __name__=="__main__":
    for k,v in universes().items(): print(k,v.shape,v.index[0],v.index[-1],(v.mean()*12).round(3).to_dict())
