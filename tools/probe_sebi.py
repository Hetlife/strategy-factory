import io, os, re, subprocess, tempfile, time, json, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pypdf import PdfReader
import logging; logging.disable(logging.CRITICAL)
UA={"User-Agent":"strategy-factory-research/1.0"}
def get(u):
    for i in range(3):
        try: return urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=40).read()
        except Exception as e: err=e; time.sleep(3)
    print("FAIL",err,u); return b""
L="https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=3&ssid=22&smid=17"
h=get(L).decode("utf8","replace")
links=list(dict.fromkeys(re.findall(r'href=["\'](https?://www.sebi.gov.in/filings/buybacks/[^"\']+)',h)))
print(len(links))
os.makedirs("out",exist_ok=True)
def good(t): return len(re.findall(r"\b(?:the|of|shares|equity)\b",t,re.I))
def one(l):
    p=get(l).decode("utf8","replace"); r=[]
    for u in sorted(set(re.findall(r'https?://[^"\'= ]+\.pdf',p))):
        b=get(u); 
        if b[:4]!=b"%PDF": r.append((u,"NOTPDF")); continue
        rd=PdfReader(io.BytesIO(b)); t="\n".join((x.extract_text() or "") for x in rd.pages); n=len(rd.pages); how="text"
        if good(t)<20*min(n,3):
            how="ocr"
            with tempfile.TemporaryDirectory() as d:
                open(d+"/a.pdf","wb").write(b)
                subprocess.run(["pdftoppm","-r","200","-gray","-l","6",d+"/a.pdf",d+"/p"],timeout=200)
                t="\n".join(subprocess.run(["tesseract",d+"/"+f,"-","--psm","3"],capture_output=True,text=True,timeout=200,env={**os.environ,"OMP_THREAD_LIMIT":"1"}).stdout for f in sorted(os.listdir(d)) if f.startswith("p"))
        fn=l.split("/")[-1][:-5]+"__"+u.split("/")[-1][:-4].replace("%20","-")+"."+how+".txt"
        open("out/"+fn,"w").write(u+"\n"+t); r.append((fn,n,good(t)))
    return l,r
with ThreadPoolExecutor(3) as ex:
    for l,r in ex.map(one,links): print(l.split("/")[-1],r)
