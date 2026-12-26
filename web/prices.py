"""Downloads Yahoo Finance prices for the web version, which can't ask Yahoo itself.

    python web/prices.py FOLDER            recent daily prices, for during the day
    python web/prices.py FOLDER --full     also long histories, trade moments and earnings dates, once a day

It always covers every ticker in assets.json, so what's published doesn't tell what anyone
owns. Prices already in the folder fill in for a download that fails, and keep the trade
moments Yahoo drops after two years. An empty folder gets everything, as with --full."""

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import history
import moments
from market import BENCHMARKS, _attempt, _get, _latest, repeated

day_number = lambda stamp: int(stamp // 86400)
FROM = date(date.today().year - 2, 1, 1)
us_symbol = lambda key: key.replace("BRKB", "BRK-B")


def closes(symbol, since):
    """Yahoo's closes as it gives them, by day number: browser.py turns them back into its answer."""
    start = int(datetime(since.year, since.month, since.day, tzinfo=timezone.utc).timestamp()) if since else 0
    result = _get(f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(symbol)}?period1={start}"
                  f"&period2={int(time.time()) + 86400}&interval=1d&events=split")["chart"]["result"][0]
    close = result["indicators"]["quote"][0].get("close") or []
    adjusted = (result["indicators"].get("adjclose") or [{}])[0].get("adjclose") or close
    rows = [(day_number(t), round(c, 6), round(a or c, 6)) for t, c, a in zip(result.get("timestamp") or [], close, adjusted) if c]
    meta = result.get("meta") or {}
    out = {"days": [r[0] for r in rows], "close": [r[1] for r in rows],
           "splits": [[day_number(s["date"]), s["numerator"], s["denominator"]] for s in (result.get("events") or {}).get("splits", {}).values()],
           "last": [meta.get("regularMarketPrice"), meta.get("regularMarketTime")]}
    if symbol in BENCHMARKS:
        out["total"] = [r[2] for r in rows]  # with dividends
    return out


def without_repeats(found):
    """The same, less the Buenos Aires prices that Yahoo only repeated from another day. With the whole
    market at hand they stand out, even for someone who owns a single one of these."""
    quotes = {s: dict(zip(f["days"], f["close"])) for s, f in found.items() if s.endswith(".BA")}
    last = {s: day_number(found[s]["last"][1] or 0) for s in quotes}
    for s in quotes:
        quotes[s].setdefault(last[s], found[s]["last"][0])
    gone = repeated({s: {d: p for d, p in q.items() if p} for s, q in quotes.items()})
    out = dict(found)
    for s in {s for s, _ in gone}:
        f = found[s]
        keep = [i for i, d in enumerate(f["days"]) if (s, d) not in gone]
        out[s] = {**f, "days": [f["days"][i] for i in keep], "close": [f["close"][i] for i in keep],
                  "last": [None, None] if (s, last[s]) in gone else f["last"]}
    return out


def day_links(key):
    """{iso day: link} for every day Yahoo still has by the hour, today's aside."""
    since = date.today() - timedelta(days=moments.AVAILABLE)
    us, local = moments._hours(us_symbol(key), since), moments._hours(f"{key}.BA", since)
    links = {d.isoformat(): moments.link(us.get(d, []), bars) for d, bars in sorted(local.items()) if d < date.today()}
    return {d: [float(f"{x:.10g}") for x in link] for d, link in links.items() if link}


def calendar(first, days):
    """{symbol: {day: when}} of the companies that report from `first` on, in Yahoo's list for the whole
    market. It has the days already confirmed and the past ones."""
    midnight = lambda d: int(datetime(d.year, d.month, d.day, tzinfo=ZoneInfo("America/New_York")).timestamp() * 1000)

    def ask(start, length):
        # A few days bring the 100 companies most followed on each. One day alone, up to 1,000
        size = "countPerDay=1000&getDataInOneDay=true" if length == 1 else "countPerDay=100"
        return _get("https://query1.finance.yahoo.com/ws/screeners/v1/finance/calendar-events?modules=earnings&region=US&lang=en-US"
                    f"&{size}&startDate={midnight(start)}&endDate={midnight(start + timedelta(days=length)) - 1}")["finance"]["result"]["earnings"]

    out = {}
    with ThreadPoolExecutor(4) as pool:
        found = [d for week in pool.map(lambda n: ask(first + timedelta(days=n), 7), range(0, days, 7)) for d in week]
        cut = {d["timestampString"] for d in found if d["totalCount"] > len(d["records"])}
        found += [d for day in pool.map(lambda d: ask(date.fromisoformat(d), 1), sorted(cut)) for d in day]
    for d in found:
        for r in d["records"]:
            out.setdefault(r["ticker"], {})[d["timestampString"]] = {"BMO": "before", "AMC": "after"}.get(r["startDateTimeType"], "")
    return out


def reports(symbols, today):
    """{ticker: [[day, when], ...]} for the next months. Companies report in the same week every year, so
    until a day is confirmed it's the same one of last year, marked "around"."""
    year, near = timedelta(days=364), 28  # the same day of the week
    real, last = calendar(today - timedelta(days=near), near + 100), calendar(today - year, 100)
    out = {}
    for symbol, key in symbols.items():
        known = {date.fromisoformat(d): when for d, when in real.get(symbol, {}).items()}
        guesses = [date.fromisoformat(d) + year for d in last.get(symbol, {})]
        days = known | {g: "around" for g in guesses if all(abs((g - d).days) > near for d in known)}
        ahead = [[d.isoformat(), when] for d, when in sorted(days.items()) if d >= today]
        if ahead:
            out[key] = ahead
    return out


def main():
    ask = argparse.ArgumentParser()
    ask.add_argument("folder", type=Path)
    ask.add_argument("--full", action="store_true")
    ask.add_argument("--only", default="", help="a few tickers, to try it out")
    args = ask.parse_args()
    kinds = {k: a["type"] for k, a in json.loads((ROOT / "assets.json").read_text(encoding="utf-8")).items()}
    if args.only:
        kinds = {k: t for k, t in kinds.items() if k in args.only.split(",")}
    cedears = [k for k, t in kinds.items() if t == "CEDEAR"]
    symbols = sorted({*BENCHMARKS, *(us_symbol(k) for k in cedears), *(f"{k}.BA" for k in kinds)})

    def before(name):
        try:
            return json.loads((args.folder / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def save(name, value):
        path = args.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, separators=(",", ":")), encoding="utf-8")

    def patient(work, *given):
        """Tries again, more slowly each time: Yahoo limits how fast one computer can ask."""
        for wait in (0, 5, 20, 60) if len(failed) < 20 else (0,):  # by then it's refusing everything
            time.sleep(wait)
            found, ok = _attempt(work, *given)
            if ok:
                return found, True
        return None, False

    failed, old = [], before("daily.json") or {"symbols": {}}
    full, first_day = args.full or not old["symbols"], (FROM - date(1970, 1, 1)).days

    def daily(symbol):
        found, ok = patient(closes, symbol, FROM)
        if not ok:
            failed.append(symbol)
        return found or old["symbols"].get(symbol)

    def long(symbol):
        """The whole history goes to its own file, and its last years with the others."""
        found, ok = patient(closes, symbol, None)
        if not ok:
            failed.append(symbol)
        if not found:
            return old["symbols"].get(symbol)
        save(f"long/{history.FILES.get(symbol, symbol)}.json", found)
        keep = [i for i, day in enumerate(found["days"]) if day >= first_day]
        return {**found, **{k: [found[k][i] for i in keep] for k in ("days", "close", "total") if k in found}}

    def moment(key):
        found, ok = patient(day_links, key)
        kept = before(f"moments/{key}.json") or {"days": {}, "from": "9999", "to": ""}
        days = {**kept["days"], **(found or {})}
        if days:
            save(f"moments/{key}.json", {"from": min(kept["from"], min(days)), "to": max(days), "days": dict(sorted(days.items()))})
        if not ok:
            failed.append(f"moments {key}")

    with ThreadPoolExecutor(4) as pool:
        found = dict(zip(symbols, pool.map(long if full else daily, symbols)))
        for index, name in history.FILES.items():
            if full or not before(f"long/{name}.json"):
                long(index)
        if full:
            list(pool.map(moment, cedears))
    if full or not before("earnings.json"):
        dates, ok = patient(reports, {us_symbol(k): k for k in cedears}, date.today())
        if ok and dates:
            save("earnings.json", {"updated": date.today().isoformat(), "dates": dates})
        else:
            failed.append("earnings dates")
    published = without_repeats({s: f for s, f in found.items() if f})
    save("daily.json", {"updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "from": first_day, "symbols": published})
    print(f"{len(published)} of {len(symbols)} symbols, {len(failed)} downloads failed {failed[:8]}")
    return 1 if len(failed) > len(symbols) / 2 else 0


if __name__ == "__main__":
    sys.exit(main())
