"""Portfolio tracker: a local web app. Your files stay on this computer; only ticker
symbols are sent out, to look up prices."""

import base64
import hashlib
import json
import re
import subprocess
import sys
import threading
import traceback
import webbrowser
from bisect import bisect_right
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import history
import importers
import market
import moments
from portfolio import ALL, Portfolio, trade_stats

HOST, PORT = "127.0.0.1", 8766
URL = f"http://{HOST}:{PORT}"
ROOT = Path(__file__).parent
STATIC, IMPORTS = ROOT / "static", ROOT / "data" / "imports"
CONVERTER = ROOT / "ieb-converter" / "convert.py"
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2"}
MAX_BYTES = 60 * 1024 * 1024


def converted(answer):
    """(workbook, note) from the converter's answer about one PDF."""
    file = answer["files"][0]
    if "xlsx" not in answer:
        raise importers.ImportProblem(file.get("error") or "The IEB converter found nothing in this PDF.")
    failed = [c["name"] for c in file["checks"] if not c["ok"]]
    note = f" Careful, some of IEB's own totals don't match: {', '.join(failed)}." if failed else " It matches all of IEB's own totals."
    return base64.b64decode(answer["xlsx"]), note


def convert_pdf(name, data):
    """(workbook, note) that ieb-converter makes from an IEB statement. It runs as its own
    program, so changing the converter is enough to change what's imported here."""
    request = json.dumps({"files": [{"name": name, "data": base64.b64encode(data).decode()}]})
    try:
        run = subprocess.run([sys.executable, str(CONVERTER)], input=request.encode(), capture_output=True, timeout=300)
        return converted(json.loads(run.stdout))
    except (OSError, subprocess.TimeoutExpired, ValueError, LookupError) as err:
        print(f"ieb-converter failed: {err}\n{getattr(locals().get('run'), 'stderr', b'').decode(errors='replace')}", file=sys.stderr)
        raise importers.ImportProblem("The IEB converter didn't work. Open ieb-converter/run.bat once: it installs what it "
                                      "needs, and you can try this PDF there.")


class Store:
    """Imported files are the only stored data; everything else is recalculated."""

    def __init__(self):
        self.lock = threading.RLock()
        self.ledger, self.markets, self.portfolios, self.problems = None, {}, {}, []

    def files(self):
        return sorted(IMPORTS.glob("*.xlsx"), key=lambda p: p.stat().st_mtime) if IMPORTS.exists() else []

    @staticmethod
    def label(path):
        return re.sub(r"(\.pdf)\.xlsx$", r"\1", path.name.split("__", 1)[-1], flags=re.I)

    def reload(self, force=False):
        with self.lock:
            self.markets, self.portfolios, self.problems, self.ledger = {}, {}, [], None
            files = self.files()
            if not files:
                return
            ledger = importers.load([(p, self.label(p)) for p in files])
            if ledger.txns:
                units = {}
                for t in ledger.txns:
                    if t.kind in ("buy", "transfer_in", "sell", "transfer_out"):
                        units[t.asset] = units.get(t.asset, 0) + (t.qty if t.kind in ("buy", "transfer_in") else -t.qty)
                    elif t.kind == "split":
                        units[t.asset] = units.get(t.asset, 0) * t.qty
                held = {k for k, q in units.items() if q > 0.001}
                self.problems = market.update(ledger.assets, min(t.day for t in ledger.txns), held, force)
            self.ledger = ledger

    def market(self, fx):
        with self.lock:
            if fx not in self.markets:
                self.markets[fx] = market.Market(self.ledger, fx)
            return self.markets[fx]

    def portfolio(self, fx, broker=ALL, scope=ALL):
        with self.lock:
            key = (fx, broker, scope)
            if key not in self.portfolios:
                self.portfolios[key] = Portfolio(self.ledger, self.market(fx), broker, scope)
            return self.portfolios[key]

    def add(self, name, data):
        digest = hashlib.sha256(data).hexdigest()[:12]
        IMPORTS.mkdir(parents=True, exist_ok=True)
        if any(p.name.startswith(digest) for p in self.files()):
            return f"{name} was already imported."
        safe, note = re.sub(r"[^\w .()-]", "_", Path(name).name)[-100:], ""
        if data.lstrip()[:5] == b"%PDF-" or safe.lower().endswith(".pdf"):
            data, note = convert_pdf(name, data)
            safe += ".xlsx"
        path = IMPORTS / f"{digest}__{safe}"
        path.write_bytes(data)
        try:
            broker = importers.detect(path)
            importers.load([(path, name)])
        except importers.ImportProblem:
            path.unlink()
            raise
        except Exception as err:
            path.unlink()
            traceback.print_exc()
            raise importers.ImportProblem(f"The file couldn't be read ({type(err).__name__}: {err}).")
        return f"{name} imported as {broker}.{note}"

    def remove(self, file_id):
        for p in self.files():
            if p.name.split("__")[0] == file_id:
                p.unlink()


STORE = Store()
RANGES = {"1M": 30, "3M": 91, "6M": 182, "1Y": 365}


def range_start(name, as_of):
    if name == "YTD":
        return date(as_of.year, 1, 1)
    return as_of - timedelta(days=RANGES[name]) if name in RANGES else None


def choose(value, allowed, default):
    return value if value in allowed else default


def view(query, ledger):
    """IEB, Balanz, or both. With one broker there's no choice."""
    brokers = {s["broker"] for s in ledger.sources}
    if len(brokers) < 2:
        return ALL
    whole = STORE.portfolio(choose(query.get("fx"), market.FX_SERIES, "ccl"))
    return choose(query.get("broker"), {ALL, *brokers}, importers.IEB if all_moved(whole) else ALL)


def still_held(whole):
    """How many investments are still at each broker."""
    return {b: len({lot["asset"] for lot in whole.lots if lot["broker"] == b}) for b in (importers.IEB, importers.BALANZ)}


def all_moved(whole):
    """Whether Balanz was left for IEB: holdings were moved and none is still there."""
    return bool(whole.carried) and not still_held(whole)[importers.BALANZ]


def carried(p, ledger):
    """What came from Balanz, per ticker, at the price really paid for it."""
    groups = {}
    for lot in p.carried:
        groups.setdefault(lot["asset"], []).append(lot)
    held = {}
    for lot in p.lots:
        if lot["bought_at"] == importers.BALANZ and lot["broker"] == importers.IEB:
            held[lot["asset"]] = held.get(lot["asset"], 0) + lot["qty"]
    rows = []
    for key, lots in groups.items():
        qty, cost, moved = (sum(lot[k] for lot in lots) for k in ("qty", "cost", "moved_value"))
        rows.append({"key": key, "qty": qty, "cost": cost, "average": cost / qty, "from": min(lot["day"] for lot in lots),
                     "to": max(lot["day"] for lot in lots), "moved": lots[0]["moved"], "moved_price": moved / qty,
                     "gain": moved - cost, "sales": sum(c["pnl"] for c in p.closed if c["asset"] == key and
                                                      c["broker"] == importers.IEB and c["bought_at"] == importers.BALANZ),
                     "held": held.get(key, 0)})
    return sorted(rows, key=lambda r: -r["cost"])


def state(query):
    files = [{"id": p.name.split("__")[0], "name": Store.label(p)} for p in STORE.files()]
    ledger = STORE.ledger
    if not ledger or not ledger.txns:
        return {"empty": True, "files": files}
    fx = choose(query.get("fx"), market.FX_SERIES, "ccl")
    scope = choose(query.get("scope"), {"equity"}, ALL)
    quotes = STORE.market(fx)
    if not quotes.fx:
        return {"empty": True, "files": files, "message": "Exchange rates couldn't be downloaded. Connect to the internet and press Refresh prices."}

    broker = view(query, ledger)
    p, everything = STORE.portfolio(fx, broker, scope), STORE.portfolio(fx)
    start = range_start(query.get("range"), p.as_of)
    perf = p.performance(start)
    closed = p.closed_trades(start)
    cash = p.cash_usd(p.as_of)
    in_range = lambda rows, key="day": sorted((r for r in rows if not start or r[key] >= start), key=lambda r: r[key], reverse=True)
    names = {k: {"name": a["name"], "type": a["type"], "ticker": a["ticker"]} for k, a in ledger.assets.items()}
    day_return = perf["returns"][-1] if perf["returns"] else 0
    return {
        "files": [{**f, **next(({k: s[k] for k in ("broker", "rows", "from", "to")} for s in ledger.sources if s["file"] == f["name"]), {})}
                  for f in files],
        "filters": {"broker": broker, "scope": scope, "fx": fx, "range": choose(query.get("range"), {*RANGES, "YTD"}, "ALL")},
        "brokers": sorted({s["broker"] for s in ledger.sources}), "moved": bool(everything.carried), "all_moved": all_moved(everything),
        "held": still_held(everything),
        "as_of": p.as_of, "prices_updated": quotes.updated, "rate": quotes.fx.at(p.as_of), "first_day": p.days[0],
        "total": p.total[-1] + cash, "invested_value": p.total[-1], "cash": cash,
        "day": {"pct": day_return, "gain": perf["gains"][-1], "date": p.days[-1], "movers": p.movers(p.days[-1])},
        "performance": perf, "holdings": p.holdings(), "contributions": p.contributions(start),
        "carried": carried(p, ledger), "tickers": tickers(everything, ledger), "closed": closed, "hindsight": p.with_hindsight(closed), "stats": trade_stats(closed),
        "never_sold": p.never_sold(start), "broker_costs": everything.broker_costs(start),
        "reports": {h["key"]: r for h in p.holdings() if (r := quotes.next_report(h["key"]))},
        "trades": in_range(p.trades), "income": in_range(p.income), "charges": in_range(p.charges), "deposits": in_range(p.deposits),
        "assets": names, "checks": checks(ledger, fx, everything), "problems": STORE.problems + ledger.warnings + p.warnings}


def booked_units(ledger):
    """{asset: [(day, units after it)]} at IEB, on the days IEB books them."""
    held, out, order = {}, {}, {"buy": 0, "split": 1, "transfer_in": 2, "transfer_out": 3, "sell": 4}
    for t in sorted((t for t in ledger.txns if t.broker == importers.IEB and t.kind in order), key=lambda t: (t.day, order[t.kind])):
        now = held.get(t.asset, 0.0)
        held[t.asset] = now * t.qty if t.kind == "split" else now + t.qty * (1 if t.kind in ("buy", "transfer_in") else -1)
        out.setdefault(t.asset, []).append((t.day, held[t.asset]))
    total = 0.0
    for day, usd in sorted(ledger.apart):  # dollars from dividends, which IEB lists as one more security
        total += usd
        out.setdefault("DOLARUSA", []).append((day, total))
    return out


def checks(ledger, fx, everything):
    """Compares the app's result with what the brokers print, and market prices with real trades.
    The `vital` ones say whether every number in the files made it here."""
    quotes, out = STORE.market(fx), []
    whole = STORE.portfolio(fx, importers.IEB)
    check = lambda name, wrong, detail: out.append({"name": name, "ok": not wrong, "vital": True, "detail": "; ".join(wrong[:3]) + (
        f"; and {len(wrong) - 3} more" if len(wrong) > 3 else "") if wrong else detail})
    row = lambda day: max(bisect_right(whole.days, day) - 1, 0)
    ars_on = lambda day: ledger.opening_cash[0] + sum(c[1] for c in ledger.cash if c[0] <= day)
    usd_on = lambda day: ledger.opening_cash[1] + sum(c[2] for c in ledger.cash if c[0] <= day)
    if ledger.snapshots:
        day = max(ledger.snapshots)
        snap, i = ledger.snapshots[day], row(day)
        mine = {}
        for (asset, _), units in whole.units.items():
            if units[i]:
                mine[asset] = mine.get(asset, 0) + units[i]
        check(f"Units held match IEB's statement of {day:%d/%m/%Y}", [
            f"{k}: {mine.get(k, 0):,.2f} here, {snap['units'].get(k, 0):,.2f} at IEB" for k in sorted({*mine, *snap["units"]})
            if abs(mine.get(k, 0) - snap["units"].get(k, 0)) > 0.02], f"{len(snap['units'])} holdings")
        ars, usd = ars_on(day), usd_on(day) + (sum(a[1] for a in ledger.apart if a[0] <= day) if snap.get("apart") else 0.0)
        # IEB states dollar cash in pesos, at the rate its own totals imply
        usd_in_pesos = usd * snap["total"] / snap["usd"] if snap["usd"] else 0.0
        cash = ars + usd_in_pesos
        both = f"ARS {cash:,.2f} here, ARS {snap['cash']:,.2f} at IEB"
        check("Cash matches IEB", [] if abs(cash - snap["cash"]) < max(1, abs(usd_in_pesos) * 0.001) else [both], both)
        # A statement printed before the close has the previous day's prices
        priced = max((d for marks in quotes.marks.values() for d in marks if d <= day), default=day)
        ccy = {k: ledger.assets[k]["ccy"] for k in mine}
        value = sum(q * quotes.price_usd(k, ccy[k], priced) for k, q in mine.items()) * quotes.fx.at(priced) + cash
        both = f"ARS {value:,.0f} here, ARS {snap['total']:,.0f} at IEB, prices of {priced:%d/%m/%Y}"
        if snap["usd"]:
            both += (f". In dollars IEB prints US${snap['usd']:,.0f}, at its own rate of {snap['total'] / snap['usd']:,.0f} pesos. "
                     f"At the {fx.upper()} of that day, {quotes.fx.at(day):,.0f}, it's US${value / quotes.fx.at(day):,.0f}")
        check("Portfolio value matches IEB", [] if abs(value - snap["total"]) <= abs(snap["total"]) * 0.002 + 1 else [both], both)
        if ledger.result and ledger.result["day"] == day and snap["usd"]:
            r, rate = ledger.result, snap["total"] / snap["usd"]
            result, left_out = value / rate - r["invested"], sum(m[2] for m in r["missing"])
            both = f"US${result:,.2f} here, US${r['result']:,.2f} at IEB, both at IEB's own exchange rate" + "".join(
                f". IEB's total leaves out a {'withdrawal' if usd < 0 else 'deposit'} of US${abs(usd):,.2f} on {when:%d/%m/%Y} ({ref}) that is in its own list of movements"
                for ref, when, usd in r["missing"])
            check("Result matches IEB", [] if abs(result + left_out - r["result"]) <= abs(snap["usd"]) * 0.002 + 1 else [both], both)
    if ledger.pdfs:
        check("Every statement adds up to the totals IEB prints in it", [
            f"{name}: {', '.join(dict.fromkeys(doubts))}, see “Worth reviewing”" for name, doubts in ledger.pdfs.items() if doubts], f"{len(ledger.pdfs)} statement{'s' * (len(ledger.pdfs) > 1)}")
    if ledger.balances:
        check("Cash matches IEB on every day of its statements", [
            f"{d:%d/%m/%Y}: {name} {x:,.2f} here, {y:,.2f} at IEB" for d, *printed in ledger.balances
            for name, x, y in (("ARS", ars_on(d), printed[0]), ("US$", usd_on(d), printed[1])) if abs(x - y) > 0.05],
              f"{len(ledger.balances)} daily balances, in pesos and in dollars")
    if ledger.cash:
        check("Every peso and dollar that moved at IEB is explained", [
            f"{'US$' if ccy == 'USD' else ccy} {abs(v):,.2f} {'came in' if v > 0 else 'went out'} for a reason this app doesn't know" for ccy, v in ledger.unexplained.items()],
              f"{len(ledger.cash)} movements")
        bought = sum(t.broker == importers.IEB and t.ref[:4] in ("CPRA", "VTAS") for t in ledger.txns)
        if bought:
            check("Every purchase and sale has its costs", [f"{len(ledger.no_costs)} without costs in the statement: {', '.join(ledger.no_costs[:3])}"] if ledger.no_costs else [], f"{bought} purchases and sales")
    printed = {**{(k, d): q for d, s in ledger.snapshots.items() for k, q in s["units"].items()}, **ledger.units_after}
    if printed:
        units, wrong = booked_units(ledger), []
        for (k, d), theirs in sorted(printed.items(), key=lambda x: (x[0][1], x[0][0])):
            now = next((q for when, q in reversed(units.get(k, [])) if when <= d), 0.0)
            if abs(now - theirs) > (0.05 if ledger.assets.get(k, {}).get("type") == importers.FUND else 0.01):  # IEB rounds fund units
                wrong.append(f"{k} on {d:%d/%m/%Y}: {now:,.2f} here, {theirs:,.2f} at IEB")
        check("Units match IEB after every purchase and sale", wrong, f"{len(printed)} balances of units")
    if ledger.read:
        n = ledger.read
        check("Every row in Balanz's file was counted", [f"{n['left out']} left out: see “Worth reviewing”"] if n["left out"] else [], ", ".join(
            f"{n[k]} {text}" for k, text in (("sold", "sales"), ("moved out", "moved out"), ("still open", "still open"), ("paid", "dividends and interest"),
                                             ("empty", "without amounts"), ("repeated", "repeated in another file")) if n[k]))
    linked = [t for t in ledger.txns if t.kind == "transfer_in"]
    if linked:
        done = {id(a) for a in everything._transfers.values() if not isinstance(a, list)}
        ok = all(id(t) in done for t in linked)
        out.append({"name": "Transferred holdings have their original buy price", "ok": ok, "detail":
                    f"{sum(id(t) in done for t in linked)} of {len(linked)} transfers linked" + ("" if ok else
                    ". The rest count as bought on the day they arrived, at that day's price. If they came from Balanz, import its file.")})
    quoted = [(k, q) for k, q in quotes.quality.items() if ledger.assets[k]["type"] != importers.FUND]
    loose = [k for k, q in quoted if q["gap"] is None]
    out.append({"name": "Market prices agree with your own trades", "ok": not [k for k in loose if any(lot["asset"] == k for lot in everything.lots)],
                "detail": f"{len(quoted) - len(loose)} of {len(quoted)} securities" + (f"; {', '.join(loose)} valued from your trades" if loose else "")})
    return out


def tickers(p, ledger):
    """Everything ever traded, at any broker."""
    rows = {}
    for t in p.trades:
        r = rows.setdefault(t["asset"], {"key": t["asset"], "buys": set(), "sells": set(), "bought": 0.0, "sold": 0.0,
                                         "first": t["day"], "last": t["day"]})
        r["buys" if t["side"] == "Buy" else "sells"].add((t["day"], t["broker"]))
        r["bought" if t["side"] == "Buy" else "sold"] += t["usd"]
        r["first"], r["last"] = min(r["first"], t["day"]), max(r["last"], t["day"])
    result, index = {c["key"]: c["profit"] for c in p.contributions()}, p.in_the_index()
    held = {}
    for lot in p.lots:
        held[lot["asset"]] = held.get(lot["asset"], 0) + lot["qty"]
    return sorted(({**r, "buys": len(r["buys"]), "sells": len(r["sells"]), "held": held.get(k, 0), "result": result.get(k, 0.0),
                    "index": index.get(k), "ahead": result.get(k, 0.0) - index[k] if k in index else None,
                    "type": ledger.assets[k]["type"]} for k, r in rows.items()), key=lambda r: r["last"], reverse=True)


def operations(p, ledger, key, links={}):
    """Purchases and sales of one security, one row per day, side and broker, with the
    units left after each. Moves between brokers and splits are listed too. `links` tell
    where the US share was at each price (see moments.py)."""
    rows = {}
    for t in p.trades:
        if t["asset"] == key:
            r = rows.setdefault((t["day"], t["side"], t["broker"]), {"day": t["day"], "side": t["side"], "broker": t["broker"],
                                                                     "qty": 0.0, "usd": 0.0, "fee": 0.0, "rate": t["rate"], "ccy": t["ccy"]})
            for k in ("qty", "usd", "fee"):
                r[k] += t[k]
    results = {(c["sold"], c["broker"]): c for c in p.closed_trades() if c["asset"] == key}
    for r in rows.values():
        r["price"] = r["usd"] / r["qty"]
        sale = results.get((r["day"], r["broker"])) if r["side"] == "Sell" else None
        r["pnl"], r["pct"] = (sale["pnl"], sale["pct"]) if sale else (None, None)
        r["us"] = p.market.us_close(key, r["day"])
        if r["us"]:
            then = moments.us_price(links.get(r["day"].isoformat()), r["price"] * r["rate"]) if r["ccy"] == "ARS" else None
            r["us"]["then"] = then and then / p.market.us_units(key, r["day"])
    rows = list(rows.values())
    moved = {}
    for lot in p.carried:
        if lot["asset"] == key:
            moved[lot["moved"]] = moved.get(lot["moved"], 0) + lot["qty"]
    rows += [{"day": d, "side": "Moved", "broker": "Balanz to IEB", "qty": q} for d, q in moved.items()]
    rows += [{"day": p._effective(t), "side": "Split", "broker": t.broker, "factor": t.qty}
             for t in ledger.txns if t.kind == "split" and t.asset == key]
    order, units = {"Buy": 0, "Split": 1, "Moved": 2, "Sell": 3}, 0.0
    rows.sort(key=lambda r: (r["day"], order[r["side"]]))
    for r in rows:
        units = {"Buy": units + r.get("qty", 0), "Sell": units - r.get("qty", 0), "Moved": units, "Split": units * r.get("factor", 1)}[r["side"]]
        r["after"] = 0.0 if abs(units) < 0.02 else units
    return rows


def averages(p, key):
    """Units held and what they cost on average at the end of each day that changed them.
    The cost is per unit of today, like the prices on the chart."""
    now = p.market.today_units
    lots = [(x["day"], date.max, x["qty"], x["cost"]) for x in p.lots if x["asset"] == key]
    lots += [(x["bought"], x["sold"], x["qty"] * now(key, x["sold"]), x["cost"]) for x in p.closed if x["asset"] == key]
    out = []
    for day in sorted({d for lot in lots for d in lot[:2]} - {date.max}):
        held = [(qty, cost) for since, until, qty, cost in lots if since <= day < until]
        qty = sum(q for q, _ in held)
        out.append({"day": day, "units": qty / now(key, day), "average": sum(c for _, c in held) / qty if qty > 0.02 else None})
    return out


def asset_request(query):
    ledger, key = STORE.ledger, query.get("key")
    if not ledger or key not in ledger.assets:
        return None, None, None
    return ledger, key, STORE.market(choose(query.get("fx"), market.FX_SERIES, "ccl"))


def asset_detail(query):
    """One security, with everything done in it at every broker."""
    ledger, key, quotes = asset_request(query)
    if not ledger:
        return {"error": "Unknown security."}
    p, asset = STORE.portfolio(quotes.fx_name), ledger.assets[key]
    links = moments.links(key, sorted({t["day"] for t in p.trades if t["asset"] == key})) if quotes.us.get(key) else {}
    return {
        **{k: asset[k] for k in ("key", "name", "type", "sector")}, "source": quotes.quality[key]["source"],
        "holding": next((h for h in p.holdings() if h["key"] == key), None),
        "lots": sorted((lot for lot in p.lots if lot["asset"] == key), key=lambda lot: lot["day"]),
        "operations": operations(p, ledger, key, links), "averages": averages(p, key), "us": quotes.us_close(key, date.today()),
        "summary": next((t for t in tickers(p, ledger) if t["key"] == key), None),
        "income": sum(i["usd"] for i in p.income if i["asset"] == key), "report": quotes.next_report(key)}


def asset_history(query):
    ledger, key, quotes = asset_request(query)
    return history.chart(key, ledger.assets[key], quotes) if ledger else {"error": "Unknown security."}


def day_detail(query):
    """What moved the portfolio on one day."""
    ledger = STORE.ledger
    if not ledger or not ledger.txns:
        return {"error": "Nothing imported yet."}
    p = STORE.portfolio(choose(query.get("fx"), market.FX_SERIES, "ccl"), view(query, ledger), choose(query.get("scope"), {"equity"}, ALL))
    try:
        day = date.fromisoformat(query.get("day", ""))
    except ValueError:
        return {"error": "Unknown day."}
    return {"day": day, "movers": p.movers(day)} if day in p.days else {"error": "There’s nothing recorded for that day."}


def encode(value):
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError(type(value))


class Handler(BaseHTTPRequestHandler):
    def _local(self):
        """Refuses requests other websites could trigger from the browser."""
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        return host in (f"{HOST}:{PORT}", f"localhost:{PORT}") and (not origin or origin == f"http://{host}")

    def do_GET(self):
        if not self._local():
            return self._send(403, "text/plain", b"Forbidden")
        url = urlparse(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/api/state":
            return self._json(lambda: state(query))
        if url.path == "/api/asset":
            return self._json(lambda: asset_detail(query))
        if url.path == "/api/day":
            return self._json(lambda: day_detail(query))
        if url.path == "/api/history":
            return self._json(lambda: asset_history(query))
        file = STATIC / (url.path.strip("/") or "index.html")
        if file.parent != STATIC or not file.is_file():
            return self._send(404, "text/plain", b"Not found")
        self._send(200, TYPES.get(file.suffix, "application/octet-stream") + "; charset=utf-8", file.read_bytes())

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        if not self._local() or self.headers.get("X-App") != "portfolio-tracker" or size > MAX_BYTES:
            return self._send(403, "text/plain", b"Forbidden")
        body = json.loads(self.rfile.read(size) or b"{}")
        actions = {"/api/import": self._import, "/api/remove": self._remove, "/api/refresh": self._refresh}
        if self.path not in actions:
            return self._send(404, "text/plain", b"Not found")
        self._json(lambda: actions[self.path](body))

    def _import(self, body):
        messages = []
        with STORE.lock:
            for f in body["files"]:
                try:
                    messages.append({"ok": True, "text": STORE.add(f["name"], base64.b64decode(f["data"]))})
                except importers.ImportProblem as err:
                    messages.append({"ok": False, "text": f"{f['name']}: {err}"})
            STORE.reload()
        return {"messages": messages}

    def _remove(self, body):
        with STORE.lock:
            STORE.remove(body["id"])
            STORE.reload()
        return {}

    def _refresh(self, _):
        STORE.reload(force=True)
        return {}

    def _json(self, work):
        try:
            self._send(200, "application/json", json.dumps(work(), default=encode).encode())
        except Exception as err:
            traceback.print_exc()
            self._send(500, "application/json", json.dumps({"error": f"{type(err).__name__}: {err}"}).encode())

    def _send(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    allow_reuse_address = False  # on Windows, reuse would let two copies share the port


if __name__ == "__main__":
    open_browser = "--no-browser" not in sys.argv
    try:
        server = Server((HOST, PORT), Handler)
    except OSError:
        print(f"Port {PORT} is busy: the tracker is probably already open at {URL}")
        if open_browser:
            webbrowser.open(URL)
        sys.exit(1)
    print("Loading your files and today's prices...")
    try:
        STORE.reload()
    except Exception:
        traceback.print_exc()
    print(f"Portfolio tracker running at {URL}\nClose this window to stop it.")
    if open_browser:
        threading.Timer(0.3, webbrowser.open, [URL]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
