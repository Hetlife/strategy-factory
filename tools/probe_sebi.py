import os, re, sys, time, logging
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0,"."); logging.disable(logging.CRITICAL)
os.environ["OMP_THREAD_LIMIT"]="1"
import buyback_paper as b
os.makedirs("out",exist_ok=True)
F=b.list_filings(); print(len(F))
jobs=[]
for fid,(u,c,l) in F.items():
    try: p=b.fetch(u).decode("utf8","replace")
    except OSError as e: print(e); continue
    jobs+=[(fid,c,l,x) for x in sorted(set(re.findall(r"https?://[^\"'= ]+\.pdf",p)))]
print(len(jobs),"pdfs")
def go(j):
    fid,c,l,u=j; t0=time.time()
    try: t=b.pdf_text(b.fetch(u),b.is_result_doc(u))
    except Exception as e: return j,None,f"{type(e).__name__} {e}"[:200],time.time()-t0
    open(f"out/{fid}__{u.split('/')[-1].replace('%20','-')}.txt","w").write(f"{c}|{l}|{u}\n{t}")
    return j,(b.read_result(t) if b.is_result_doc(u) else b.read_offer(t)),len(t),time.time()-t0
with ThreadPoolExecutor(4) as ex:
    for j,r,n,s in ex.map(go,jobs): print("RES",j[1],j[2],j[3].split("/")[-1],r,n,round(s),flush=True)
# poppler
