"""Buyback paper test: the arithmetic and the no-hindsight rules, on made-up deals."""
import contextlib
import copy
import datetime as dt
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import buyback_paper as bp


def weekdays(start, n):
    day, out = dt.date.fromisoformat(start), []
    while len(out) < n:
        if day.weekday() < 5:
            out.append(day.isoformat())
        day += dt.timedelta(days=1)
    return out


CAL = weekdays("2026-12-28", 60)


def deal(record, close=None, **kw):
    d = {"company": "X", "url": "u", "first_seen": "2026-12-26T03:00:00+00:00",
         "symbol": "X.NS", "offer_price": 120.0, "record_date": record}
    if close:
        d["close_date"] = close
    d.update(kw)
    return d


class BuyRules(unittest.TestCase):
    def run_buys(self, deals, cal=CAL, price=lambda s, d: 100.0):
        bp.fix_buys(deals, cal, price)
        return deals

    def test_buys_at_close_of_last_session_before_record_date(self):
        seen = []
        d = self.run_buys({"1": deal(CAL[5])}, price=lambda s, day: seen.append(day) or 100.0)["1"]
        self.assertEqual((d["status"], d["buy_date"], d["shares"]), ("taken", CAL[4], 500))
        self.assertEqual(seen, [CAL[4]])

    def test_waits_until_the_buy_day_is_over(self):
        self.assertNotIn("status", self.run_buys({"1": deal(CAL[5])}, cal=CAL[:5])["1"])

    def test_filing_seen_after_the_cutoff_does_not_count(self):
        late = f"{CAL[4]}T09:31:00+00:00"       # 15:01 IST
        in_time = f"{CAL[4]}T09:29:00+00:00"    # 14:59 IST
        out = self.run_buys({"1": deal(CAL[5], first_seen=late),
                             "2": deal(CAL[5], first_seen=in_time)})
        self.assertEqual([out["1"]["status"], out["2"]["status"]], ["seen_too_late", "taken"])

    def test_deal_before_the_start_is_not_counted(self):
        cal = weekdays("2026-12-14", 20)
        self.assertEqual(self.run_buys({"1": deal("2026-12-24")}, cal=cal)["1"]["status"],
                         "before_start")

    def test_fifth_open_deal_gets_no_slot_and_a_sold_one_frees_it(self):
        out = self.run_buys({str(i): deal(CAL[5]) for i in range(5)})
        self.assertEqual([out[str(i)]["status"] for i in range(5)], ["taken"] * 4 + ["no_free_slot"])
        out["0"]["sell_date"] = CAL[10]
        out["a"], out["b"] = deal(CAL[11]), deal(CAL[12])   # buys on 10 and 11
        self.run_buys(out)
        self.assertEqual((out["a"]["status"], out["b"]["status"]), ("no_free_slot", "taken"))

    def test_waits_a_week_for_the_letter_of_offer(self):
        d = deal(CAL[5], docs={"u": {"kind": "announcement"}})
        self.run_buys({"a": d}, CAL[:7])
        self.assertNotIn("status", d)
        d["docs"]["v"] = {"kind": "letter"}
        self.run_buys({"a": d}, CAL[:7])
        self.assertEqual(d["status"], "taken")
        alone = deal(CAL[5], docs={"u": {"kind": "announcement"}})
        self.run_buys({"a": alone}, CAL)
        self.assertEqual(alone["buy_date"], CAL[4])

    def test_missing_price_is_retried_not_guessed(self):
        self.assertNotIn("status", self.run_buys({"1": deal(CAL[5])}, price=lambda s, d: None)["1"])

    def test_price_that_cannot_match_the_offer_is_flagged(self):
        d = self.run_buys({"1": deal(CAL[5])}, price=lambda s, d: 2.4)["1"]
        self.assertNotIn("status", d)
        self.assertIn("does not fit", bp.problems(d, CAL[6]))

    def test_a_fixed_buy_never_moves(self):
        out = self.run_buys({"1": deal(CAL[5])})
        before = copy.deepcopy(out)
        self.run_buys(out, price=lambda s, d: 50.0)
        bp.merge_facts(out["1"], {"record_date": CAL[9]})
        self.assertEqual(out, before)


class SaleRules(unittest.TestCase):
    def taken(self, **kw):
        return deal(CAL[5], CAL[12], status="taken", buy_date=CAL[4], buy_price=100.0,
                    shares=500, acceptance_guess=30.0, **kw)

    def test_sells_fifth_session_after_close_and_adds_up(self):
        d = {"1": self.taken(acceptance=40.0)}
        bp.fix_sales(d, CAL, lambda s, day: 95.0, lambda day: 100.0 if day == CAL[4] else 101.0)
        r = d["1"]["result"]
        self.assertEqual(d["1"]["sell_date"], CAL[17])
        self.assertEqual((r["accepted"], r["returned"]), (200, 300))
        # 200*120 + 300*95 = 52,500; charges 0.111% * 102,500 + 2 * 15.34
        self.assertAlmostEqual(r["charges"], 0.00111 * 102_500 + 30.68, places=1)
        self.assertAlmostEqual(r["profit"], 2500 - r["charges"], places=1)
        self.assertAlmostEqual(r["net_after_tax_pct"], r["net_pct"] * 0.8, places=2)
        self.assertAlmostEqual(r["nifty_after_tax_pct"], 0.8, places=3)

    def test_sale_frees_the_slot_but_result_waits_for_acceptance(self):
        d = {"1": self.taken()}
        bp.fix_sales(d, CAL, lambda s, day: 95.0, lambda day: 100.0)
        self.assertEqual(d["1"]["sell_date"], CAL[17])
        self.assertNotIn("result", d["1"])

    def test_split_during_the_deal_is_left_for_a_person(self):
        d = {"1": self.taken(acceptance=40.0, split=True)}
        bp.fix_sales(d, CAL, lambda s, day: 95.0, lambda day: 100.0)
        self.assertNotIn("result", d["1"])
        self.assertIn("split", bp.problems(d["1"], CAL[20]))


class Verdict(unittest.TestCase):
    def book(self, n, first25, later=0.0):
        res = lambda v: {"net_after_tax_pct": v, "nifty_after_tax_pct": 0.5,
                         "fund_after_tax_pct": 0.3, "profit": v}
        return {str(i): {"status": "taken", "buy_date": CAL[i], "acceptance": 40, "acceptance_guess": 30,
                         "result": res(first25 if i < 25 else later)} for i in range(n)}

    def test_no_early_verdict_then_one_fixed_on_the_first_25(self):
        self.assertEqual(bp.summary(self.book(24, 9.0))["verdict"], "TOO EARLY")
        self.assertEqual(bp.summary(self.book(25, 0.6))["verdict"], "CONTINUE")
        self.assertEqual(bp.summary(self.book(25, 0.4))["verdict"], "STOP")
        self.assertEqual(bp.summary(self.book(40, 0.4, later=50.0))["verdict"], "STOP")


class Reading(unittest.TestCase):
    # Real table text from SEBI filings, in the order the PDFs give it.
    TABLES = {
        "Jyothy Labs": ("Response (%) Reserved category for Small Shareholders 10,57,175 23,02,851 217.83% "
                        "50,67,825 4,26,08,291 840.76% 61,25,000 4,49,11,142 733.24%", 45.91),
        "TCI": ("Reserved Category for Small Shareholders Total Equity Shares Validly Tendered Response (%) "
                "234,375 6,276 358,736 153.06% General 1,328,125 1,076 2,569,654 193.48% "
                "Total 1,562,500 7,352 2,928,390 187.42%", 65.33),
        "Gandhi": ("Reserved Category for Small Shareholders General Category Total 1,30,215 235 7,37,885 38 "
                   "8,68,100 273 Total No. of Equity Shares validly Tendered 16,520 15,52,595 15,69,115 "
                   "% Response 12.69% 210.41% 180.75%", 100.0),
        "Shardul": ("reserved in the Buy-back No. of Valid Bids 28,80,000 341 5,70,411* 19.81 1,63,20,000 27 "
                    "2,68,51,885 164.53 Reserved Category for Small Shareholders General Category "
                    "Total 1,92,00,000 370 2,74,22,296 184.34", 100.0),
    }

    def test_reads_real_tables(self):
        for name, (text, want) in self.TABLES.items():
            self.assertEqual(bp.read_result(text), want, name)

    def test_a_misread_digit_gives_no_answer(self):
        text = self.TABLES["Jyothy Labs"][0]
        self.assertIsNone(bp.read_result(text.replace("23,02,851", "28,02,851")))

    def test_company_names_match_only_the_same_company(self):
        same = bp.same_company
        self.assertTrue(same("Zee Entertainment Enterprises Limited", "ZEE ENTERTAINMENT EN"))
        self.assertTrue(same("Wipro Limited", "WIPRO LTD"))
        self.assertFalse(same("Global Education Limited", "Global Pet Industries Limited"))
        self.assertFalse(same("Zee Entertainment Enterprises Limited", "ZEE"))
        self.assertFalse(same("Wipro Limited", None))

    def test_conflicting_facts_are_left_blank(self):
        self.assertIsNone(bp.most_common(["a", "b"]))
        self.assertEqual(bp.most_common(["a", "b", "a"]), "a")

    def test_document_kinds_from_real_file_names(self):
        for name, kind in {"Jyothy%20Labs%20Limited-pbpa_p.pdf": "result",
                           "Transport%20Corporation%20of%20India%20Limited_PB_p.pdf": "result",
                           "Gandhi%20Special%20Tubes%20Limited%20-%20PBA_p.pdf": "result",
                           "Global%20Pet%20Industries%20Limited%20post_p.pdf": "result",
                           "FDC%20Limited%20LOA_p.pdf": "letter",
                           "Transport%20Corporation%20of%20India%20Limited_LOL_p.pdf": "letter",
                           "Zee%20Entertainment%20Enterprises%20Limited_LO_p.pdf": "letter",
                           "Zee%20Entertainment%20Enterprises%20Limited-PA_p.pdf": "announcement",
                           "Gandhi%20Special%20Tubes%20Limited%20-%20CPA_p.pdf": "announcement"}.items():
            self.assertEqual(bp.doc_kind("https://x/" + name, ""), kind, name)

    def test_letter_of_offer_price_beats_the_announcement(self):
        d = deal(CAL[5], docs={"http://s/X-LOF_p.pdf": {"kind": "letter", "offer_price": 240.0},
                               "http://s/X%20PA_p.pdf": {"kind": "announcement", "offer_price": 215.0}})
        bp.merge_facts(d)
        self.assertEqual(d["offer_price"], 240.0)


class WholeRun(unittest.TestCase):
    """update() from an empty folder to a finished deal, with a fake SEBI and Yahoo."""

    def test_two_runs_take_a_deal_from_filing_to_result(self):
        letter = ("LETTER OF OFFER as on the Record Date i.e. Monday, January 4, 2027. at a price of "
                  "₹ 120/- per Equity Share. Buyback Closing Date Wednesday, January 13, 2027. ISIN INE668F01031")
        result = "POST BUYBACK PUBLIC ANNOUNCEMENT " + Reading.TABLES["Jyothy Labs"][0]
        site = {"page": ["https://s/X-LOF_p.pdf"]}
        texts = {b"https://s/X-LOF_p.pdf": letter, b"https://s/X-PBPA_p.pdf": result}
        market = mock.Mock()
        market.price.side_effect = lambda s, day: 95.0 if day > "2027-01-10" else 100.0
        market.index.return_value = 100.0
        market.history.return_value = ({}, [])
        market.find_symbol.return_value = "X.NS"
        fetch = lambda url: (" ".join(f'"{u}"' for u in site["page"]).encode()
                             if url == "page" else url.encode())
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.multiple(bp, DIR=tmp, fetch=fetch, pdf_text=texts.__getitem__,
                                    Yahoo=lambda: market, kill_switch_active=lambda **k: None,
                                    list_filings=lambda: {"7": ("page", "X Ltd", "2026-12-24")}), \
                contextlib.redirect_stdout(io.StringIO()):
            os.makedirs(tmp, exist_ok=True)
            market.calendar.return_value = CAL[:3]          # filing just seen
            bp.update()
            deals = bp.load("deals.json")
            self.assertNotIn("status", deals["7"])
            deals["7"]["first_seen"] = "2026-12-28T03:00:00+00:00"
            with open(os.path.join(tmp, "deals.json"), "w") as fh:
                json.dump(deals, fh)
            site["page"].append("https://s/X-PBPA_p.pdf")
            market.calendar.return_value = CAL
            bp.update()
            done = bp.load("deals.json")["7"]
            with open(os.path.join(tmp, "REPORT.md")) as fh:
                self.assertIn("TOO EARLY: 1 of 25", fh.read())
        self.assertEqual((done["status"], done["buy_date"], done["sell_date"], done["acceptance"]),
                         ("taken", "2027-01-01", "2027-01-20", 45.91))
        self.assertEqual(done["result"]["accepted"], 229)

    def test_kill_switch_stops_everything(self):
        with mock.patch.multiple(bp, kill_switch_active=lambda **k: "stop",
                                 Yahoo=mock.Mock(side_effect=AssertionError)), \
                contextlib.redirect_stdout(io.StringIO()):
            bp.update()


if __name__ == "__main__":
    unittest.main()
