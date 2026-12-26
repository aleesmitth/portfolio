"""The web version must work out the same figures. Run apart from the others: python web/test_web.py"""

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

WEB = Path(__file__).resolve().parent
sys.path[:0] = [str(WEB.parent), str(WEB)]

import market
import prices

asked = market._yahoo
stamp = lambda y, m, d, hour=14: int(datetime(y, m, d, hour, 30, tzinfo=timezone.utc).timestamp())
YAHOO = {"chart": {"result": [{
    "timestamp": [stamp(2026, 3, 2), stamp(2026, 3, 3), stamp(2026, 3, 4)],
    "indicators": {"quote": [{"close": [50.25, None, 26.5]}], "adjclose": [{"adjclose": [49.9, None, 26.4]}]},
    "events": {"splits": {"x": {"date": stamp(2026, 3, 4), "numerator": 2, "denominator": 1}}},
    "meta": {"regularMarketPrice": 27, "regularMarketTime": stamp(2026, 3, 5, 20)}}]}}
with mock.patch.object(market, "_get", return_value=YAHOO):
    DIRECT = {s: asked(s, date(2026, 3, 1)) for s in ("MSFT", "SPY")}
with mock.patch.object(prices, "_get", return_value=YAHOO):
    PUBLISHED = {s: prices.closes(s, date(2024, 1, 1)) for s in ("MSFT", "SPY")}

import browser


class Web(unittest.TestCase):
    def setUp(self):
        browser.forget()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patch = mock.patch.object(browser, "PUBLISHED", Path(folder.name) / "published.txt")
        patch.start()
        self.addCleanup(patch.stop)

    def publish(self, since=19000):
        browser.provide(browser.DAILY, 200, json.dumps({"updated": "2026-03-05T21:00:00+00:00", "from": since, "symbols": PUBLISHED}))

    def test_published_prices_give_what_yahoo_would(self):
        self.publish()
        self.assertEqual(asked("SPY", date(2026, 3, 1)), DIRECT["SPY"])
        self.assertEqual(asked("MSFT", date(2026, 3, 1))[::2], DIRECT["MSFT"][::2])

    def test_older_days_come_from_the_long_history(self):
        self.publish(since=30000)
        browser.needed.clear()
        with self.assertRaises(browser.Missing):
            asked("MSFT", date(2026, 3, 1))
        self.assertEqual(browser.needed, {"prices/long/MSFT.json"})

    def test_an_index_missing_from_the_folder_is_downloaded_during_the_day_too(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(prices, "_get", return_value=YAHOO) as get, mock.patch("builtins.print"):
            kept = {"daily.json": {"updated": "", "from": 0, "symbols": PUBLISHED}, "earnings.json": {"dates": {}}, "long/SP500.json": PUBLISHED["MSFT"]}
            for name, value in kept.items():
                path = Path(folder) / name
                path.parent.mkdir(exist_ok=True)
                path.write_text(json.dumps(value), encoding="utf-8")
            with mock.patch.object(sys, "argv", ["prices.py", folder, "--only", "MSFT"]):
                self.assertEqual(prices.main(), 0)
            asked_for = " ".join(c.args[0] for c in get.call_args_list)
            self.assertIn("%5ENDX", asked_for)
            self.assertNotIn("%5EGSPC", asked_for)
            browser.provide("prices/long/NASDAQ100.json", 200, (Path(folder) / "long/NASDAQ100.json").read_text(encoding="utf-8"))
            self.assertEqual(browser.history._yahoo_long("^NDX")[0]["2026-03-02"], 50.25)

    def test_all_downloads_are_asked_for_at_once(self):
        with self.assertRaises(browser.Missing), browser.Pool(8) as pool:
            pool.map(browser.download, ["https://a", "https://b"])
        self.assertLessEqual({"https://a", "https://b"}, browser.needed)

    def test_prices_repeated_from_another_day_are_not_published(self):
        stock = lambda still, last=6: {"days": [1, 2, 3, 4], "close": [10, 11, 11 if still else 12, 13], "splits": [], "last": [14, last * 86400]}
        found = {"KO": stock(True), **{f"T{n}.BA": stock(n < 15) for n in range(30)}}
        found["T1.BA"]["last"] = [13, 4 * 86400]
        new = prices.without_repeats(found)
        self.assertEqual(new["T0.BA"], {**stock(True), "days": [1, 2, 4], "close": [10, 11, 13]})
        self.assertEqual((new["T20.BA"], new["KO"]), (stock(False), stock(True)))
        self.assertEqual(prices.without_repeats(new), new)
        # The price of the moment can be the repeated one
        for f in found.values():
            f["last"] = [13, 5 * 86400]
        self.assertEqual({tuple(f["last"]) for s, f in prices.without_repeats(found).items() if s != "KO"}, {(None, None)})

    def test_unknown_symbol_and_no_connection_are_told_apart(self):
        self.publish()
        self.assertEqual(market._attempt(asked, "NOPE", date(2026, 3, 1)), (None, True))
        browser.forget()
        browser.provide(browser.DAILY, 0, "")
        self.assertEqual(market._attempt(asked, "MSFT", date(2026, 3, 1)), (None, False))

    def test_moments_outside_the_published_days_are_not_taken_as_known(self):
        browser.provide("prices/moments/MSFT.json", 200, json.dumps({"from": "2026-03-02", "to": "2026-03-04", "days": {"2026-03-02": [1, 2, 3]}}))
        days = [date(2026, 3, d) for d in (1, 2, 3, 9)]
        self.assertEqual(browser.published_moments("MSFT", days), {"2026-03-02": [1, 2, 3], "2026-03-03": None})

    def test_earnings_dates_are_last_years_until_confirmed(self):
        today = date(2027, 1, 20)
        # What Yahoo's list has: KO only last year, JPM confirmed close to it, PEP already reported this quarter
        listed = {"2026-01-14": [("JPM", "TAS")], "2026-01-27": [("KO", "TAS"), ("PEP", "TAS")], "2026-04-28": [("KO", "TAS")],
                  "2027-01-12": [("PEP", "TAS")], "2027-01-22": [("JPM", "BMO"), ("OTHER", "AMC")]}

        def answer(url):
            asked = {k: v[0] for k, v in browser.parse_qs(browser.urlparse(url).query).items()}
            start, end = (datetime.fromtimestamp(int(asked[k]) / 1000, timezone.utc) for k in ("startDate", "endDate"))
            days, most = [], 1 if asked["countPerDay"] == "100" else 1000
            for d, all_ in listed.items():
                if start <= datetime.fromisoformat(f"{d}T12:00+00:00") <= end:
                    rows = [{"ticker": t, "startDateTimeType": w} for t, w in all_]
                    days.append({"timestampString": d, "totalCount": len(rows), "records": rows[:most]})
            return {"finance": {"result": {"earnings": days}}}

        with mock.patch.object(prices, "_get", side_effect=answer):
            found = prices.reports({"KO": "KO", "JPM": "JPM", "PEP": "PEP", "BRK-B": "BRKB"}, today)
        self.assertEqual(found, {"KO": [["2027-01-26", "around"], ["2027-04-27", "around"]], "JPM": [["2027-01-22", "before"]]})

    def test_earnings_dates_come_from_this_site(self):
        browser.needed.clear()
        with self.assertRaises(browser.Missing):
            browser.get(market.REPORTS)
        self.assertEqual(browser.needed, {"prices/earnings.json"})

    def test_version_changes_with_the_code_and_only_then(self):
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / "copy"
            shutil.copytree(WEB.parent, copy, copy_function=shutil.copy,  # copy, not copy2: with new dates
                            ignore=shutil.ignore_patterns(".git", "data", "site", "__pycache__"))
            def version(source, out):
                subprocess.run([sys.executable, str(source / "web" / "build.py"), str(Path(folder) / out)], check=True)
                found = {re.search(r"VERSION = '(\w{12})'", (Path(folder) / out / name).read_text(encoding="utf-8"))[1] for name in ("start.js", "offline.js")}
                self.assertEqual(len(found), 1)
                return found.pop()
            first = version(WEB.parent, "first")
            self.assertEqual(version(copy, "same"), first)
            with open(copy / "portfolio.py", "a", encoding="utf-8") as f:
                f.write("# changed\n")
            self.assertNotEqual(version(copy, "changed"), first)


if __name__ == "__main__":
    unittest.main()
