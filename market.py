"""Daily prices and exchange rates, cached in data/market.json.

Only ticker symbols are sent out. Three price sources cover each other's gaps, and
each is checked against prices the user really traded at before being trusted:
  1. Yahoo Finance, the Buenos Aires listing (.BA), in pesos
  2. data912.com, in pesos
  3. the US share price x CCL / CEDEAR ratio, the ratio being fitted to the trades
A price that a source only repeats from another day isn't used (see repeated).
The days companies report earnings come in one list for every ticker (see web/prices.py).
"""

import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from math import prod
from pathlib import Path
from statistics import median

from importers import BOND, CEDEAR, FUND, OTHER, STOCK

CACHE = Path(__file__).with_name("data") / "market.json"
MAX_AGE = timedelta(hours=6)
FX_SERIES = {"ccl": "contadoconliqui", "mep": "bolsa"}
BENCHMARKS = {"SPY": "S&P 500", "QQQ": "Nasdaq 100"}
TRUST = 0.08  # largest typical gap between a source and real trades
WIDEST = 0.1  # between the buying and selling rate of a day that can be trusted
IMPLIED = "US price x CCL"
REPORTS = "https://aleesmitth.github.io/portfolio/prices/earnings.json"  # the web version's, once a day
BONDS = {BOND, OTHER}  # what IEB doesn't name as a share is tried as a bond
_lock = threading.Lock()


def _get(url):
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read())


def _latest(result, *series):
    """Adds the last closing price, which Yahoo gives hours before that day's daily bar."""
    meta = result.get("meta") or {}
    price, when = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    if price and when:
        day = datetime.fromtimestamp(when, timezone.utc).date().isoformat()
        for prices in series:
            if prices and day > max(prices):
                prices[day] = price


def repeated(quotes):
    """{(symbol, day)} of the prices that aren't really from that day, given {symbol: {day: price}}.

    Now and then Yahoo lists the previous price again for much of the market: after a holiday, or when
    it misses a close. A few prices that don't move are normal, but not a third of a whole market, or
    nearly all of a handful."""
    same, compared = defaultdict(set), Counter()
    for symbol, prices in quotes.items():
        days = sorted(prices)
        for before, day in zip(days, days[1:]):
            compared[day] += 1
            if prices[day] == prices[before]:
                same[day].add(symbol)
    usual = lambda n: max(3, n * (1 / 3 if n >= 20 else 0.8))
    return {(symbol, day) for day, found in same.items() if len(found) >= usual(compared[day]) for symbol in found}


def _yahoo(symbol, since):
    start = int(datetime(since.year, since.month, since.day, tzinfo=timezone.utc).timestamp())
    end = int(datetime.now(timezone.utc).timestamp()) + 86400
    data = _get(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}"
                f"?period1={start}&period2={end}&interval=1d&events=split")
    result = data["chart"]["result"][0]
    stamps = result.get("timestamp") or []
    as_day = lambda t: datetime.fromtimestamp(t, timezone.utc).date().isoformat()
    close = result["indicators"]["quote"][0].get("close") or []
    adjusted = (result["indicators"].get("adjclose") or [{}])[0].get("adjclose") or close
    # Yahoo rewrites history after a split; undo it to get the prices of the day
    splits = [(as_day(s["date"]), s["numerator"] / s["denominator"])
              for s in (result.get("events") or {}).get("splits", {}).values()]
    raw = {}
    for stamp, price in zip(stamps, close):
        if price:
            for split_day, ratio in splits:
                if as_day(stamp) < split_day:
                    price *= ratio
            raw[as_day(stamp)] = price
    total = {as_day(t): p for t, p in zip(stamps, adjusted) if p}
    _latest(result, raw, total)
    return raw, total, dict(splits)


def _data912(kind, symbol, since):
    rows = _get(f"https://data912.com/historical/{kind}/{urllib.parse.quote(symbol)}")
    return {r["date"]: r["c"] for r in rows if r.get("c") and r["date"] >= since.isoformat()} if isinstance(rows, list) else {}


def _live(symbol):
    """The last price of a bond, letra or corporate bond. Many have no history anywhere."""
    now = datetime.now(timezone.utc) - timedelta(hours=3)  # Buenos Aires
    day = (now if now.hour >= 11 else now - timedelta(days=1)).date()
    while day.weekday() > 4:
        day -= timedelta(days=1)
    for kind in ("arg_bonds", "arg_notes", "arg_corp"):
        for r in _get(f"https://data912.com/live/{kind}"):
            if r["symbol"] == symbol and r.get("c"):
                return {day.isoformat(): r["c"]}
    return {}


def _attempt(call, *args, default=None):
    """(result, ok). A symbol the source doesn't have is a valid empty answer."""
    try:
        return call(*args), True
    except urllib.error.HTTPError as err:
        return default, err.code == 404
    except (KeyError, IndexError, TypeError, ValueError):
        return default, True
    except (urllib.error.URLError, OSError):
        return default, False


def read_cache():
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def update(assets, since, held, force=False):
    """Refreshes what is missing or old. Returns a list of problems."""
    with _lock:
        cache = read_cache()
        now = datetime.now(timezone.utc)
        since -= timedelta(days=10)
        if cache.get("since", "9999") > since.isoformat():
            cache = {"since": since.isoformat()}  # history needed from further back
        since = date.fromisoformat(cache["since"])
        raw, stamps = cache.setdefault("raw", {}), cache.setdefault("stamps", {})
        fresh = lambda key: not force and key in stamps and now - datetime.fromisoformat(stamps[key]) < MAX_AGE

        jobs = {}
        for name, casa in FX_SERIES.items():
            # On some holidays the two sides are far apart, which isn't a price: the day before's is used
            jobs[f"fx:{name}"] = (lambda c: {r["fecha"]: (r["compra"] + r["venta"]) / 2 for r in
                                  _get(f"https://api.argentinadatos.com/v1/cotizaciones/dolares/{c}")
                                  if r["compra"] and r["venta"] and r["fecha"] >= since.isoformat()
                                  and abs(r["venta"] / r["compra"] - 1) < WIDEST}, casa)
        for symbol in BENCHMARKS:
            jobs[f"bench:{symbol}"] = (lambda s: _yahoo(s, since)[1], symbol)
        jobs["reports"] = (lambda: _get(REPORTS)["dates"],)
        for key, a in assets.items():
            if a["type"] in (CEDEAR, STOCK):
                jobs[f"ba:{key}"] = (lambda s: _yahoo(s + ".BA", since)[::2], key)
                jobs[f"d912:{key}"] = (lambda s, k: _data912(k, s, since), key, "cedears" if a["type"] == CEDEAR else "stocks")
                if a["type"] == CEDEAR:
                    jobs[f"us:{key}"] = (lambda s: _yahoo(s.replace("BRKB", "BRK-B"), since)[::2], key)
            elif a["type"] in BONDS:
                jobs[f"d912:{key}"] = (lambda s: _data912("bonds", s, since), key)
                if key in held:
                    jobs[f"live:{key}"] = (_live, key)

        # A bond no longer held only needs its past prices. Stocks and CEDEARs need
        # today's even after being sold, to tell whether selling was a good call.
        settled = lambda k: k.startswith("d912:") and assets[k[5:]]["type"] in BONDS and k[5:] not in held and k in stamps
        with_splits = lambda k: k.split(":")[0] in ("ba", "us")
        todo = {k: j for k, j in jobs.items() if not fresh(k) and (force or not settled(k))
                or with_splits(k) and f"split:{k}" not in raw}
        failed = []
        with ThreadPoolExecutor(8) as pool:
            for key, (result, ok) in zip(todo, pool.map(lambda j: _attempt(*j, default={}), todo.values())):
                if ok:
                    if with_splits(key):
                        result, raw[f"split:{key}"] = result or ({}, {})
                    if key.startswith("live:"):
                        result = {**raw.get(key, {}), **result}  # each day adds one to its history
                    if result or key not in raw:
                        raw[key] = result
                    stamps[key] = now.isoformat()
                else:
                    failed.append(key)
        prices = [k for k in todo if k != "reports"]
        missed = [k for k in prices if k in failed]
        if len(missed) < len(prices):
            cache["updated"] = now.isoformat()
        if todo:
            CACHE.parent.mkdir(exist_ok=True)
            temp = CACHE.with_suffix(".tmp")
            temp.write_text(json.dumps(cache), encoding="utf-8")
            temp.replace(CACHE)
        return [f"Couldn't update {len(missed)} of {len(prices)} price series; the last saved ones are used."] if missed else []


class Series:
    """A daily series that answers for any day with the last known value."""

    def __init__(self, values):
        self.days = sorted(values)
        self.values = [values[d] for d in self.days]
        self.quoted = set(values)

    def __bool__(self):
        return bool(self.days)

    def at(self, day):
        i = bisect_right(self.days, day)
        return self.values[i - 1] if i else (self.values[0] if self.values else None)


def split_day(series, booked, factor):
    """The day the quoted price adjusts to a split, near the day the broker books it."""
    if 0.8 < factor < 1.25:
        return booked  # a few units per hundred, as when shares are paid as a dividend: a normal day moves as much
    i, j = bisect_left(series.days, booked - timedelta(days=12)), bisect_right(series.days, booked + timedelta(days=12))
    for k in range(max(i, 1), j):
        if abs(series.values[k] / series.values[k - 1] * factor - 1) < 0.15:
            return series.days[k]
    return booked


def _parse(raw):
    return {date.fromisoformat(d): v for d, v in raw.items()}


class Market:
    def __init__(self, ledger, fx="ccl"):
        cache = read_cache()
        raw = cache.get("raw", {})
        for source in ("ba", "d912"):
            quotes = {k: raw[k] for k in (f"{source}:{a}" for a in ledger.assets if ledger.assets[a]["type"] in (CEDEAR, STOCK)) if k in raw}
            gone = repeated(quotes)
            raw = {**raw, **{k: {d: p for d, p in v.items() if (k, d) not in gone} for k, v in quotes.items()}}
        self.updated = cache.get("updated")
        self.fx_name = fx
        self.fx = Series(_parse(raw.get(f"fx:{fx}", {})) or ledger.rates[fx])
        # CEDEARs follow the US price at the CCL, whatever rate the user looks at
        self.ccl = Series(_parse(raw.get("fx:ccl", {})) or ledger.rates["ccl"]) or self.fx
        self.benchmarks = {name: Series(_parse(raw.get(f"bench:{s}", {}))) for s, name in BENCHMARKS.items()}
        self.reports = raw.get("reports", {})
        self.splits = {}
        for t in ledger.txns:
            if t.kind == "split":
                self.splits.setdefault(t.asset, []).append((t.day, t.qty))
        self.us = {k: Series(_parse(raw.get(f"us:{k}", {}))) for k, a in ledger.assets.items() if a["type"] == CEDEAR}
        self.us_splits = {k: list(_parse(raw.get(f"split:us:{k}", {})).items()) for k in self.us}
        self.marks = self._statement_prices(ledger, raw)
        self.quality = {}  # asset -> {source, gap, points}
        self.prices = {key: self._price(key, a, self._own_prices(ledger, key), raw, self.marks.get(key, {}))
                       for key, a in ledger.assets.items()}
        self.split_days = {key: self._split_days(key, _parse(raw.get(f"split:ba:{key}", {}))) for key in ledger.assets}
        # Rates are published on days without trading too, so they don't make a new day
        quoted = [s.days[-1] for s in self.benchmarks.values() if s]
        quoted += [date.fromisoformat(max(raw[k])) for k in raw if k.split(":")[0] in ("ba", "d912") and raw[k]]
        quoted += [d for marks in self.marks.values() for d in marks]
        quoted = quoted or [s.days[-1] for s in [self.fx] if s]
        self.last_day = max(quoted, default=None)

    def _split_days(self, key, listed):
        """Every split known, whether or not the user held the security that day: the ones
        the exchange lists, and the ones the broker booked."""
        out = list(listed.items())
        for booked, factor in self.splits.get(key, []):
            if not any(abs((day - booked).days) <= 15 for day, _ in out):
                out.append((split_day(self.prices[key], booked, factor), factor))
        return sorted(out)

    def today_units(self, key, day):
        """How many of today's units one unit held at the end of `day` has become."""
        return prod(f for when, f in self.split_days[key] if day < when)

    def next_report(self, key):
        """The next day the company reports earnings, and whether it's "before" the market opens, "after" it
        closes, "around" that day when it isn't confirmed yet, or "" when only the day is known."""
        return next(({"day": day, "when": when} for day, when in self.reports.get(key, []) if day >= date.today().isoformat()), None)

    def us_move(self, key, before, day):
        """How much the US share behind a CEDEAR moved on a day, or None without a quote."""
        us = self.us.get(key)
        if not us or day not in us.quoted or before < us.days[0]:
            return None
        return us.at(day) * prod(f for when, f in self.us_splits[key] if before < when <= day) / us.at(before) - 1

    def us_units(self, key, day):
        """How many of today's US shares one share of `day` has become."""
        return prod(f for when, f in self.us_splits[key] if day < when)

    def us_close(self, key, day):
        """The US share behind a CEDEAR at its last close up to `day`, in today's shares as
        charts show it, or None. The day of that close comes too: the US may have been shut."""
        us = self.us.get(key)
        if not us or day < us.days[0]:
            return None
        return {"price": us.at(day) / self.us_units(key, day),
                "day": us.days[bisect_right(us.days, day) - 1]}

    def price_since(self, key, ccy, day, today):
        """Today's price for one unit sold on `day`, or None when it can't be vouched for."""
        series, factor = self.prices[key], self.today_units(key, day)
        if self.quality[key]["gap"] is None or (today - series.days[bisect_right(series.days, today) - 1]).days > 10:
            return None
        now = self.price_usd(key, ccy, today) * factor
        us = self.us.get(key)
        if us:
            # A ratio change nobody listed would look like a crash; the US share tells
            theirs = us.at(today) / us.at(day) * prod(f for when, f in self.us_splits[key] if day < when)
            if abs(now / self.price_usd(key, ccy, day) / theirs - 1) > 0.25:
                return None
        return now

    def _statement_prices(self, ledger, raw):
        """IEB's statement prices, on the day they really belong to. One issued before
        that day's close has the previous close, so they go to the day they fit best."""
        by_day = {}
        for key, marks in ledger.marks.items():
            for day, price in marks.items():
                by_day.setdefault(day, {})[key] = price
        out = {}
        for day, prices in by_day.items():
            fits = []
            for back in range(6):
                d = (day - timedelta(days=back)).isoformat()
                quotes = [(p, raw.get(f"{s}:{k}", {}).get(d)) for k, p in prices.items() for s in ("ba", "d912")
                          if ledger.assets[k]["type"] not in BONDS]  # quoted per 100
                gaps = [abs(p / q - 1) for p, q in quotes if q]
                if gaps:
                    fits.append((median(gaps), back))
            belongs = day - timedelta(days=min(fits)[1] if fits else 0)
            for key, price in prices.items():
                out.setdefault(key, {})[belongs] = price
        return out

    def _own_prices(self, ledger, key):
        """Prices from the user's trades, and the statement's closing ones on the day they belong to."""
        printed = ledger.marks.get(key, {})
        trades = {d: p for d, p in ledger.anchors.get(key, {}).items() if printed.get(d) != p}
        return {**trades, **self.marks.get(key, {})} or {
            d: p * self.fx.at(d) for d, p in ledger.dollar_prices.get(key, {}).items()}

    def usd(self, amount, ccy, day):
        """Converts at the exchange rate of that day."""
        return amount if ccy == "USD" else amount / self.fx.at(day)

    def price_usd(self, key, ccy, day):
        return self.usd(self.prices[key].at(day), ccy, day)

    def _price(self, key, asset, anchors, raw, marks):
        good, live = [], {}

        def consider(name, series):
            gaps = [abs(series[d] / a - 1) for d, a in anchors.items() if d in series and a]
            if gaps and median(gaps) <= TRUST:
                good.append((name, median(gaps), len(gaps), series))

        if asset["type"] != FUND:
            yahoo = _parse(raw.get(f"ba:{key}", {}))
            d912 = _parse(raw.get(f"d912:{key}", {}))
            if asset["type"] in BONDS:
                d912 = {d: p / 100 for d, p in d912.items()}  # bonds are quoted per 100
                live = {d: p / 100 for d, p in _parse(raw.get(f"live:{key}", {})).items()}
            consider("Yahoo Finance", yahoo)
            consider("data912", d912)
            us = _parse(raw.get(f"us:{key}", {}))
            if us and self.ccl:
                pesos = {d: p * self.ccl.at(d) for d, p in us.items()}
                # A CEDEAR ratio change moves the local price but not the US one
                quoted = Series({**d912, **yahoo})
                for booked, factor in self.splits.get(key, []):
                    adjusted = split_day(quoted, booked, factor)
                    pesos = {d: p / factor if d >= adjusted else p for d, p in pesos.items()}
                # How many units make one US share: from every quoted day, so that importing
                # another file doesn't move the days without a quote
                known = {d: q for _, _, _, series in reversed(good) for d, q in series.items()} or anchors
                near = [pesos[d] / q for d, q in known.items() if d in pesos and q]
                if near:
                    ratio = median(near)
                    consider(IMPLIED, {d: p / ratio for d, p in pesos.items()})
        if good:
            # Always in this order, never by which fits best: Yahoo has the official closing
            # prices (the ones IEB prints), and the others only fill its gaps
            merged = dict(live)
            for _, _, _, series in reversed(good):
                merged.update(series)
            merged.update(marks)  # closing prices printed by the broker
            self.quality[key] = {"source": good[0][0], "gap": good[0][1], "points": good[0][2]}
            return Series(merged)
        gaps = [abs(p / Series(anchors).at(d) - 1) for d, p in live.items()] if anchors else []
        if gaps and max(gaps) < 0.5:  # the right security, though its price moved since the last trade
            self.quality[key] = {"source": "data912, without history", "gap": median(gaps), "points": len(gaps)}
            return Series(_interpolate({**live, **anchors}))
        self.quality[key] = {"source": "Your trades", "gap": None, "points": len(anchors)}
        return Series(_interpolate(anchors))


def _interpolate(anchors):
    """Straight line between known prices, for funds and unquoted bonds."""
    days = sorted(anchors)
    out = {}
    for a, b in zip(days, days[1:]):
        span = (b - a).days
        for i in range(span):
            out[a + timedelta(days=i)] = anchors[a] + (anchors[b] - anchors[a]) * i / span
    if days:
        out[days[-1]] = anchors[days[-1]]
    return out
