"""Where the US share was at the moment of a CEDEAR trade.

Brokers' files give the day of a trade, not the hour. But a CEDEAR follows its US share
all day long, so the price paid tells where the share was. Every hour gives the dollars of
US share behind each peso of CEDEAR; the middle one of the day, times the price paid, is
the answer. Against real 5-minute prices it was typically 0.14% off, and within 0.5% nine
times in ten. A day is saved for good: Yahoo Finance drops hourly prices after two years."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from math import prod
from statistics import median
from urllib.parse import quote

from market import CACHE, _attempt, _get

FOLDER = CACHE.parent / "moments"
AVAILABLE = 725  # days
HOUR = 3600
BUENOS_AIRES = timezone(timedelta(hours=-3))
_lock = threading.Lock()


def _hours(symbol, since):
    """{day: [(start, open, low, high, close)]}, in the units of each day."""
    start = int(datetime(since.year, since.month, since.day, tzinfo=timezone.utc).timestamp())
    result = _get(f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(symbol)}"
                  f"?period1={start}&period2={int(time.time()) + 86400}&interval=60m&events=split")["chart"]["result"][0]
    splits = [(s["date"], s["numerator"] / s["denominator"]) for s in (result.get("events") or {}).get("splits", {}).values()]
    prices, out = result["indicators"]["quote"][0], {}
    for stamp, *bar in zip(result.get("timestamp") or [], *(prices[k] for k in ("open", "low", "high", "close"))):
        if all(bar):
            undo = prod(f for when, f in splits if stamp < when)
            out.setdefault(datetime.fromtimestamp(stamp, BUENOS_AIRES).date(), []).append((stamp, *(p * undo for p in bar)))
    return out


def link(us, local):
    """[dollars of US share per peso of CEDEAR, lowest and highest CEDEAR price] of one day, or None."""
    found = []
    for stamp, *_, close in local:
        end = stamp + HOUR
        # US hours start at half past, so the price on the hour is halfway along one
        price = next((first + (last - first) * (end - s) / HOUR for s, first, _, _, last in us if s <= end <= s + HOUR), None)
        if price:
            found.append(price / close)
    return [median(found), min(b[2] for b in local), max(b[3] for b in local)] if len(found) >= 3 else None


def _download(key, days):
    """{iso day: link} for these days, or {} if the hourly prices couldn't be had."""
    with ThreadPoolExecutor(2) as pool:
        us, local = (r for r, _ in pool.map(lambda s: _attempt(_hours, s, min(days), default={}),
                                            (key.replace("BRKB", "BRK-B"), f"{key}.BA")))
    return {d.isoformat(): link(us.get(d, []), local.get(d, [])) for d in days} if us and local else {}


def links(key, days):
    """{iso day: link} for the days asked, downloading only the ones not saved yet."""
    path, today = FOLDER / f"{key}.json", date.today()
    with _lock:
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        missing = [d for d in days if d.isoformat() not in saved and (today - d).days < AVAILABLE]
        found = _download(key, missing) if missing else {}
        if not found:
            return saved
        saved.update({d: x for d, x in found.items() if d < today.isoformat()})  # today isn't over yet
        FOLDER.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(saved), encoding="utf-8")
        temp.replace(path)
        return {**saved, **found}


def us_price(found, pesos):
    """The US share, in the units of that day, when its CEDEAR was at `pesos`.
    None if the CEDEAR wasn't at that price that day: then the answer can't be trusted."""
    return pesos * found[0] if found and found[1] * 0.995 <= pesos <= found[2] * 1.005 else None
