"""
One-off diagnostic: does tendering into Indian share buybacks as a small
shareholder pay, on real prices, after costs and versus the Nifty?

Mechanism (stated before this script was run): in a tender-offer buyback a
company buys its own shares at a fixed price above market, and SEBI rules
reserve at least 15% of the offer for holders of up to Rs 2 lakh. That quota
gives a small holder a far higher acceptance ratio than a large fund gets,
and a large fund cannot use it. The risk is the fall in the share price on
the part that is not accepted.

Events, prices and acceptance ratios are the 2026 list compiled by
ipoguru.in/buyback (read 2026-12-23). That site also publishes a return per
event; this script recomputes it from Yahoo closes as an independent check.

HINDSIGHT WARNING: acceptance ratios are only known after the offer, and the
event list was already visible when this was written. This is a backward
look, not a forward test.

Read-only, writes nothing. Yahoo is not reachable from the Claude sandbox, so
this runs on a GitHub Actions runner.

USAGE: python tools/diagnose_buyback_tender.py
"""
import statistics as st

import pandas as pd
import yfinance as yf

# ticker, record date, offer close, offer price, small-holder acceptance %,
# published return %
EVENTS = [
    ("FAIRCHEMOR.NS", "2026-01-05", "2026-01-14", 800, 69.64, -0.81),
    ("MATRIMONY.NS", "2026-01-30", "2026-02-11", 655, 17.45, -8.34),
    ("AUROPHARMA.NS", "2026-04-17", "2026-04-29", 1475, 71.89, 6.46),
    ("WINDLAS.NS", "2026-04-24", "2026-05-07", 1000, 48.55, -1.88),
    ("JAGSNPHARM.NS", "2026-05-04", "2026-05-14", 250, 37.63, 7.52),
    ("SARLAPOLY.NS", "2026-05-15", "2026-05-27", 110, 59.50, 9.75),
    ("ONWARDTEC.NS", "2026-05-18", "2026-05-29", 328, 23.49, 0.39),
    ("GARFIBRES.NS", "2026-05-20", "2026-06-02", 680, 82.66, 6.11),
    ("CMSINFO.NS", "2026-05-22", "2026-06-04", 340, 62.27, 5.85),
    ("CYBERTECH.NS", "2026-05-29", "2026-06-10", 170, 32.10, 4.21),
    ("ZYDUSLIFE.NS", "2026-05-29", "2026-06-10", 1260, 38.31, 4.76),
    ("WIPRO.NS", "2026-06-05", "2026-06-17", 250, 35.13, -1.62),
    ("CYIENT.NS", "2026-06-17", "2026-06-30", 1125, 24.98, 1.06),
    ("BAJAJ-AUTO.NS", "2026-06-24", "2026-07-07", 12000, 50.54, 10.65),
    ("KAJARIACER.NS", "2026-06-29", "2026-07-09", 1380, 40.75, 8.48),
    ("PATINTLOG.NS", "2026-06-30", "2026-07-10", 20, 15.55, -5.67),
    ("TEAMLEASE.NS", "2026-07-03", "2026-07-15", 1600, 52.62, 0.56),
    ("ROLEXRINGS.NS", "2026-07-03", "2026-07-15", 180, 19.13, 0.50),
    ("ORBTEXP.NS", "2026-07-15", "2026-07-27", 250, 100.0, 5.38),
    ("GANDHITUBE.NS", "2026-08-21", "2026-09-02", 900, 100.0, 0.56),
    ("PVRINOX.NS", "2026-09-04", "2026-09-17", 1450, 36.93, 6.46),
    ("SHARDUL.BO", "2026-10-08", "2026-10-21", 60, 100.0, 2.88),
    ("TCI.NS", "2026-10-09", "2026-10-22", 960, 65.33, 6.21),
    ("VRLLOG.NS", "2026-10-22", "2026-11-02", 320, 35.18, 13.20),
    ("505036.BO", "2026-10-28", "2026-11-09", 2005, 46.82, 2.87),
    ("GENUSPOWER.NS", "2026-10-30", "2026-11-11", 312, 57.57, 6.75),
    ("JYOTHYLAB.NS", "2026-11-11", "2026-11-23", 240, 45.91, 7.71),
    ("FDC.NS", "2026-11-13", "2026-11-26", 500, 16.82, -1.80),
    ("MEDIASSIST.NS", "2026-11-20", "2026-12-03", 425, 5.21, -4.92),
    ("ZEEL.NS", "2026-11-25", "2026-12-07", 91, 33.88, 6.17),
]
SELL_LAG = 5          # sessions from offer close to unaccepted shares returning
POSITION = 50_000     # rupees per event, for the cost line only
VAR_COST = 0.00222    # round trip, same figure as factory.py
FIXED_COST = 15.34    # DP charge, once for the tender and once for the sale


def closes(ticker):
    df = yf.Ticker(ticker).history(start="2025-12-01", auto_adjust=False)
    s = df["Close"].dropna()
    s.index = s.index.tz_localize(None).normalize()
    return s[s > 0]


def describe(label, xs):
    t = st.mean(xs) / (st.stdev(xs) / len(xs) ** 0.5)
    print(f"{label:34s} n={len(xs)} mean={st.mean(xs):6.2f}% "
          f"median={st.median(xs):6.2f}% wins={sum(x > 0 for x in xs)} "
          f"worst={min(xs):6.2f}% best={max(xs):6.2f}% t={t:.2f}")


def main():
    nifty = closes("^NSEI")
    rows = []
    for tk, rec, close, offer, acc, published in EVENTS:
        try:
            s = closes(tk)
            before = s[s.index < pd.Timestamp(rec)]
            after = s[s.index > pd.Timestamp(close)]
            buy, buy_day = before.iloc[-1], before.index[-1]
            sell, sell_day = after.iloc[SELL_LAG - 1], after.index[SELL_LAG - 1]
        except Exception as e:
            print(f"{tk}: NO DATA ({type(e).__name__}: {e})")
            continue
        a = acc / 100
        gross = (a * offer + (1 - a) * sell) / buy - 1
        net = gross - VAR_COST - 2 * FIXED_COST / POSITION
        n = nifty.asof(sell_day) / nifty.asof(buy_day) - 1
        rows.append((gross * 100, net * 100, n * 100, (sell / buy - 1) * 100,
                     (offer / buy - 1) * 100, published, acc))
        print(f"{tk:15s} buy {buy_day.date()} {buy:9.2f} offer {offer:7} "
              f"prem {(offer / buy - 1) * 100:6.2f}% acc {acc:6.2f}% "
              f"sell {sell_day.date()} {sell:9.2f} gross {gross * 100:6.2f}% "
              f"published {published:6.2f}% nifty {n * 100:6.2f}%")
    print()
    describe("gross", [r[0] for r in rows])
    describe("published by source", [r[5] for r in rows])
    describe(f"net of costs at Rs {POSITION:,}", [r[1] for r in rows])
    describe("net minus Nifty, same days", [r[1] - r[2] for r in rows])
    describe("unaccepted shares alone", [r[3] for r in rows])
    describe("premium over last buy price", [r[4] for r in rows])
    describe("net if acceptance were 15%",
             [0.15 * r[4] + 0.85 * r[3] + r[1] - r[0] for r in rows])
    big = [r for r in rows if r[6] >= 30]
    small = [r for r in rows if r[6] < 30]
    describe("net, acceptance 30%+", [r[1] for r in big])
    describe("net, acceptance under 30%", [r[1] for r in small])


if __name__ == "__main__":
    main()
