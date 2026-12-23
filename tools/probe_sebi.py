import io, re, sys, urllib.request
from pypdf import PdfReader
UA={"User-Agent":"strategy-factory-research/1.0"}
def get(u):
    try:
        r=urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=30); b=r.read(); print("OK",r.status,len(b),r.headers.get("content-type"),u); return b
    except Exception as e: print("FAIL",e,u); return b""
L="https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=3&ssid=22&smid=17"
get("https://www.sebi.gov.in/robots.txt") and print(get("https://www.sebi.gov.in/robots.txt")[:600])
h=get(L).decode("utf8","replace")
rows=re.findall(r"<tr[^>]*>\s*<td>(.*?)</td>\s*<td>(.*?)</td>",h,re.S)
for d,t in rows[:25]: print(d.strip(),"|",re.sub(r"\s+"," ",t)[:260])
if not rows: i=h.find("Limited"); print(h[i-1500:i+500])
links=re.findall(r'href=["\'](https?://www.sebi.gov.in/filings/buybacks/[^"\']+)',h)
pick=[l for l in links if any(k in l for k in("zee","bajaj-auto","alldigi","jyothy","genus"))][:4] or links[:3]
for l in pick:
    p=get(l).decode("utf8","replace")
    pdfs=sorted(set(re.findall(r'[^"\'= ]+\.pdf',p))); print("PDFS",pdfs)
    for u in pdfs[:4]:
        u=re.sub(r"^.*?file=","",u); u=u if u.startswith("http") else "https://www.sebi.gov.in"+("/" if not u.startswith("/") else "")+u
        b=get(u)
        if b[:4]!=b"%PDF": continue
        rd=PdfReader(io.BytesIO(b)); t=" ".join((x.extract_text() or "") for x in rd.pages); t=re.sub(r"\s+"," ",t)
        print("PAGES",len(rd.pages),"CHARS",len(t),t[:300])
        for k in("Record Date","per Equity Share","Closing Date","Buyback Closes","ISIN","NSE","Response","Acceptance"):
            for m in list(re.finditer(k,t))[:3]: print("   ",k,"::",t[max(0,m.start()-120):m.end()+160])
