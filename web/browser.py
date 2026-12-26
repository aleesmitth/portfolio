"""Runs the tracker inside a web page instead of behind its local server.

The calculations, the importers and ieb-converter are the same files the PC version uses.
Only three things differ here: a page can't wait for a download, so a request that needs
one says which and is asked again once the page has it; Yahoo Finance refuses web pages, so
its prices come from the files prices.py publishes next to this one; and there are no threads."""

import base64
import json
import sys
import types
import urllib.error
from datetime import timedelta
from urllib.parse import parse_qs, unquote, urlparse

sys.path.append("/app/ieb-converter")

import app
import history
import importers
import market
import moments

DAILY = "prices/daily.json"
PUBLISHED = market.CACHE.with_name("published.txt")  # when the prices on this device were downloaded from Yahoo
needed, ready = set(), {}


class Missing(BaseException):
    """Something has to be downloaded first. Not an Exception, so nothing takes it for a failure."""


def download(url):
    if url not in ready:
        needed.add(url)
        raise Missing
    status, value = ready[url]
    if status == 200:
        return value
    raise urllib.error.HTTPError(url, status, "", None, None) if status else urllib.error.URLError("offline")


def get(url):
    """Stands in for market._get. Yahoo's answers are rebuilt from the published files."""
    where = urlparse(url)
    if "yahoo" not in where.netloc:
        return download(url)
    symbol, since = unquote(where.path.rsplit("/", 1)[-1]), int(parse_qs(where.query)["period1"][0]) // 86400
    daily = download(DAILY) if since else None
    if daily and since >= daily["from"]:
        found = daily["symbols"].get(symbol)
        if not found:
            raise urllib.error.HTTPError(url, 404, "", None, None)
    else:
        found = download(f"prices/long/{history.FILES.get(symbol, symbol)}.json")
    rows = [i for i, day in enumerate(found["days"]) if day >= since]
    pick = lambda name: [found[name][i] for i in rows]
    price, when = found["last"]
    return {"chart": {"result": [{
        "timestamp": [day * 86400 for day in pick("days")],
        "indicators": {"quote": [{"close": pick("close")}], "adjclose": [{"adjclose": pick("total" if "total" in found else "close")}]},
        "events": {"splits": {str(day): {"date": day * 86400, "numerator": a, "denominator": b} for day, a, b in found["splits"] if day >= since}},
        "meta": {"regularMarketPrice": price, "regularMarketTime": when}}]}}


class Pool:
    """Stands in for ThreadPoolExecutor. Runs everything, so that all downloads are asked for at once."""

    def __init__(self, *_):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def map(self, work, *lists):
        out, missing = [], False
        for args in zip(*lists):
            try:
                out.append(work(*args))
            except Missing:
                missing = True
        if missing:
            raise Missing
        return out

    def submit(self, work, *args):
        try:
            value = work(*args)
        except Missing:
            return types.SimpleNamespace(result=self._missing)
        return types.SimpleNamespace(result=lambda: value)

    @staticmethod
    def _missing():
        raise Missing


def published_moments(key, days):
    try:
        found = download(f"prices/moments/{key}.json")
    except OSError:
        return {}
    return {d.isoformat(): found["days"].get(d.isoformat()) for d in days if found["from"] <= d.isoformat() <= found["to"]}


def convert_pdf(name, data):
    """What app.convert_pdf does through another program, which a page can't start."""
    from convert import convert
    return app.converted(convert([{"name": name, "data": base64.b64encode(data).decode()}]))


for module in (market, history, moments):
    module._get, module.ThreadPoolExecutor = get, Pool
moments._download = published_moments
market.MAX_AGE = timedelta(minutes=30)
market.REPORTS = "prices/earnings.json"
app.convert_pdf = convert_pdf


# ── What the page asks for ──────────────────────────────────────────────────

READS = {"/api/state": app.state, "/api/asset": app.asset_detail, "/api/day": app.day_detail, "/api/history": app.asset_history}


def add_files(files):
    """Saves the files. The prices they need are asked for afterwards, by reload."""
    messages = []
    for f in files:
        try:
            messages.append({"ok": True, "text": app.STORE.add(f["name"], base64.b64decode(f["data"]))})
        except importers.ImportProblem as err:
            messages.append({"ok": False, "text": f"{f['name']}: {err}"})
    return {"messages": messages}


def handle(path, body):
    where, body = urlparse(path), json.loads(body) if body else None
    if where.path in READS:
        answer = READS[where.path]({k: v[0] for k, v in parse_qs(where.query).items()})
        if "prices_updated" in answer and PUBLISHED.exists():
            answer["prices_updated"] = PUBLISHED.read_text()
        return answer
    if where.path == "/api/import":
        return add_files(body["files"])
    if where.path == "/api/remove":
        app.STORE.remove(body["id"])
    elif where.path == "reload":
        app.STORE.reload(force=body["force"])
    return {}


def call(path, body=None):
    """The answer as JSON, or {"need": [addresses]} to download before asking again."""
    needed.clear()
    try:
        return json.dumps(handle(path, body), default=app.encode)
    except Missing:
        return json.dumps({"need": sorted(needed)})
    except Exception as err:
        import traceback
        traceback.print_exc()
        return json.dumps({"error": f"{type(err).__name__}: {err}"})


def provide(url, status, text):
    if url == DAILY and status == 200:
        PUBLISHED.parent.mkdir(exist_ok=True)
        PUBLISHED.write_text(json.loads(text)["updated"])
    try:
        ready[url] = (status, json.loads(text) if status == 200 else None)
    except ValueError:
        ready[url] = (0, None)


def forget():
    ready.clear()
