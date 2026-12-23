"""Paper test: tender every small-shareholder buyback, no real money.

Authorised by Het 2026-12-23 ("Start the paper test"). Rules and the reasons
for them: docs/research/Q8_buyback_paper_test.md. RULES below is frozen: a
changed rule is a new test with a new start date, never an edit to this one.

Run daily by .github/workflows/buyback_paper.yml. Reads SEBI's public tender
offer filings and Yahoo closes, writes only factory_state/buybacks/:
  deals.json         one record per filing: facts read, buy and sale once fixed
  manual_facts.json  facts typed in by hand from a filing the parser could not
                     read; each entry needs a "source" URL. Never outcomes.
  REPORT.md          the result so far, rebuilt from deals.json every run

USAGE: python buyback_paper.py update
"""
import datetime as dt
import http.client
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

from factory import (DP_CHARGE_PER_SCRIP, VARIABLE_COST_PER_SIDE,
                     kill_switch_active)

RULES = {
    "start": "2026-12-24",          # first buy day that counts
    "position_rupees": 50_000,
    "max_open": 4,
    "sell_sessions_after_close": 5,
    "decide_after_deals": 25,
    "tax_rate": 0.20,               # short-term capital gains
    "hurdle_annual": 0.067,         # large arbitrage funds, 1y to Dec 2026
    # Acceptance guess, fitted on 29 deals of 2026 and frozen before the first
    # live one: 100 * exp(-0.0592 * premium % over the buy price).
    "acceptance_guess_slope": 0.0592,
}
DIR = os.path.join("factory_state", "buybacks")
LISTING = ("https://www.sebi.gov.in/sebiweb/home/HomeAction.do"
           "?doListing=yes&sid=3&ssid=22&smid=17")
AGENT = {"User-Agent": "strategy-factory-research/1.0"}
FACTS = ("symbol", "offer_price", "record_date", "close_date", "acceptance")
LETTER_WAIT_DAYS = 7    # past the record date, then the announcement alone will do
STALE_DAYS = 45     # a fact still missing this long after first sight is flagged
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


# ---------------- the test itself: no network, no clock ----------------
def session_before(calendar, day):
    earlier = [d for d in calendar if d < day]
    return earlier[-1] if earlier else None


def session_after(calendar, day, n):
    later = [d for d in calendar if d > day]
    return later[n - 1] if len(later) >= n else None


def seen_in_time(deal, buy_date):
    """Could someone still have bought? Found before 15:00 IST on the buy day."""
    seen = dt.datetime.fromisoformat(deal["first_seen"]).astimezone(IST)
    cutoff = dt.datetime.fromisoformat(buy_date).replace(hour=15, tzinfo=IST)
    return seen < cutoff


def fix_buys(deals, calendar, price):
    """Freeze the buy of every deal whose last eligible day has passed.

    calendar: sorted ISO dates of completed market sessions.
    price(symbol, date): close, or None when it is not available.
    Buys are fixed in date order so that the four slots are handed out the same
    way whatever order the filings were read in. Once "status" is set it stays.
    """
    due = []
    for fid, d in deals.items():
        if d.get("status") or not (d.get("record_date") and d.get("offer_price")):
            continue
        if not calendar or calendar[-1] < d["record_date"]:
            continue
        # Scanned announcements can misread a date and the letter corrects it.
        # Waiting costs nothing: the buy is booked at that day's close anyway.
        waited = (dt.date.fromisoformat(calendar[-1])
                  - dt.date.fromisoformat(d["record_date"])).days
        if waited < LETTER_WAIT_DAYS and not any(
                f.get("kind") == "letter" for f in d.get("docs", {}).values()):
            continue
        due.append((session_before(calendar, d["record_date"]), fid))
    for buy_date, fid in sorted(due, key=lambda x: (x[0] or "", x[1])):
        d = deals[fid]
        if buy_date is None or buy_date < RULES["start"]:
            d["status"] = "before_start"
            continue
        if d.get("excluded"):
            d["status"] = "excluded"
            continue
        if not seen_in_time(d, buy_date):
            d.update(status="seen_too_late", buy_date=buy_date)
            continue
        close = price(d["symbol"], buy_date) if d.get("symbol") else None
        if close is None:
            continue                    # retried daily, flagged when stale
        if not d["offer_price"] / 3 < close < d["offer_price"] * 1.3:
            d["price_mismatch"] = close     # wrong share or misread price: a person decides
            continue
        d.pop("price_mismatch", None)
        shares = int(RULES["position_rupees"] // close)
        premium = (d["offer_price"] / close - 1) * 100
        d.update(buy_date=buy_date, buy_price=close, shares=shares,
                 premium_pct=round(premium, 2),
                 acceptance_guess=round(guess_acceptance(premium), 1))
        open_now = [o for o in deals.values() if o.get("status") == "taken"
                    and o["buy_date"] <= buy_date
                    and not (o.get("sell_date") and o["sell_date"] < buy_date)]
        if shares < 1:
            d["status"] = "excluded"
            d["excluded"] = "one share costs more than the position"
        elif len(open_now) >= RULES["max_open"]:
            d["status"] = "no_free_slot"
        else:
            d["status"] = "taken"


def guess_acceptance(premium_pct):
    return min(100.0, 100 * math.exp(-RULES["acceptance_guess_slope"] * premium_pct))


def fix_sales(deals, calendar, price, index_price):
    """Freeze the sale and the result once the unaccepted shares are back."""
    for d in deals.values():
        if d.get("status") not in ("taken", "no_free_slot") or d.get("result"):
            continue
        if d.get("split") or not d.get("close_date"):
            continue
        day = session_after(calendar, d["close_date"],
                            RULES["sell_sessions_after_close"])
        if day is None:
            continue
        d["sell_date"] = day            # frees the slot even before acceptance is known
        close = d.get("sell_price") or price(d["symbol"], day)
        if close is None:
            continue
        d["sell_price"] = close
        if d.get("acceptance") is None:
            continue
        i0, i1 = index_price(d["buy_date"]), index_price(day)
        if i0 and i1:
            d["result"] = outcome(d, i1 / i0 - 1)


def outcome(d, index_return):
    """Rupee result of one deal after costs, and after tax as if on its own."""
    accepted = int(d["shares"] * d["acceptance"] / 100)     # whole shares only
    returned = d["shares"] - accepted
    cost_in = d["shares"] * d["buy_price"]
    money_out = accepted * d["offer_price"] + returned * d["sell_price"]
    charges = (VARIABLE_COST_PER_SIDE * (cost_in + money_out)
               + DP_CHARGE_PER_SCRIP * ((accepted > 0) + (returned > 0)))
    profit = money_out - cost_in - charges
    days = (dt.date.fromisoformat(d["sell_date"])
            - dt.date.fromisoformat(d["buy_date"])).days
    keep = 1 - RULES["tax_rate"]
    return {
        "accepted": accepted, "returned": returned,
        "invested": round(cost_in, 2), "charges": round(charges, 2),
        "profit": round(profit, 2),
        "net_pct": round(profit / cost_in * 100, 3),
        # losses offset gains inside a year, so tax is applied to both signs
        "net_after_tax_pct": round(profit / cost_in * 100 * keep, 3),
        "nifty_after_tax_pct": round(index_return * 100 * keep, 3),
        "fund_after_tax_pct": round(RULES["hurdle_annual"] * days / 365 * 100 * keep, 3),
    }


def summary(deals):
    """The verdict uses the first 25 deals by buy day, so waiting for a better
    moment to look cannot change it."""
    taken = sorted((d for d in deals.values() if d.get("status") == "taken"),
                   key=lambda d: d["buy_date"])[:RULES["decide_after_deals"]]
    done = [d for d in taken if d.get("result")]
    out = {"finished": len(done)}
    if done:
        mean = lambda k: sum(d["result"][k] for d in done) / len(done)
        out.update(
            wins=sum(d["result"]["profit"] > 0 for d in done),
            profit=sum(d["result"]["profit"] for d in done),
            net=mean("net_after_tax_pct"), nifty=mean("nifty_after_tax_pct"),
            fund=mean("fund_after_tax_pct"),
            guess_error=sum(abs(d["acceptance_guess"] - d["acceptance"])
                            for d in done) / len(done))
    if len(done) < RULES["decide_after_deals"]:
        out["verdict"] = "TOO EARLY"
    else:
        out["verdict"] = ("CONTINUE" if out["net"] > max(out["nifty"], out["fund"])
                          else "STOP")
    return out


# ---------------- reading SEBI's filings ----------------
MONTHS = ("january february march april may june july august september october "
          "november december").split()
DATE = (r"(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day\s*,?\s*)?"
        r"((?:%s)\s+\d{1,2}\s*,?\s*20\d\d|\d{1,2}(?:st|nd|rd|th)?\s+(?:%s)\s*,?\s*20\d\d)"
        % ("|".join(MONTHS), "|".join(MONTHS)))
MONEY = r"(?:₹|`|rs\.?|inr)\s*([\d,]+(?:\.\d+)?)"


def to_iso(text):
    month = next(m for m in MONTHS if m in text.lower())
    year = re.search(r"20\d\d", text).group()
    day = re.search(r"\b(\d{1,2})(?!\d)", text).group(1)
    try:
        return dt.date(int(year), MONTHS.index(month) + 1, int(day)).isoformat()
    except ValueError:
        return None


def most_common(values):
    """The value a clear majority of mentions agree on, else None: a wrong fact
    is worse than a missing one."""
    values = [v for v in values if v]
    if not values:
        return None
    best = max(set(values), key=values.count)
    return best if values.count(best) * 2 > len(values) else None


def number(text):
    return float(text.replace(",", ""))


def find_all(patterns, text):
    return [m for p in patterns for m in re.findall(p, text, re.I)]


def read_offer(text):
    """Facts from a public announcement or letter of offer."""
    # Later pages repeat old buybacks' prices and blank forms, so stop early.
    t = re.sub(r"\s+", " ", text)[:60_000]
    out = {}
    out["record_date"] = most_common([to_iso(x) for x in find_all([
        r"record date[\"”']?\)?\s*,?\s*(?:being|is|as|i\.?\s?e\.?|:|-)?\s*,?\s*" + DATE,
        DATE + r"\s*,?\s*(?:as|being|is|\()?\s*(?:the|as the)?\s*[\"“']?record date",
    ], t)])
    out["close_date"] = most_common([to_iso(x) for x in find_all([
        r"buy\s?-?\s?back (?:window )?clos(?:ing date|es on|es)\W{0,3}"
        r"(?:i\.?\s?e\.?|is|was|:)?\s*,?\s*" + DATE,
        r"clos(?:ed|es|ing) (?:on|of (?:the )?buy\s?-?\s?back)\s*" + DATE,
    ], t)])
    out["offer_price"] = most_common([number(x) for x in find_all([
        r"price of\s*" + MONEY + r"[^.;]{0,90}?per\s+(?:fully paid[- ]up\s+)?equity share",
        r"buy\s?-?\s?back (?:offer )?price\W{0,4}(?:i\.?\s?e\.?|of|is|at)\s*,?\s*" + MONEY,
    ], t)])
    symbol = most_common(re.findall(
        r"(?i:symbol)\s*(?i:is|:|-|of)?\s*[\"“'‘(]*([A-Z][A-Z0-9&\-]{2,})\b", t))
    code = most_common(find_all([r"scrip code\s*(?:is|:|-|no\.?)?\s*[\"“'‘(]*(5\d{5})"], t))
    isin = most_common(re.findall(r"\bINE[0-9A-Z]{8}\d\b", t))
    out["ids"] = {k: v for k, v in (("nse", symbol), ("bse", code), ("isin", isin)) if v}
    out["sme"] = bool(re.search(r"nse emerge|sme platform|emerge platform", t, re.I))
    return out


def read_result(text):
    """Small-holder acceptance % from the post-buyback announcement, or None.

    The table has a small, a general and a total row, but PDF text can come out
    in any order. So look for shares reserved (a + b = c) and shares tendered
    (x + y = z) whose ratios match the printed response figures. A misread
    digit breaks a sum and gives None instead of a wrong number.
    """
    t = re.sub(r"\s+", " ", text)
    for mention in re.finditer(r"small shareholders?", t, re.I):
        window = t[max(0, mention.start() - 300):mention.end() + 900]
        found = re.findall(r"\d[\d,]*(?:\.\d+)?", window)
        responses = {number(x) for x in found if "." in x}
        counts = [n for n in (number(x) for x in found if "." not in x) if n >= 100][:60]
        sums = [(a, b, a + b) for i, a in enumerate(counts) for b in counts[i + 1:]
                if a + b in counts]
        for reserved in sums:
            for tendered in sums:
                if reserved == tendered:
                    continue
                ratios = [x / r for x, r in zip(tendered, reserved)]
                match = max(sum(any(abs(q * scale - p) <= 0.0101 for p in responses)
                                for q in ratios) for scale in (1, 100))
                if match >= 2:
                    small, general, total = tendered
                    # shares one group leaves unused go to the other group
                    room = max(reserved[0], reserved[2] - general)
                    return round(min(1.0, room / small) * 100, 2)
    return None


def same_company(name, listed_name):
    """Yahoo cuts long names short, so a long enough beginning also counts."""
    a, b = (re.sub(r"[^a-z0-9]", "", re.sub(r"\b(limited|ltd)\b", "", x.lower()))
            for x in (name, listed_name or ""))
    return bool(b) and (a == b or (len(b) >= 10 and a.startswith(b)))


# ---------------- network ----------------
def fetch(url):
    """SEBI's server often drops large files half way, hence the retries."""
    for attempt in range(6):
        try:
            req = urllib.request.Request(url, headers=AGENT)
            return urllib.request.urlopen(req, timeout=40).read()
        except (OSError, http.client.HTTPException) as e:
            error = e
            time.sleep(2 * (attempt + 1))
    raise OSError(f"{url}: {error}")


def readable(text, pages):
    """Newspaper PDFs often carry fonts that extract as garbage."""
    return len(re.findall(r"\b(?:the|of|shares|equity)\b", text, re.I)) >= 20 * min(pages, 3)


def pdf_text(data):
    """Embedded text where it is usable, else OCR of the first three pages,
    which hold the dates, the price and (in a result notice) the table."""
    with tempfile.TemporaryDirectory() as tmp:
        pdf = os.path.join(tmp, "in.pdf")
        with open(pdf, "wb") as fh:
            fh.write(data)
        text = subprocess.run(["pdftotext", pdf, "-"], check=True, timeout=120,
                              capture_output=True).stdout.decode("utf8", "replace")
        if readable(text, text.count("\f")):
            return text
        subprocess.run(["pdftoppm", "-r", "200", "-gray", "-l", "3", pdf,
                        os.path.join(tmp, "p")], check=True, timeout=180)
        pages = sorted(f for f in os.listdir(tmp) if f.startswith("p"))
        return "\n".join(subprocess.run(
            ["tesseract", os.path.join(tmp, f), "-"], check=True, timeout=400,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},    # faster than its default
            capture_output=True).stdout.decode("utf8", "replace") for f in pages)


def list_filings():
    """{filing id: (url, company, listed date)} for SEBI's newest 25 filings."""
    html = fetch(LISTING).decode("utf8", "replace")
    rows = re.findall(r"<td>\s*(\w{3} \d\d, 20\d\d)\s*</td>\s*<td>\s*<a href=[\"']"
                      r"(https?://www\.sebi\.gov\.in/filings/buybacks/[^\"']+_(\d+)\.html)"
                      r"[\"'][^>]*title=[\"']([^\"']+)", html)
    if not rows:
        raise RuntimeError("SEBI's buyback list came back empty or changed its layout")
    return {fid: (url, title.strip(),
                  dt.datetime.strptime(day, "%b %d, %Y").date().isoformat())
            for day, url, fid, title in rows}


def doc_kind(url, text):
    """"result", "letter" or "announcement". SEBI's file names are irregular
    (PBPA, PBA, PB, LOF, LOA, LOL), so the opening words count too."""
    name = urllib.parse.unquote(url.rsplit("/", 1)[-1])
    opening = re.sub(r"\s+", " ", text[:3000])
    if (re.search(r"[ _-](pbpa|pba|pb|post)(_p)?\.pdf$", name, re.I)
            or re.search(r"post[- ]*(offer |buy[- ]?back )+(offer )?public", opening, re.I)):
        return "result"
    if (re.search(r"[ _-]lo[a-z]?(_p)?\.pdf$|letter", name, re.I)
            or re.match(r"\W*\d*\W*letter of offer", opening, re.I)):
        return "letter"
    return "announcement"


def read_document(url, text):
    kind = doc_kind(url, text)
    facts = {"acceptance": read_result(text)} if kind == "result" else read_offer(text)
    return {"kind": kind, **facts}


def read_documents(deal):
    """Fetch PDFs not read yet and merge what they say into the deal."""
    docs = deal.setdefault("docs", {})
    page = fetch(deal["url"]).decode("utf8", "replace")
    for url in sorted(set(re.findall(r"https?://[^\"'= ]+\.pdf", page))):
        if url in docs:
            continue
        try:
            text = pdf_text(fetch(url))
        except OSError as e:                        # download failed: try again next run
            print(f"  could not fetch {url}: {e}")
            continue
        except subprocess.SubprocessError as e:     # broken file: do not retry forever
            print(f"  could not read {url}: {e}")
            text = ""
        docs[url] = read_document(url, text)
    merge_facts(deal)


def merge_facts(deal, manual=None):
    """Documents first, then hand-typed facts. Fixed buys and sales never move."""
    # a letter of offer carries the final price, so it overrides announcements
    for facts in sorted(deal.get("docs", {}).values(),
                        key=lambda f: f.get("kind") == "letter"):
        for k in FACTS:
            if facts.get(k) is not None and not frozen(deal, k):
                deal[k] = facts[k]
        deal.setdefault("ids", {}).update(facts.get("ids", {}))
        if facts.get("sme"):
            deal["excluded"] = "SME platform, sold only in large lots"
    for k in FACTS:
        if manual and manual.get(k) is not None and not frozen(deal, k):
            deal[k] = manual[k]


def frozen(deal, fact):
    if fact in ("symbol", "record_date"):
        return bool(deal.get("buy_price"))
    if fact == "close_date":
        return bool(deal.get("sell_date"))
    return bool(deal.get("result"))


class Yahoo:
    def __init__(self):
        self.cache = {}

    def history(self, symbol):
        if symbol not in self.cache:
            import yfinance as yf
            start = dt.date.fromisoformat(RULES["start"]) - dt.timedelta(days=30)
            df = yf.Ticker(symbol).history(start=start.isoformat(), auto_adjust=False)
            closes, splits = {}, []
            if len(df):
                now = dt.datetime.now(IST)
                for day, row in df.iterrows():
                    iso = day.date().isoformat()
                    done = iso < now.date().isoformat() or now.hour >= 17
                    if done and row["Close"] == row["Close"] and row["Close"] > 0:
                        closes[iso] = round(float(row["Close"]), 2)
                    if row.get("Stock Splits", 0):
                        splits.append(iso)
            self.cache[symbol] = (closes, splits)
        return self.cache[symbol]

    def price(self, symbol, day):
        return self.history(symbol)[0].get(day)

    def index(self, day):
        closes = self.history("^NSEI")[0]
        known = [d for d in closes if d <= day]
        return closes[max(known)] if known else None

    def calendar(self):
        """Two sources, because Yahoo sometimes drops a day from one of them."""
        return sorted(set(self.history("^NSEI")[0]) | set(self.history("NIFTYBEES.NS")[0]))

    def search(self, words):
        import yfinance as yf
        try:
            return yf.Search(words).quotes
        except Exception as e:
            print(f"  symbol search failed: {type(e).__name__}: {e}")
            return []

    def find_symbol(self, ids, company):
        """ISIN first, as it identifies the share. A printed symbol can be the US
        listing, so it comes after an exact match on the company's name."""
        def usable(options):
            options = [o for o in options if o.endswith((".NS", ".BO"))]
            options.sort(key=lambda o: o.endswith(".BO"))       # NSE first
            return next((o for o in options if self.history(o)[0]), None)

        found = None
        if "isin" in ids:
            found = usable([q["symbol"] for q in self.search(ids["isin"])])
        if not found:
            words = re.sub(r"\W+", " ", re.sub(r"(?i)\b(limited|ltd)\b", "", company)).strip()
            found = usable([q["symbol"] for q in self.search(words)
                            if any(same_company(company, q.get(k))
                                   for k in ("longname", "shortname"))])
        if not found and "nse" in ids:
            found = usable([ids["nse"] + ".NS", ids["nse"] + ".BO"])
        return found


# ---------------- the daily run ----------------
def problems(deal, today):
    """What a person has to type into manual_facts.json, if anything."""
    status = deal.get("status")
    age = (dt.date.fromisoformat(today)
           - dt.datetime.fromisoformat(deal["first_seen"]).date()).days
    if deal.get("split"):
        return "share split during the deal, result needs a hand calculation"
    if status is None and deal.get("price_mismatch"):
        return (f"market price {deal['price_mismatch']} does not fit the offer price "
                f"{deal['offer_price']}, check the symbol and price")
    if status is None and age > 5:
        missing = [k for k in ("symbol", "offer_price", "record_date") if not deal.get(k)]
        return "missing " + ", ".join(missing) if missing else (
            "no price on the buy day" if deal["record_date"] < today and age > 20 else None)
    if status in ("taken", "no_free_slot") and not deal.get("result"):
        if not deal.get("close_date") and age > 20:
            return "missing close_date"
        if deal.get("sell_date") and age > STALE_DAYS:
            return "missing " + ("acceptance" if deal.get("sell_price") else "sale price")
    return None


def report(deals, today):
    s = summary(deals)
    need = RULES["decide_after_deals"]
    lines = ["# Buyback paper test", "",
             f"Updated {today}. Paper only, no real money. "
             "Rules: `docs/research/Q8_buyback_paper_test.md`.", "",
             f"**{s['verdict']}: {s['finished']} of {need} deals finished.**", ""]
    if s["finished"]:
        lines += [f"- Paper profit after costs, before tax: Rs {s['profit']:,.0f}",
                  f"- Deals that made money: {s['wins']} of {s['finished']}",
                  f"- Average per deal after tax: {s['net']:+.2f}% "
                  f"(Nifty {s['nifty']:+.2f}%, arbitrage fund {s['fund']:+.2f}%)",
                  f"- Acceptance guess was off by {s['guess_error']:.0f} points on average", ""]
    live = sorted(((f, d) for f, d in deals.items() if d.get("status") != "before_start"),
                  key=lambda x: x[1].get("buy_date") or x[1]["first_seen"])
    if live:
        lines += ["| Company | Status | Buy day | Offer | Premium | Guess | Accepted | Result |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    show = lambda v, f="{}": "" if v is None else f.format(v)
    for _, d in live:
        r = d.get("result") or {}
        lines.append("| " + " | ".join([
            d["company"], (d.get("status") or "waiting").replace("_", " "),
            show(d.get("buy_date")), show(d.get("offer_price"), "Rs {:g}"),
            show(d.get("premium_pct"), "{:.1f}%"), show(d.get("acceptance_guess"), "{:.0f}%"),
            show(d.get("acceptance"), "{:.0f}%"), show(r.get("net_pct"), "{:+.2f}%")]) + " |")
    todo = [(d, problems(d, today)) for _, d in live]
    todo = [f"- {d['company']}: {p}. {d['url']}" for d, p in todo if p]
    if todo:
        lines += ["", "## Needs a person", ""] + todo
    return "\n".join(lines) + "\n", todo


def load(name):
    path = os.path.join(DIR, name)
    if not os.path.exists(path):
        return {}
    with open(path) as fh:
        return json.load(fh)


def update():
    killed = kill_switch_active(global_only=True)
    if killed is not None:
        print(f"KILL SWITCH ACTIVE -- {killed}; no state changed.")
        return
    deals, manual = load("deals.json"), load("manual_facts.json")
    now = dt.datetime.now(dt.timezone.utc)
    market = Yahoo()
    calendar = market.calendar()
    if not calendar:
        sys.exit("Buyback update FAILED: no Nifty prices. Nothing was changed.")
    old = (dt.date.fromisoformat(RULES["start"]) - dt.timedelta(days=45)).isoformat()
    for fid, (url, company, listed) in list_filings().items():
        if fid not in deals:
            deals[fid] = {"company": company, "url": url, "listed": listed,
                          "first_seen": now.isoformat(timespec="seconds")}
            if listed < old:
                deals[fid]["status"] = "before_start"
    for fid, d in deals.items():
        if d.get("status") in ("before_start", "excluded", "seen_too_late") or d.get("result"):
            continue
        try:
            read_documents(d)
        except OSError as e:
            print(f"  {d['company']}: {e}")
        merge_facts(d, manual.get(fid))
        if not d.get("symbol"):
            d["symbol"] = market.find_symbol(d.get("ids", {}), d["company"])
        if d.get("buy_date") and d.get("symbol"):
            d["split"] = any(x > d["buy_date"] and x <= (d.get("sell_date") or x)
                             for x in market.history(d["symbol"])[1])
    fix_buys(deals, calendar, market.price)
    fix_sales(deals, calendar, market.price, market.index)
    text, todo = report(deals, now.astimezone(IST).date().isoformat())
    os.makedirs(DIR, exist_ok=True)
    with open(os.path.join(DIR, "deals.json"), "w") as fh:
        json.dump(deals, fh, indent=1, sort_keys=True, ensure_ascii=False)
    with open(os.path.join(DIR, "REPORT.md"), "w") as fh:
        fh.write(text)
    print(text)
    for line in todo:
        print(f"::warning::{line[2:]}")


if __name__ == "__main__":
    if sys.argv[1:] != ["update"]:
        sys.exit(__doc__)
    update()
