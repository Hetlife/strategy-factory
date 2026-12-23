import os, re, sys
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0,".")
import buyback_paper as b
B="https://www.sebi.gov.in/sebi_data/commondocs/"
want=[("jyothy","pbpa"),("fdc","LOA"),("patel","PBPA"),("cyient","PBPA"),("wipro","LOF"),("transport","_PB_"),("gandhi","PBA"),("vrl","Limited_p"),("shardul","PBPA"),("rolex","Limited_p"),("wipro","PBPA")]
F=b.list_filings(); jobs=[]
for fid,(u,c,l) in F.items():
    ks=[k for n,k in want if n in u]
    if ks:
        p=b.fetch(u).decode("utf8","replace")
        jobs+=[x for x in sorted(set(re.findall(r"https?://[^\"'= ]+\.pdf",p))) if any(k in x for k in ks)]
def go(u):
    try: t=b.pdf_text(b.fetch(u))
    except Exception as e: return u,[repr(e)[:200]]
    t=re.sub(r"\s+"," ",t); out=[t[:200]]
    if re.search("PB|pb|post",u): pats=[r"small share"]
    elif "Wipro" in u: pats=[r"price of", r"back price"]
    else: pats=[r"clos(?:ing|es|ed) (?:date|on)", r"record date"]
    for p in pats:
        for m in list(re.finditer(p,t,re.I))[:9]: out.append(f"[{p}] "+t[max(0,m.start()-130):m.end()+330])
    return u,out
with ThreadPoolExecutor(3) as ex:
    for u,o in ex.map(go,jobs):
        print("DOC",u,flush=True)
        for x in o: print("SNP",x.replace("\n"," "),flush=True)
