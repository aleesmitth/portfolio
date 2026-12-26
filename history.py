"""Long price history for one security, downloaded the first time its chart is opened.

Since the first import the chart uses the same prices as the rest of the tracker.
Before that (and after, for something sold long ago) a CEDEAR follows its US share
price, scaled to the CEDEAR, because the peso quotes don't go back as far."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from math import prod
from statistics import median
from urllib.parse import quote

from importers import BOND, CEDEAR, STOCK
from market import BENCHMARKS, CACHE, FX_SERIES, Series, _attempt, _data912, _get, _latest

FOLDER = CACHE.parent / "history"
MAX_AGE = 24 * 3600
INDEX = "index"
INDEXES = {"S&P 500": "^GSPC", "Nasdaq 100": "^NDX"}  # the indexes themselves, without dividends, like the prices beside them
FILES = {"^GSPC": "SP500", "^NDX": "NASDAQ100"}  # what their files are called
_guard, _locks = threading.Lock(), {}


def _yahoo_long(symbol):
    """All closes, in today's units, and the splits behind them."""
    result = _get(f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(symbol)}"
                  f"?period1=0&period2={int(time.time()) + 86400}&interval=1d&events=split")["chart"]["result"][0]
    as_day = lambda t: datetime.fromtimestamp(t, timezone.utc).date().isoformat()
    closes = result["indicators"]["quote"][0].get("close") or []
    splits = [[as_day(s["date"]), s["numerator"] / s["denominator"]] for s in (result.get("events") or {}).get("splits", {}).values()]
    prices = {as_day(t): p for t, p in zip(result.get("timestamp") or [], closes) if p}
    _latest(result, prices)
    return prices, splits


def _download(key, kind):
    """({"us": closes} or {"ccl": closes, "mep": closes} in dollars, plus "splits"; all ok?)"""
    if kind == INDEX:
        (closes, _), ok = _attempt(_yahoo_long, key, default=({}, []))
        return {"us": closes, "splits": []}, ok
    if kind == CEDEAR:
        (us, _), first = _attempt(_yahoo_long, key.replace("BRKB", "BRK-B"), default=({}, []))
        (_, splits), second = _attempt(_yahoo_long, f"{key}.BA", default=({}, []))
        return {"us": us, "splits": splits}, first and second
    if kind == STOCK:
        (pesos, splits), ok = _attempt(_yahoo_long, f"{key}.BA", default=({}, []))
    else:
        pesos, ok = _attempt(_data912, "bonds", key, date(2000, 1, 1), default={})
        pesos, splits = {d: p / 100 for d, p in pesos.items()}, []
    out = {"splits": splits}
    for name, casa in FX_SERIES.items():
        rows, fine = _attempt(_get, f"https://api.argentinadatos.com/v1/cotizaciones/dolares/{casa}", default=[])
        rate = {r["fecha"]: (r["compra"] + r["venta"]) / 2 for r in rows if r["compra"] and r["venta"]}
        out[name] = {d: p / rate[d] for d, p in pesos.items() if d in rate}
        ok = ok and fine
    return out, ok


def _stored(key, kind):
    """The saved download, refreshed once a day. (data, ok)"""
    if kind not in (CEDEAR, STOCK, BOND, INDEX):
        return {"splits": []}, True
    path = FOLDER / f"{FILES.get(key, key)}.json"
    with _guard:
        lock = _locks.setdefault(key, threading.Lock())
    with lock:
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = None
        if saved and time.time() - saved["stamp"] < MAX_AGE:
            return saved, True
        data, ok = _download(key, kind)
        if not ok:
            return saved or data, bool(saved)
        FOLDER.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps({"stamp": time.time(), **data}), encoding="utf-8")
        temp.replace(path)
        return data, True


def chart(key, asset, market):
    """Dollar prices per day, in today's units so that a split doesn't look like a crash."""
    # SPY and QQQ aren't compared with the index they follow
    names = [n for n in INDEXES if n != BENCHMARKS.get(key)] if asset["type"] in (CEDEAR, STOCK) else []
    with ThreadPoolExecutor(2) as pool:
        waiting = {n: pool.submit(_stored, INDEXES[n], INDEX) for n in names}
        data, ok = _stored(key, asset["type"])
        indexes = {n: Series({date.fromisoformat(d): p for d, p in w.result()[0]["us"].items()}) for n, w in waiting.items()}
    splits = market.split_days[key] + [(date.fromisoformat(d), f) for d, f in data["splits"] if not any(
        abs((date.fromisoformat(d) - day).days) <= 15 for day, _ in market.split_days[key])]
    today_units = lambda d: 1 / prod(f for day, f in splits if d < day)

    series = market.prices[key]
    line = {d: market.usd(p, asset["ccy"], d) * today_units(d) for d, p in zip(series.days, series.values) if d <= market.last_day}
    own_from, own_to = min(line, default=None), max(line, default=None)
    far = {date.fromisoformat(d): p for d, p in (data.get("us") or data.get(market.fx_name) or {}).items()}
    common = sorted(d for d in line if d in far)
    if len(common) >= 5:
        ratios = [line[d] / far[d] for d in common]
        # A symbol that means another company in the US wouldn't keep a steady ratio
        if median(abs(r / median(ratios) - 1) for r in ratios) < 0.05:
            before, after = median(ratios[:40]), median(ratios[-40:])
            line.update({d: p * before for d, p in far.items() if d < own_from})
            line.update({d: p * after for d, p in far.items() if own_to < d <= market.last_day})
    days = sorted(line)
    return {"days": days, "price": [line[d] for d in days], "own_from": own_from, "own_to": own_to,
            "splits": sorted((d, f) for d, f in splits if own_from and d > own_from - timedelta(days=1)),
            "indexes": {n: [s.at(d) if d >= s.days[0] else None for d in days] for n, s in indexes.items() if s},
            "follows_us": bool(data.get("us")), "complete": ok}
