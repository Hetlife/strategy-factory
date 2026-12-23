"""Rehearsal: the real pipeline on SEBI's listed deals, as if started 2026-06-01."""
import sys
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0,".")
import buyback_paper as b
b.RULES["start"]="2026-06-01"
m=b.Yahoo(); deals={}
for fid,(u,c,l) in b.list_filings().items(): deals[fid]={"company":c,"url":u,"listed":l,"first_seen":l+"T03:00:00+00:00"}
def go(d):
    try: b.read_documents(d)
    except OSError as e: print(d["company"],e)
with ThreadPoolExecutor(3) as ex: list(ex.map(go,deals.values()))
for d in deals.values():
    if d.get("ids"): d["symbol"]=m.find_symbol(d["ids"])
    for u,f in d["docs"].items(): print("DOC",d["company"],u.split("/")[-1],f)
cal=m.calendar()
for i in range(1,len(cal)+1):            # one simulated daily run per session
    b.fix_buys(deals,cal[:i],m.price); b.fix_sales(deals,cal[:i],m.price,m.index)
for f,d in deals.items(): print("DEAL",f,{k:v for k,v in d.items() if k not in("docs","url")})
print("\n".join("RPT "+x for x in b.report(deals,"2026-12-23")[0].splitlines()))
# run 2
