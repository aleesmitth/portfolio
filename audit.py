"""Independent audit. Recalculates what the tracker shows straight from the two
spreadsheets and compares every number. It deliberately imports nothing from the
tracker, so a mistake there can't hide here. Run it with the tracker open:

    python audit.py            (or double-click audit.bat)
"""

import functools
import glob
import json
import math
import statistics
import sys
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from itertools import accumulate
from pathlib import Path

import openpyxl

URL = "http://127.0.0.1:8766/api/"
HERE = Path(__file__).parent
CENT = 0.006
results = []  # (section, what, numbers compared, problems)


def api(path, **query):
    with urllib.request.urlopen(f"{URL}{path}?{urllib.parse.urlencode(query)}", timeout=120) as r:
        return json.load(r)


def sheet(book, name):
    rows = book[name].iter_rows(values_only=True)
    head = next(rows)
    return [dict(zip(head, r)) for r in rows if any(v is not None for v in r)]


def day(v):
    return v.date() if isinstance(v, datetime) else date.fromisoformat(str(v)[:10]) if v else None


def num(v):
    return float(v or 0)


class Check:
    """Collects comparisons for one line of the report."""

    def __init__(self, section, what):
        self.section, self.what, self.count, self.bad = section, what, 0, []

    def same(self, label, shown, mine, tolerance=CENT):
        self.count += 1
        if shown is None or mine is None:
            ok = shown is None and mine is None
        elif isinstance(mine, (int, float)) and not isinstance(mine, bool):
            ok = abs(shown - mine) <= tolerance
        else:
            ok = str(shown) == str(mine)
        if not ok:
            self.bad.append(f"{label}: tracker {shown}, recalculated {mine}")

    def done(self):
        results.append((self.section, self.what, self.count, self.bad))


# ── Raw files ───────────────────────────────────────────────────────────────

def combined(books):
    """Several IEB files as one: where they overlap, a voucher comes from the file that reaches furthest."""
    if len(books) == 1:
        return books[0]
    until = lambda b: max(day(r["Hasta"]) for r in b["RESUMEN"])
    since = lambda b: min(day(r["Desde"]) for r in b["RESUMEN"])
    out = {"RESUMEN": max(books, key=until)["RESUMEN"]}
    when = lambda r: str(r.get("Fecha Liq.") or r.get("Fecha"))
    keys = {"IEB_SALDOS": lambda r: (when(r), r["Tipo"]), "IEB_POSICIONES": lambda r: (when(r),)}
    for name in books[0]:
        if name.startswith("IEB_"):
            key, chosen = keys.get(name, lambda r: (when(r), r["Comprobante"], r["Numero"])), {}
            for b in sorted(books, key=lambda b: (until(b), since(b))):
                mine = defaultdict(list)
                for r in b[name]:
                    mine[key(r)].append(r)
                chosen.update(mine)
            out[name] = sorted((r for rows in chosen.values() for r in rows), key=when)
    # A fund renamed between files: the same voucher number under two names
    current = {(r["Comprobante"], r["Numero"]): r["Especie"] for r in out["IEB_DETALLE_DE_MOVIMIENTOS"]}
    renamed = {r["Especie"]: current[r["Comprobante"], r["Numero"]] for b in books for r in b["IEB_DETALLE_DE_MOVIMIENTOS"]
               if r["Comprobante"][:2] in ("LS", "LR") and current[r["Comprobante"], r["Numero"]] != r["Especie"]}
    for name in ("IEB_DETALLE_DE_MOVIMIENTOS", "IEB_MOVIMIENTOS_POR_ESPECIE", "IEB_POSICIONES"):
        for r in out[name]:
            r["Especie"] = renamed.get(r["Especie"], r["Especie"])
    return out


def unit_price(r):
    """What one unit is worth in a statement: funds are printed per 1,000."""
    return num(r["Precio"]) / (1000 if "FONDO" in str(r["Grupo"]).upper() else 1)


balanz, books = [], []
for path in glob.glob(str(HERE / "data" / "imports" / "*.xlsx")):
    book = openpyxl.load_workbook(path, data_only=True)
    if "resultados_por_realizado" in book.sheetnames:
        balanz.append(sheet(book, "resultados_por_realizado"))
    else:
        books.append({n: sheet(book, n) for n in book.sheetnames})
if len(balanz) != 1 or not books:
    sys.exit("This audit needs exactly one Balanz file, and at least one from IEB, imported.")
balanz, ieb = balanz[0], combined(books)
PRINTED = defaultdict(list)  # day -> what each statement says was held
for row in ieb["IEB_POSICIONES"]:
    PRINTED[day(row["Fecha"])].append(row)
LAST = PRINTED[max(PRINTED)]
cache = json.loads((HERE / "data" / "market.json").read_text(encoding="utf-8"))["raw"]
# Prices that stand still in far more shares than usual on one day were only repeated by the source, so they don't count
for source in ("ba", "d912"):
    listed, still, moved = [k for k in cache if k.startswith(f"{source}:") and f"ba:{k.split(':')[1]}" in cache], defaultdict(list), defaultdict(int)
    for k in listed:
        last = None
        for d, p in sorted(cache[k].items()):
            if p == last:
                still[d].append(k)
            elif last is not None:
                moved[d] += 1
            last = p
    for d, ks in still.items():
        if len(ks) >= 3 and len(ks) / (len(ks) + moved[d]) >= (1 / 3 if len(ks) + moved[d] >= 20 else 0.8):
            for k in ks:
                del cache[k][d]
HISTORY = HERE / "data" / "history"


class Line:
    """Values by day; a day without one uses the last before it."""

    def __init__(self, values):
        self.v = {date.fromisoformat(d) if isinstance(d, str) else d: x for d, x in values.items()}
        self.first = min(self.v) if self.v else None

    def __call__(self, d):
        if d < self.first:
            return self.v[self.first]
        while d not in self.v:
            d -= timedelta(days=1)
        return self.v[d]


# ── 1. The spreadsheets agree with themselves ───────────────────────────────

def spreadsheet_checks():
    c = Check("Spreadsheets", "IEB daily cash balances rebuilt from the movements")
    moves = ieb["IEB_DETALLE_DE_MOVIMIENTOS"]
    for r in ieb["IEB_SALDOS"]:
        if r["Tipo"] == "Saldo inicial":
            continue
        d = day(r["Fecha"])
        c.same(f"pesos {d}", num(r["Saldo en Pesos"]), sum(num(m["Importe en Pesos"]) for m in moves if day(m["Fecha Conc."] or m["Fecha Liq."]) <= d), 0.02)
        c.same(f"dollars {d}", num(r["Saldo USD"]), sum(num(m["Importe USD"]) for m in moves if day(m["Fecha Conc."] or m["Fecha Liq."]) <= d), 0.02)
    c.done()

    c = Check("Spreadsheets", "IEB running units per security")
    running = defaultdict(float)
    for r in ieb["IEB_MOVIMIENTOS_POR_ESPECIE"]:
        running[r["Especie"]] += num(r["Cantidad"])
        c.same(f"{r['Especie']} {r['Comprobante']} {r['Numero']}", num(r["Saldo"]), running[r["Especie"]], 0.011)
    held = {r["Especie"].split()[0]: num(r["Cantidad"]) for r in LAST if r["Grupo"] != "CASH"}
    ending = {k.split()[0]: v for k, v in running.items() if abs(v) > 0.011 and not k.startswith("DOLARUSA")}
    c.same("securities held at the end", sorted(held), sorted(ending))
    for k in held:
        c.same(f"{k} final units", held[k], ending.get(k), 0.001)
    c.done()

    c = Check("Spreadsheets", "IEB trades: units x price equals the cash moved, and costs agree with the VAT charged")
    fee = {(r["Comprobante"], r["Numero"]): r for r in ieb["IEB_COMISIONES"]}
    for m in moves:
        if m["Comprobante"] in ("CPRA", "VTAS"):
            cash, f = abs(num(m["Importe en Pesos"])), fee[(m["Comprobante"], m["Numero"])]
            c.same(f"{m['Comprobante']} {m['Numero']} cash", cash, abs(num(m["Cantidad"])) * num(m["Precio"]), max(1, cash * 1e-6))
            # VAT is 21% of the trading and post-trade rights, so it reveals the whole cost
            c.same(f"{m['Comprobante']} {m['Numero']} cost", abs(cash - abs(num(f["Importe"]))), num(f["Iva"]) / 0.21 * 1.21, 0.1)
    c.done()

    c = Check("Spreadsheets", "IEB total: units x closing price")
    total = 0
    for r in LAST:
        worth = num(r["Cantidad"]) * unit_price(r)
        in_dollars = "FONDO" in str(r["Grupo"]).upper() and "DOLAR" in str(r["Grupo"]).upper()
        c.same(r["Especie"], num(r["Importe en Dolares" if in_dollars else "Importe en Pesos"]), worth, 1)
        total += num(r["Importe en Pesos"]) if in_dollars else worth
    c.same("total", num(ieb["RESUMEN"][0]["Posicion Final (Pesos)"]), total, 1)
    c.done()


# ── 2. What happened, straight from the rows ────────────────────────────────

def is_usd(text):
    return "lares" in str(text)


ticker = lambda especie: str(especie).split()[0]
TYPES = {"Fondos": "Fund", "Cedears": "CEDEAR", "Acciones": "Argentine stock", "Bonos - Dólar": "Bond"}
kind_of = {r["Ticker"]: TYPES.get(r["Tipo"], r["Tipo"]) for r in balanz}


# Funds priced in dollars: bought with dollars at Balanz, or with IEB's dollar fund codes
DOLLAR_FUNDS = {r["Ticker"] for r in balanz if kind_of[r["Ticker"]] == "Fund" and is_usd(r["Moneda Compra"])}
DOLLAR_FUNDS |= {" ".join(m["Especie"].split()) for m in ieb["IEB_DETALLE_DE_MOVIMIENTOS"] if m["Comprobante"] in ("LSUW", "LRUW")}


# Balanz trades paid in dollars: they have no peso price to tell where the US share was
IN_DOLLARS = {(r["Ticker"], day(r["FechaCompra"]), "Buy") for r in balanz if r["FechaCompra"] and is_usd(r["Moneda Compra"])}
IN_DOLLARS |= {(r["Ticker"], day(r["Fecha"]), "Sell") for r in balanz if r["FechaCompra"] and is_usd(r["Moneda Venta"])}


def split_day():
    """SPY's ratio change: the day its quoted price fell to about a third."""
    out = []
    for r in ieb["IEB_MOVIMIENTOS_POR_ESPECIE"]:
        if r["Comprobante"] == "DIV" and not str(r["Especie"]).startswith("DOLARUSA"):
            factor = num(r["Saldo"]) / (num(r["Saldo"]) - num(r["Cantidad"]))
            quotes = sorted((date.fromisoformat(d), p) for d, p in cache[f"ba:{ticker(r['Especie'])}"].items())
            for (_, a), (d, b) in zip(quotes, quotes[1:]):
                if abs((d - day(r["Fecha Liq."])).days) <= 12 and abs(b * factor / a - 1) < 0.15:
                    out.append((ticker(r["Especie"]), d, factor))
    return out


SPLITS = split_day()
# Every split the exchange lists, including those after the user had sold
LISTED = {k[9:]: [(date.fromisoformat(d), f) for d, f in v.items()] for k, v in cache.items() if k.startswith("split:ba:")}
after_splits = lambda k, d: math.prod(f for s, f in LISTED.get(k, []) if d < s)
CCL = Line(cache["fx:ccl"])  # what CEDEARs follow, whatever rate is shown


class Book:
    """Everything for one view and one dollar rate."""

    def __init__(self, view, rate):
        self.fx = Line(cache[f"fx:{rate}"])
        self.view = view
        self.lots, self.closed, self.trades, self.income, self.charges, self.deposits, self.carried = [], [], [], [], [], [], []
        self.flows = []  # (day, asset, in, out)
        self.moves = defaultdict(list)  # asset -> [(day, units)]
        self.own_prices = defaultdict(dict)
        self.balanz_rows()
        self.ieb_prices()
        self.ieb_rows()

    def usd(self, amount, dollars, d):
        return amount if dollars else amount / self.fx(d)

    def balanz_rows(self):
        lots = [r for r in balanz if num(r["Cantidad"]) > 0]
        moved = lambda r: "Transferencia Externa" in str(r["Operacion Venta"])
        for r in lots:
            q, b, s, g = num(r["Cantidad"]), num(r["Precio Compra"]), num(r["PrecioVenta"]), num(r["Gastos"])
            d0, d1, ub, us = day(r["FechaCompra"]), day(r["Fecha"]), is_usd(r["Moneda Compra"]), is_usd(r["Moneda Venta"])
            t = r["Ticker"]
            for when, price, in_dollars in ((d0, b, ub), (d1, s, us)):
                if kind_of[t] == "Fund" or not in_dollars:  # each side alone: a bond can be bought in dollars and sold in pesos
                    self.own_prices[t][when] = price
            if moved(r) and self.view == "Balanz" or not moved(r) and self.view == "IEB":
                continue
            # "Gastos" is one figure for both legs. A moved lot only had a purchase.
            part = 1.0 if moved(r) else 0.0 if "Transferencia Externa" in str(r["Operacion Compra"]) else b / (b + s) if ub == us else 0.5
            cost_fee, sale_fee = g * part / self.fx(d0), g * (1 - part) / self.fx(d1)
            gross = self.usd(q * b, ub, d0)
            cost = gross + cost_fee
            self.trades.append((d0, "Buy", t, "Balanz", q, gross, cost_fee))
            self.flows.append((d0, t, cost, 0))
            self.moves[t].append((d0, q))
            if moved(r):
                self.lots.append({"asset": t, "day": d0, "qty": q, "cost": cost, "fee": cost_fee, "at": "Balanz"})
                continue
            sale = self.usd(q * s, us, d1)
            self.trades.append((d1, "Sell", t, "Balanz", q, sale, sale_fee))
            self.flows.append((d1, t, 0, sale - sale_fee))
            self.moves[t].append((d1, -q))
            self.closed.append({"asset": t, "broker": "Balanz", "bought": d0, "sold": d1, "qty": q, "cost": cost,
                                "proceeds": sale - sale_fee, "at": "Balanz"})
        for r in balanz:
            d = day(r["Fecha"])
            if num(r["Dividendos"]):
                there = [x for x in lots if x["Ticker"] == r["Ticker"] and day(x["FechaCompra"]) <= d <= day(x["Fecha"])]
                everything = sum(num(x["Cantidad"]) for x in there)
                later = sum(num(x["Cantidad"]) for x in there if moved(x)) / everything if everything else 0
                part = {"IEB": later, "Balanz": 1 - later, "all": 1}[self.view]
                if part:
                    self.income.append((d, r["Ticker"], num(r["Dividendos"]) * part))
                    if num(r["Gastos"]):
                        self.charges.append((d, r["Ticker"], num(r["Gastos"]) / self.fx(d) * part))
            if num(r["Intereses"]) and self.view != "IEB":
                self.income.append((d, None, num(r["Intereses"]) / self.fx(d)))
                self.charges.append((d, None, num(r["Gastos"]) / self.fx(d)))

    def ieb_prices(self):
        """Prices the user really got at IEB. They calibrate quotes in every view."""
        traded = {(r["Comprobante"], r["Numero"]): abs(num(r["Importe"])) for r in ieb["IEB_COMISIONES"]}
        for m in ieb["IEB_DETALLE_DE_MOVIMIENTOS"]:
            code = m["Comprobante"]
            if code in ("CPRA", "VTAS", "LSFW", "LRFW", "LSUW", "LRUW"):
                name = " ".join(m["Especie"].split()) if code[0] == "L" else ticker(m["Especie"])
                amount = traded.get((code, m["Numero"])) or abs(num(m["Importe USD"]) or num(m["Importe en Pesos"]))
                self.own_prices[name].setdefault(day(m["Fecha Conc."] or m["Fecha Liq."]), amount / abs(num(m["Cantidad"])))
        for r in ieb["IEB_INCREMENTOSDECREMENTOS_DE_L"]:
            if r["Comprobante"] == "DETR":
                self.own_prices[ticker(r["Especie"])].setdefault(day(r["Fecha Liq."]), num(r["Precio"]))
        for printed, rows in PRINTED.items():
            for r in rows:
                if r["Grupo"] != "CASH":
                    name = " ".join(r["Especie"].split()) if "FONDO" in str(r["Grupo"]).upper() else ticker(r["Especie"])
                    self.own_prices[name].setdefault(statement_prices_from(printed), unit_price(r))

    def ieb_rows(self):
        if self.view == "Balanz":
            return
        events = []
        # Amount traded, before costs: "Total Gastos" leaves out the post-trade rights
        fee = {(r["Comprobante"], r["Numero"]): num(r["Total Gastos"]) if r["Comprobante"] not in ("CPRA", "VTAS")
               else abs(num(r["Importe"])) for r in ieb["IEB_COMISIONES"]}
        payer, lent = {}, []
        for m in ieb["IEB_DETALLE_DE_MOVIMIENTOS"]:
            code, d = m["Comprobante"], day(m["Fecha Conc."] or m["Fecha Liq."])
            pesos, dollars, q = num(m["Importe en Pesos"]), num(m["Importe USD"]), abs(num(m["Cantidad"]))
            net = abs(dollars) if dollars else abs(pesos) / self.fx(d)
            if code in ("CPRA", "VTAS", "LSFW", "LRFW", "LSUW", "LRUW"):
                fund = code[0] == "L"
                name = " ".join(m["Especie"].split()) if fund else ticker(m["Especie"])
                kind_of.setdefault(name, "Fund" if fund else "CEDEAR" if "CEDEAR" in m["Especie"] or f"us:{name}" in cache else "Argentine stock")  # IEB's name doesn't always say CEDEAR
                traded = fee.get((code, m["Numero"]), abs(dollars or pesos))
                f = abs(abs(dollars or pesos) - traded) / (1 if dollars else self.fx(d))
                buying = code in ("CPRA", "LSFW", "LSUW")
                events.append((d, 0 if buying else 3, name, q, net, f))
            elif code in ("COBW", "COUW", "PAGW", "PAUW"):
                self.deposits.append((d, net if code[0] == "C" else -net))
            elif code in ("ND", "NDMP"):
                self.charges.append((d, None, -net if (dollars or pesos) > 0 else net))  # money in is a charge given back
            elif code == "DIV":
                payer[m["Numero"]] = ticker(m["Especie"])
                if net:  # money in is the dividend itself, money out its cost
                    (self.income if (dollars or pesos) > 0 else self.charges).append((d, ticker(m["Especie"]), net))
            elif code == "CCCD":
                lent.append(abs(pesos))
            elif code == "CCTE":
                kept = fee[(code, m["Numero"])]
                self.income.append((d, None, (abs(pesos) - lent.pop(0) + kept) / self.fx(d)))
                self.charges.append((d, None, kept / self.fx(d)))
            elif code != "NCCD":
                raise SystemExit(f"Unknown IEB movement {code}")
        for r in ieb["IEB_MOVIMIENTOS_POR_ESPECIE"]:
            if r["Comprobante"] == "DIV" and str(r["Especie"]).startswith("DOLARUSA"):
                self.income.append((day(r["Fecha Liq."]), payer[r["Numero"]], num(r["Cantidad"])))
        events += [(d, 1, t, factor, 0, 0) for t, d, factor in SPLITS]
        arrival = {ticker(r["Especie"]): r for r in ieb["IEB_INCREMENTOSDECREMENTOS_DE_L"] if r["Comprobante"] == "DETR"}
        for lot in self.lots:
            r = arrival[lot["asset"]]
            d = day(r["Fecha Liq."])
            self.carried.append({**lot, "moved": d, "worth": lot["qty"] * num(r["Precio"]) / self.fx(d)})
        for d, order, t, q, net, f in sorted(events, key=lambda e: (e[0], e[1])):
            mine = sorted((x for x in self.lots if x["asset"] == t and x["day"] <= d), key=lambda x: x["day"])
            if order == 1:
                for lot in mine:
                    lot["qty"] *= q
                self.moves[t].append((d, ("x", q)))
            elif order == 0:
                self.lots.append({"asset": t, "day": d, "qty": q, "cost": net, "fee": f, "at": "IEB"})
                self.trades.append((d, "Buy", t, "IEB", q, net - f, f))
                self.flows.append((d, t, net, 0))
                self.moves[t].append((d, q))
            else:
                self.trades.append((d, "Sell", t, "IEB", q, net + f, f))
                self.flows.append((d, t, 0, net))
                here = sum(lot["qty"] for lot in mine)
                left = q = here if 0 < q - here < 0.05 else q  # IEB rounds fund units, so the last sale can be a hundredth over
                self.moves[t].append((d, -q))
                for lot in mine:  # oldest first
                    take = min(left, lot["qty"])
                    if take <= 1e-9:
                        continue
                    cost = lot["cost"] * take / lot["qty"]
                    self.closed.append({"asset": t, "broker": "IEB", "bought": lot["day"], "sold": d, "qty": take, "cost": cost,
                                        "proceeds": net * take / q, "at": lot["at"]})
                    lot["cost"] -= cost
                    lot["qty"] -= take
                    left -= take
        self.lots = [x for x in self.lots if x["qty"] > 1e-6]

    # Units held at the end of a day
    def units(self, asset, d):
        q = 0.0
        for when, change in sorted(self.moves[asset], key=lambda m: (m[0], 0 if isinstance(m[1], tuple) else 1 if m[1] > 0 else 2)):
            if when <= d:
                q = q * change[1] if isinstance(change, tuple) else q + change
        return q if abs(q) > 1e-3 else 0.0

    def cash(self, d):
        if self.view == "Balanz":
            return 0.0
        upto = lambda name: [m for m in ieb[name] if day(m["Fecha Conc."] or m["Fecha Liq."]) <= d]
        rows = upto("IEB_DETALLE_DE_MOVIMIENTOS")
        # Dollars from dividends are listed as one more security until they reach the cash account
        waiting = sum(num(m["Cantidad"]) for m in upto("IEB_MOVIMIENTOS_POR_ESPECIE") if str(m["Especie"]).startswith("DOLARUSA"))
        return sum(num(m["Importe en Pesos"]) for m in rows) / self.fx(d) + sum(num(m["Importe USD"]) for m in rows) + waiting


# ── 3. Prices, following the source order the tracker states for each security ──

def price_line(book, asset, source):
    own = book.own_prices[asset]
    if source == "Your trades":
        known, out = sorted(own), {}
        for a, b in zip(known, known[1:]):
            for i in range((b - a).days):
                out[a + timedelta(days=i)] = own[a] + (own[b] - own[a]) * i / (b - a).days
        out[known[-1]] = own[known[-1]]
        return Line(out)
    scale = 100 if kind_of[asset] == "Bond" else 1
    local = {"Yahoo Finance": cache.get(f"ba:{asset}", {}), "data912": {d: p / scale for d, p in cache.get(f"d912:{asset}", {}).items()}}
    ordered = [local.pop(source)] if source in local else []
    for series in local.values():
        # A quote that doesn't fit the user's own trades isn't used at all
        gaps = sorted(abs(series[d.isoformat()] / p - 1) for d, p in own.items() if d.isoformat() in series)
        if gaps and gaps[len(gaps) // 2] <= 0.06:
            ordered.append(series)
    quoted, merged = {}, {}
    for series in reversed(ordered):
        quoted.update(series)
    us = cache.get(f"us:{asset}", {})
    if us:
        in_pesos = {}
        for d, p in us.items():
            when = date.fromisoformat(d)
            factor = math.prod(f for t, s, f in SPLITS if t == asset and when >= s)
            in_pesos[d] = p * CCL(when) / factor
        known = quoted or {d.isoformat(): p for d, p in own.items()}
        ratios = sorted(in_pesos[d] / p for d, p in known.items() if d in in_pesos and p)
        if ratios:
            half = len(ratios) // 2
            ratio = ratios[half] if len(ratios) % 2 else (ratios[half - 1] + ratios[half]) / 2
            merged = {d: p / ratio for d, p in in_pesos.items()}
    merged.update(quoted)
    for printed, rows in sorted(PRINTED.items()):
        for r in rows:
            if r["Grupo"] != "CASH" and ticker(r["Especie"]) == asset:
                merged[statement_prices_from(printed).isoformat()] = unit_price(r)
    return Line(merged)


@functools.cache
def statement_prices_from(printed=max(PRINTED)):
    """The day whose quotes a statement's prices match best: often the day before it."""
    rows = [(ticker(r["Especie"]), num(r["Precio"])) for r in PRINTED[printed] if r["Grupo"] != "CASH"]
    scores = {}
    for d in (printed - timedelta(days=i) for i in range(6)):
        gaps = sorted(abs(p / cache[f"{s}:{k}"][d.isoformat()] - 1) for k, p in rows for s in ("ba", "d912")
                      if cache.get(f"{s}:{k}", {}).get(d.isoformat()))
        if gaps:
            scores[d] = gaps[len(gaps) // 2]
    return min(scores, key=scores.get)


def deviation(values):
    m = sum(values) / len(values)
    return math.sqrt(sum((v - m) ** 2 for v in values) / (len(values) - 1))


def audit_view(view, rate, period):
    shown = api("state", broker=view, fx=rate, range=period)
    book = Book(view, rate)
    dollar = DOLLAR_FUNDS
    where = f"{ {'IEB': 'IEB portfolio', 'Balanz': 'Closed at Balanz', 'all': 'Both'}[view]}, {rate.upper()}, {period}"
    perf, end = shown["performance"], date.fromisoformat(shown["as_of"])
    start = {"ALL": None, "YTD": date(end.year, 1, 1), "1Y": end - timedelta(days=365), "6M": end - timedelta(days=182),
             "3M": end - timedelta(days=91), "1M": end - timedelta(days=30)}[period]
    inside = lambda d: not start or d >= start

    c = Check(where, "Purchases and sales: date, units, price, amount, cost, rate")
    mine = sorted((d.isoformat(), side, t, b, round(q, 4), u, f) for d, side, t, b, q, u, f in book.trades if inside(d))
    theirs = sorted((t["day"], t["side"], t["asset"], t["broker"], round(t["qty"], 4), t["usd"], t["fee"], t["price"], t["rate"]) for t in shown["trades"])
    c.same("number of trades", len(theirs), len(mine))
    for a, b in zip(theirs, mine):
        c.same("trade", a[:5], b[:5])
        c.same(f"amount {b[:4]}", a[5], b[5])
        c.same(f"cost {b[:4]}", a[6], b[6])
        c.same(f"price {b[:4]}", a[7], b[5] / b[4], max(1e-6, b[5] / b[4] * 1e-4))
        c.same(f"rate {b[:4]}", a[8], book.fx(date.fromisoformat(b[0])), 1e-6)
    c.done()

    c = Check(where, "Closed trades: cost, proceeds and result")
    groups = defaultdict(list)
    for x in book.closed:
        if inside(x["sold"]):
            groups[(x["asset"], x["broker"], x["sold"].isoformat())].append(x)
    c.same("number of sales", len(shown["closed"]), len(groups))
    rows = []
    for x in shown["closed"]:
        g = groups.get((x["asset"], x["broker"], x["sold"]))
        if not g:
            c.same(f"{x['asset']} {x['sold']}", "shown", "not in the files")
            continue
        cost, got = sum(y["cost"] for y in g), sum(y["proceeds"] for y in g)
        name = f"{x['asset']} {x['sold']}"
        c.same(f"{name} cost", x["cost"], cost)
        c.same(f"{name} proceeds", x["proceeds"], got)
        c.same(f"{name} result", x["pnl"], got - cost)
        c.same(f"{name} %", x["pct"], (got - cost) / cost, 1e-5)
        c.same(f"{name} units", x["qty"], sum(y["qty"] for y in g), 1e-3)
        c.same(f"{name} bought", x["bought"], min(y["bought"] for y in g).isoformat())
        c.same(f"{name} bought at", x["bought_at"], sorted({y["at"] for y in g}))
        kind = kind_of[x["asset"]]
        if kind in ("CEDEAR", "Argentine stock") or kind == "Bond" and min(y["bought"] for y in g) != g[0]["sold"]:
            rows.append((got - cost, sum((y["sold"] - y["bought"]).days * y["cost"] for y in g) / cost, x["asset"]))
    if shown["stats"]:
        s, wins, losses = shown["stats"], [r[0] for r in rows if r[0] > 0], [r[0] for r in rows if r[0] <= 0]
        c.same("sales counted", s["count"], len(rows))
        c.same("win rate", s["win_rate"], len(wins) / len(rows) if rows else None, 1e-9)
        c.same("average win", s["average_win"], sum(wins) / len(wins) if wins else None)
        c.same("average loss", s["average_loss"], sum(losses) / len(losses) if losses else None)
        c.same("profit factor", s["profit_factor"], sum(wins) / -sum(losses) if losses else None, 0.05)
        # The money counts every sale, funds and bonds included
        every = [y for g in groups.values() for y in g]
        c.same("sales in all", s["sales"], len(groups))
        c.same("total cost of closed trades", s["cost"], sum(y["cost"] for y in every))
        c.same("total proceeds of closed trades", s["proceeds"], sum(y["proceeds"] for y in every))
        c.same("result of closed trades", s["realised"], sum(y["proceeds"] for y in every) - sum(y["cost"] for y in every))
        c.same("time held", s["held_days"], sum(r[1] for r in rows) / len(rows) if rows else None, 1e-3)
        if rows:
            c.same("best trade", s["best"]["asset"], max(rows)[2])
            c.same("worst trade", s["worst"]["asset"], min(rows)[2])
    c.done()

    c = Check(where, "Dividends, interest, account charges and deposits")
    for name in ("income", "charges", "deposits"):
        entries = [e for e in getattr(book, name) if inside(e[0])]
        c.same(f"{name}: how many", len(shown[name]), len(entries))
        a = sorted((e["day"], round(e["usd"], 6)) for e in shown[name])
        b = sorted((e[0].isoformat(), round(e[-1], 6)) for e in entries)
        for x, y in zip(a, b):
            c.same(f"{name} date", x[0], y[0])
            c.same(f"{name} {y[0]}", x[1], y[1])
    c.done()

    c = Check(where, "What each broker charges: trades, other charges, totals and saving")
    paid = charged_by_broker(book if view == "all" else Book("all", rate), inside)
    c.same("brokers", [x["broker"] for x in shown["broker_costs"]["brokers"]], ["Balanz", "IEB"])
    for x in shown["broker_costs"]["brokers"]:
        b = x["broker"]
        c.same(f"{b} kinds traded", sorted(x["trades"]), sorted(k for at, k in paid["trades"] if at == b))
        for k, row in x["trades"].items():
            mine = paid["trades"][b, k]
            c.same(f"{b} {k} trades", row["count"], len(mine))
            c.same(f"{b} {k} traded", row["traded"], sum(u for u, _ in mine))
            c.same(f"{b} {k} fees", row["fees"], sum(f for _, f in mine))
            c.same(f"{b} {k} rate", row["rate"], sum(f for _, f in mine) / sum(u for u, _ in mine), 1e-9)
        c.same(f"{b} other charges", sorted(x["other"]), sorted(k for at, k in paid["other"] if at == b))
        for k, v in x["other"].items():
            c.same(f"{b} {k}", v, paid["other"][b, k])
        c.same(f"{b} total", x["total"], sum(f for (at, _), g in paid["trades"].items() if at == b for _, f in g) + sum(v for (at, _), v in paid["other"].items() if at == b))
    rates = {b: sum(f for _, f in g) / sum(u for u, _ in g) for (b, k), g in paid["trades"].items() if k == "Shares"}
    s = shown["broker_costs"]["saving"]
    c.same("there is a comparison", bool(s), len(rates) == 2)
    if s:
        cheap, dear = sorted(rates, key=rates.get)
        g = paid["trades"][cheap, "Shares"]
        c.same("cheaper and dearer broker", [s["broker"], s["at"]], [cheap, dear])
        c.same("paid", s["paid"], sum(f for _, f in g))
        c.same("at the other rate", s["would"], sum(u for u, _ in g) * rates[dear])
        c.same("monthly fees", s["monthly"], paid["other"].get((cheap, "Monthly fee"), 0.0))
    if view == "all":
        c.same("adds up to the costs in Overview", sum(x["total"] for x in shown["broker_costs"]["brokers"]), perf["fees"] + perf["charges"])
    c.done()

    # Daily value of everything held
    assets = sorted(book.moves)
    source = {k: api("asset", key=k, fx=rate, broker=view)["source"] for k in assets}
    in_statement = {ticker(r["Especie"]) for r in LAST if r["Grupo"] != "CASH"}
    priced = statement_prices_from()
    lines = {k: price_line(book, k, source[k]) for k in assets}
    # From the first purchase to the last day, weekdays only
    first = min(m[0] for k in assets for m in book.moves[k])
    calendar = [first + timedelta(days=i) for i in range((end - first).days + 1)]
    calendar = [d for d in calendar if d.weekday() < 5]
    worth = {k: [book.units(k, d) * (lines[k](d) if k in dollar else lines[k](d) / book.fx(d)) if book.units(k, d) else 0.0 for d in calendar] for k in assets}
    total = [sum(worth[k][i] for k in assets) for i in range(len(calendar))]
    slot = lambda d: next((i for i, x in enumerate(calendar) if x >= d), len(calendar) - 1)
    flows = [(slot(d), k, a, b) for d, k, a, b in book.flows]
    income = [(slot(e[0]), e[1], e[2]) for e in book.income]
    charges = [(slot(e[0]), e[1], e[2]) for e in book.charges]
    begin = next((i for i, d in enumerate(calendar) if not start or d >= start), len(calendar) - 1)
    opening = total[begin - 1] if begin else 0.0

    c = Check(where, "Value and money put in, every day")
    c.same("days", perf["days"], [d.isoformat() for d in calendar[begin:]])
    net = 0.0
    for i, d in enumerate(calendar):
        net += sum(f[2] - f[3] for f in flows if f[0] == i) - sum(e[2] for e in income if e[0] == i) + sum(e[2] for e in charges if e[0] == i)
        if i >= begin:
            c.same(f"value {d}", perf["value"][i - begin], total[i] + book.cash(d), 0.02)
            c.same(f"put in {d}", perf["invested"][i - begin], net + book.cash(d), 0.02)
    c.same("portfolio value", shown["total"], total[-1] + book.cash(end), 0.02)
    c.same("cash", shown["cash"], book.cash(end))
    c.same("dollar rate", shown["rate"], book.fx(end), 1e-9)
    if view != "Balanz" and not any(t[0] > priced for t in book.trades):
        at_statement = sum(worth[k][calendar.index(priced)] for k in assets) * book.fx(priced)
        printed = sum(num(r["Importe en Pesos"]) for r in LAST if r["Grupo"] != "CASH")
        c.same(f"IEB's own total for the securities, in pesos of {priced}", at_statement, printed, 50)  # IEB rounds fund units to 0.01
    c.done()

    c = Check(where, "Returns, day by day, and the figures made from them")
    returns, growth, index = [], 1.0, []
    for i in range(begin, len(calendar)):
        put, took = sum(f[2] for f in flows if f[0] == i), sum(f[3] for f in flows if f[0] == i)
        extra = sum(e[2] for e in income if e[0] == i) - sum(e[2] for e in charges if e[0] == i)
        before = total[i - 1] if i else 0.0
        working = max(before + max(put - took, 0), put)
        r = (total[i] + took + extra - put - before) / working if working > 1 else 0.0
        returns.append(r)
        growth *= 1 + r
        index.append(growth - 1)
        gain = total[i] + took + extra - put - before
        c.same(f"return {calendar[i]}", perf["index"][i - begin], growth - 1, 1e-5)
        c.same(f"dollars gained on {calendar[i]}", perf["gains"][i - begin], gain)
    n = [i for i in range(begin, len(calendar))]
    late = lambda rows: [r for r in rows if r[0] >= begin]
    gained, spent = sum(e[2] for e in late(income)), sum(e[2] for e in late(charges))
    put, took = sum(f[2] for f in late(flows)), sum(f[3] for f in late(flows))
    profit = total[-1] - opening - put + took + gained - spent
    c.same("profit", perf["profit"], profit, 0.02)
    mine = opening + put - took - gained + spent + book.cash(end)
    c.same("your own money in it", perf["put_in"], mine if view != "Balanz" and mine > 1 else None, 0.02)
    c.same("change on the last day", shown["day"]["gain"], gain)
    c.same("the last day is the last one with prices", shown["day"]["date"], max(
        d for k in in_statement for d in (*cache.get(f"ba:{k}", {}), *cache.get(f"d912:{k}", {}), max(cache["bench:SPY"]))))
    c.same("dividends and interest", perf["income"], gained)
    c.same("account costs", perf["charges"], spent)
    c.same("trading costs", perf["fees"], sum(t[6] for t in book.trades if slot(t[0]) >= begin))
    if view != "Balanz" or period == "ALL":
        years = [(calendar[i] - calendar[begin]).days / 365.25 for i in range(len(calendar))]
        money = defaultdict(float)
        money[begin] -= opening
        for i, _, a, b in late(flows):
            money[i] += b - a
        for sign, entries in ((1, income), (-1, charges)):
            for e in late(entries):
                money[e[0]] += sign * e[2]
        money[len(calendar) - 1] += total[-1]
        if perf["xirr"] is not None:
            left = sum(v / (1 + perf["xirr"]) ** ((calendar[i] - calendar[begin]).days / 365) for i, v in money.items())
            c.same("yearly return (XIRR) brings all flows to zero", left, 0.0, max(1.0, profit and abs(profit) * 2e-3))
    c.done()

    c = Check(where, "S&P 500 and Nasdaq comparison")
    span = (calendar[-1] - calendar[begin]).days / 365.25
    for name, symbol in (("S&P 500", "SPY"), ("Nasdaq 100", "QQQ")):
        line = Line(cache[f"bench:{symbol}"])
        base = line(calendar[begin - 1] if begin else calendar[begin])
        shares = opening / base + sum((a - b) / line(calendar[i]) for i, _, a, b in late(flows))
        b = perf["benchmarks"][name]
        c.same(f"{name} return", b["twr"], line(calendar[-1]) / base - 1, 1e-6)
        for whose, rate, grown in ((name, b["annualised"], line(calendar[-1]) / base), ("your", perf["annualised"], growth)):
            c.same(f"{whose} CAGR is shown from a year on", rate is not None, span >= 1)
            if rate is not None:
                c.same(f"{whose} CAGR, compounded over the period, gives the return", (1 + rate) ** span, grown, 1e-5)
        c.same(f"{name} with the same money", b["profit"], shares * line(calendar[-1]) - opening - put + took, 0.02)
        # Never selling: only what takes the money added past its highest point so far is new
        added = list(accumulate(sum(f[2] - f[3] for f in flows if f[0] == i) for i in range(begin, len(calendar))))
        most = list(accumulate(added, max, initial=0.0))
        kept = opening / base + sum((b2 - a2) / line(calendar[begin + i]) for i, (a2, b2) in enumerate(zip(most, most[1:])))
        c.same(f"{name} without ever selling", b["kept"], kept * line(calendar[-1]) - opening - most[-1], 0.02)
        for i in range(begin, len(calendar)):
            c.same(f"{name} {calendar[i]}", b["index"][i - begin], line(calendar[i]) / base - 1, 1e-6)
    c.done()

    if perf["risk"]:
        c = Check(where, "Risk measures, falls from the peak and monthly returns")
        r, level, peak, falls = perf["risk"], [1 + x for x in index], 1.0, []
        for x in level:
            peak = max(peak, x)
            falls.append(x / peak - 1)
        for a, b, d in zip(perf["drawdown"], falls, perf["days"]):
            c.same(f"fall {d}", a, b, 1e-5)
        c.same("largest fall", r["max_drawdown"], min(falls), 1e-5)
        c.same("its lowest day", r["trough"], perf["days"][falls.index(min(falls))])
        # Days with nothing invested aren't risk
        c.same("best day", r["best_day"][0], max(returns), 1e-5)
        c.same("worst day", r["worst_day"][0], min(returns), 1e-5)
        months = defaultdict(lambda: 1.0)
        for d, x in zip(calendar[begin:], returns):
            months[(d.year, d.month)] *= 1 + x
        for year, y in perf["monthly"].items():
            for m, v in enumerate(y["months"], 1):
                if v is not None:
                    c.same(f"month {year}-{m}", v, months[(int(year), m)] - 1, 1e-5)
            c.same(f"year {year}", y["total"], math.prod(v for (a, _), v in months.items() if a == int(year)) - 1, 1e-5)
        c.same("positive months", r["positive_months"], sum(v > 1 for v in months.values()))
        if view != "Balanz":
            spy = Line(cache["bench:SPY"])
            market = [spy(calendar[i]) / spy(calendar[i - 1] if i else calendar[0]) - 1 for i in range(begin, len(calendar))]
            daily_free = 0.04 / 252
            vol = deviation(returns) * math.sqrt(252)
            mean = sum(returns) / len(returns)
            down = math.sqrt(sum(min(x - daily_free, 0) ** 2 for x in returns) / len(returns)) * math.sqrt(252)
            mm = sum(market) / len(market)
            cov = sum((a - mean) * (b - mm) for a, b in zip(returns, market)) / (len(returns) - 1)
            c.same("volatility", r["volatility"], vol, 0.003)
            c.same("Sharpe", r["sharpe"], (mean - daily_free) * 252 / vol, 0.02)
            c.same("Sortino", r["sortino"], (mean - daily_free) * 252 / down, 0.03)
            c.same("beta", r["beta"], cov / deviation(market) ** 2, 0.01)
            c.same("correlation", r["correlation"], cov / deviation(market) / deviation(returns), 0.01)
            c.same("95% bad day", r["var95"], sorted(returns)[int(0.05 * len(returns))], 0.001)
        c.done()

    c = Check(where, "Open holdings: units, cost, price, value, weight, results")
    groups = defaultdict(list)
    for lot in book.lots:
        groups[lot["asset"]].append(lot)
    c.same("which", sorted(h["key"] for h in shown["holdings"]), sorted(groups))
    for h in shown["holdings"]:
        k, lots = h["key"], groups.get(h["key"], [])
        q, cost = sum(x["qty"] for x in lots), sum(x["cost"] for x in lots)
        quote = lines[k](end) / book.fx(end)
        earned = sum(x["proceeds"] - x["cost"] for x in book.closed if x["asset"] == k)
        paid = sum(e[2] for e in book.income if e[1] == k) - sum(e[2] for e in book.charges if e[1] == k)
        c.same(f"{k} units", h["qty"], q, 1e-6)
        c.same(f"{k} cost", h["cost"], cost)
        c.same(f"{k} average cost", h["average"], cost / q, 1e-5)
        c.same(f"{k} price", h["price"], quote, 1e-6)
        c.same(f"{k} value", h["value"], q * quote)
        c.same(f"{k} weight", h["weight"], q * quote / (total[-1] + book.cash(end)), 1e-6)
        c.same(f"{k} unrealised", h["unrealised"], q * quote - cost)
        c.same(f"{k} total result", h["total"], q * quote - cost + earned + paid)
        previous = lines[k](calendar[-2]) / book.fx(calendar[-2])
        c.same(f"{k} last day", h["day_pct"], quote / previous - 1, 1e-5)
        us = cache.get(f"us:{k}") if kind_of[k] == "CEDEAR" else None
        if us:
            last = max(d for d in us if d <= end.isoformat())
            c.same(f"{k} US share", h["us"]["price"], us[last], 1e-6)
            # At that US price, the units held would be worth exactly what they cost
            c.same(f"{k} worth at its US break-even", q * quote * h["us"]["breakeven"] / us[last], cost)
        else:
            c.same(f"{k} without a US share", h["us"], None)
    c.done()

    c = Check(where, "Where the result came from, per security")
    result = defaultdict(float)
    for k in assets:
        result[k] += worth[k][-1] - (worth[k][begin - 1] if begin else 0)
    for i, k, a, b in late(flows):
        result[k] += b - a
    loose = 0.0
    for sign, entries in ((1, income), (-1, charges)):
        for e in late(entries):
            if e[1]:
                result[e[1]] += sign * e[2]
            else:
                loose += sign * e[2]
    for x in shown["contributions"]:
        if x["key"] in result:
            c.same(x["key"], x["profit"], result[x["key"]], 0.02)
    c.same("cauciones and account fees", sum(x["profit"] for x in shown["contributions"] if x["key"] not in result), loose, 0.02)
    c.same("they add up to the profit", sum(x["profit"] for x in shown["contributions"]), profit, 0.05)
    c.done()

    if view != "Balanz":
        c = Check(where, "Brought from Balanz: units, dates and buy prices")
        for x in shown["carried"]:
            g = [y for y in book.carried if y["asset"] == x["key"]]
            q, cost = sum(y["qty"] for y in g), sum(y["cost"] for y in g)
            c.same(f"{x['key']} units", x["qty"], q, 1e-6)
            c.same(f"{x['key']} buy price", x["average"], cost / q, 1e-5)
            c.same(f"{x['key']} first bought", x["from"], min(y["day"] for y in g).isoformat())
            c.same(f"{x['key']} last bought", x["to"], max(y["day"] for y in g).isoformat())
            c.same(f"{x['key']} price when moved", x["moved_price"], sum(y["worth"] for y in g) / q, 1e-5)
            c.same(f"{x['key']} gain by then", x["gain"], sum(y["worth"] for y in g) - cost)
            c.same(f"{x['key']} result when sold", x["sales"], sum(y["proceeds"] - y["cost"] for y in book.closed if y["asset"] == x["key"] and y["at"] == "Balanz" and y["broker"] == "IEB"))
        c.same("tickers", len(shown["carried"]), len({y["asset"] for y in book.carried}))
        c.done()

    c = Check(where, "Was selling a good call: what each sale would be worth now")
    sales = {k: g for k, g in groups_sold(book, inside).items() if kind_of[k[0]] in ("CEDEAR", "Argentine stock")}
    c.same("sales reviewed", sorted((x["asset"], x["broker"], x["sold"]) for x in shown["hindsight"]), sorted(sales))
    for x in shown["hindsight"]:
        k, sold = x["asset"], date.fromisoformat(x["sold"])
        q, got = (sum(y[n] for y in sales[k, x["broker"], x["sold"]]) for n in ("qty", "proceeds"))
        now = q * after_splits(k, sold) * lines[k](end) / book.fx(end)
        c.same(f"{k} {sold} received", x["proceeds"], got)
        c.same(f"{k} {sold} worth now", x["worth"], now, 0.02)
        c.same(f"{k} {sold} saved by selling", x["saved"], got - now, 0.02)
        us = us_share(k)
        if us:  # a second opinion: the US share must have moved about as much
            moved = lines[k](end) / book.fx(end) * after_splits(k, sold) / (lines[k](sold) / book.fx(sold))
            c.same(f"{k} since {sold} against the US share", moved / (us(end) / us(sold)), 1, 0.12)
    c.done()

    c = Check(where, "Did trading pay off: the same period without selling anything")
    shares = [k for k in assets if kind_of[k] in ("CEDEAR", "Argentine stock")]
    done, never = [x for x in book.trades if x[2] in shares and slot(x[0]) >= begin], shown["never_sold"]
    c.same("there is a comparison", bool(never), any(x[1] == "Sell" for x in done))
    if never:
        price = lambda k: lines[k](end) / (1 if k in dollar else book.fx(end))
        had, cost, put, most = defaultdict(float), defaultdict(float), 0.0, 0.0
        for k in shares:
            if begin and worth[k][begin - 1]:
                had[k], cost[k] = book.units(k, calendar[begin - 1]) * after_splits(k, calendar[begin - 1]), worth[k][begin - 1]
        for d in sorted({x[0] for x in done}):
            bought = [x for x in done if x[0] == d and x[1] == "Buy"]
            spent = sum(u + f for *_, u, f in bought)
            put += spent - sum(u - f for when, side, *_, u, f in done if when == d and side == "Sell")
            for _, _, k, _, q, u, f in bought:  # only what no sale had paid for
                had[k] += q * after_splits(k, d) * max(put - most, 0) / spent
                cost[k] += (u + f) * max(put - most, 0) / spent
            most = max(most, put)
        c.same("made by trading", never["made"], sum(worth[k][-1] - (worth[k][begin - 1] if begin else 0) for k in shares)
               + sum(u - f if side == "Sell" else -u - f for _, side, *_, u, f in done), 0.02)
        c.same("made by never selling", never["kept"], sum(had[k] * price(k) - cost[k] for k in had), 0.02)
        c.same("holdings", sorted(x["asset"] for x in never["holdings"]), sorted(k for k in had if had[k] > 1e-6))
        for x in never["holdings"]:
            c.same(f"{x['asset']} units", x["units"], had[x["asset"]], 1e-6)
            c.same(f"{x['asset']} cost", x["paid"], cost[x["asset"]])
            c.same(f"{x['asset']} worth now", x["worth"], had[x["asset"]] * price(x["asset"]), 0.02)
    c.done()

    if period == "ALL":
        c = Check(where, "What moved it: every holding, every day")
        for i, d in enumerate(calendar):
            mine = defaultdict(float)
            for k in assets:
                mine[k] += worth[k][i] - (worth[k][i - 1] if i else 0.0)
            for j, k, a, b in flows:
                if j == i:
                    mine[k] += b - a
            for sign, entries in ((1, income), (-1, charges)):
                for e in entries:
                    if e[0] == i:
                        mine[e[1] or "no security"] += sign * e[2]
            theirs = defaultdict(float)
            for x in api("day", broker=view, fx=rate, day=d.isoformat())["movers"]:
                k = x["key"] if x["key"] in worth else "no security"
                theirs[k] += x["gain"]
                usa = cache.get(f"us:{k}", {})
                if i and k in worth and d.isoformat() in usa:
                    step = math.prod(f for s, f in cache.get(f"split:us:{k}", {}).items() if calendar[i - 1].isoformat() < s <= d.isoformat())
                    c.same(f"{k} US share on {d}", x["us"], usa[d.isoformat()] * step / Line(usa)(calendar[i - 1]) - 1, 1e-9)
                else:
                    c.same(f"{k} US share on {d}", x["us"], None)
                if x["change"] is not None:
                    before = calendar[i - 1]
                    was, now = (book.usd(lines[k](t), k in dollar, t) for t in (before, d))
                    c.same(f"{k} price on {d}", x["change"], now * after_splits(k, before) / after_splits(k, d) / was - 1, 1e-6)
            for k in {*mine, *theirs}:
                if abs(mine[k]) > 1e-9 or abs(theirs[k]) > 1e-9:
                    c.same(f"{k} on {d}", theirs[k], mine[k])
        c.done()

    if view == "all" and period == "ALL":
        audit_tickers(where, shown, book, lines, result, rate, end, dollar)


def charged_by_broker(book, inside):
    """Costs per broker: trades from the book, everything else straight from the rows."""
    trades, other = defaultdict(list), defaultdict(float)
    for d, _, t, broker, _, u, f in book.trades:
        if inside(d):
            trades[broker, "Shares" if kind_of[t] in ("CEDEAR", "Argentine stock") else kind_of[t]].append((u, f))
    for r in balanz:
        d = day(r["Fecha"])
        if num(r["Gastos"]) and inside(d) and (num(r["Intereses"]) or num(r["Dividendos"])):
            other["Balanz", "Caución costs" if num(r["Intereses"]) else "Dividend fee"] += num(r["Gastos"]) / book.fx(d)
    for m in ieb["IEB_DETALLE_DE_MOVIMIENTOS"]:
        d, amount = day(m["Fecha Conc."] or m["Fecha Liq."]), abs(num(m["Importe en Pesos"]))
        label = {"NDMP": "Monthly fee", "ND": "Other account charge", "DIV": "Dividend fee"}.get(m["Comprobante"])
        if label and amount and inside(d):
            other["IEB", label] += amount / book.fx(d)
        if m["Comprobante"] == "CCTE" and inside(d):
            other["IEB", "Caución costs"] += sum(num(r["Total Gastos"]) for r in ieb["IEB_COMISIONES"] if (r["Comprobante"], r["Numero"]) == ("CCTE", m["Numero"])) / book.fx(d)
    return {"trades": trades, "other": other}


def groups_sold(book, inside):
    out = defaultdict(list)
    for x in book.closed:
        if inside(x["sold"]):
            out[x["asset"], x["broker"], x["sold"].isoformat()].append(x)
    return out


def us_share(k):
    """The US share's whole history, in today's units, from the ticker charts' own files."""
    saved = HISTORY / f"{k}.json"
    if not saved.exists() and k in kind_of:
        api("history", key=k)  # the tracker downloads it the first time its chart is asked for
    us = json.loads(saved.read_text(encoding="utf-8")).get("us") if saved.exists() else None
    return Line(us) if us else None


def audit_tickers(where, shown, book, lines, result, rate, end, dollar):
    """The Tickers page and each ticker's own window: every purchase and sale, and its chart."""
    done = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0.0]))  # asset -> (day, side, broker) -> units, dollars, cost
    for d, side, t, broker, q, u, f in book.trades:
        for i, v in enumerate((q, u, f)):
            done[t][d, side, broker][i] += v
    c = Check(where, "Tickers page: every security ever traded")
    c.same("which", sorted(x["key"] for x in shown["tickers"]), sorted(done))
    for x in shown["tickers"]:
        k = x["key"]
        for side, count, amount in (("Buy", "buys", "bought"), ("Sell", "sells", "sold")):
            mine = [v for (_, s, _), v in done[k].items() if s == side]
            c.same(f"{k} {count}", x[count], len(mine))
            c.same(f"{k} {amount}", x[amount], sum(v[1] for v in mine))
        c.same(f"{k} first", x["first"], min(d for d, _, _ in done[k]).isoformat())
        c.same(f"{k} last", x["last"], max(d for d, _, _ in done[k]).isoformat())
        c.same(f"{k} held", x["held"], book.units(k, end), 0.02)
        c.same(f"{k} result", x["result"], result[k], 0.02)
        if kind_of[k] in ("CEDEAR", "Argentine stock"):
            # The same dollars in the S&P 500, from each purchase to the sale of those units
            spy = Line(cache["bench:SPY"])
            index = sum(y["cost"] * (spy(y["sold"]) / spy(y["bought"]) - 1) for y in book.closed if y["asset"] == k)
            index += sum(y["cost"] * (spy(end) / spy(y["day"]) - 1) for y in book.lots if y["asset"] == k)
            c.same(f"{k} in the S&P 500", x["index"], index)
            c.same(f"{k} against the S&P 500", x["ahead"], result[k] - index, 0.02)
        else:
            c.same(f"{k} isn't compared", x["ahead"], None)
    c.done()

    c, p = Check(where, "Each ticker's window: purchases, sales, moves and splits"), Check(where, "Each ticker's chart: prices, and your trades on the line")
    for k in sorted(done):
        window, long_us = api("asset", key=k, fx=rate), us_share(k) if kind_of[k] == "CEDEAR" else None
        ops, hours = window["operations"], HERE / "data" / "moments" / f"{k}.json"
        hours = json.loads(hours.read_text(encoding="utf-8")) if long_us and hours.exists() else {}
        theirs = {(date.fromisoformat(o["day"]), o["side"], o["broker"]): o for o in ops if o["side"] in ("Buy", "Sell")}
        c.same(f"{k} which", sorted(theirs), sorted(done[k]))
        for key, (q, u, f) in done[k].items():
            o, name = theirs.get(key), f"{k} {key[0]} {key[1]}"
            if not o:
                continue
            c.same(f"{name} units", o["qty"], q, 1e-6)
            c.same(f"{name} amount", o["usd"], u)
            c.same(f"{name} cost", o["fee"], f)
            c.same(f"{name} price", o["price"], u / q, 1e-6)
            us = cache.get(f"us:{k}") if kind_of[k] == "CEDEAR" else None
            closed = max((d for d in us or () if d <= key[0].isoformat()), default=None)
            c.same(f"{name} US share's day", o["us"] and o["us"]["day"], closed)
            if closed:
                later = math.prod(f for s, f in cache.get(f"split:us:{k}", {}).items() if s > key[0].isoformat())
                c.same(f"{name} US share", o["us"]["price"], us[closed] / later, 1e-6)
                # Where the share was when you traded: your peso price times that day's link between the two
                pesos, link, local = u / q * book.fx(key[0]), hours.get(key[0].isoformat()), cache.get(f"ba:{k}", {}).get(key[0].isoformat())
                fits = (k, *key[:2]) not in IN_DOLLARS and link and link[1] * 0.995 <= pesos <= link[2] * 1.005
                c.same(f"{name} US share when you traded", o["us"]["then"], pesos * link[0] / later if fits else None, 1e-6)
                if fits and local and closed == key[0].isoformat():
                    c.same(f"{name} hourly prices against the closes", link[0] / (us[closed] / local), 1, 0.05)
                if long_us:  # downloaded apart from the daily prices, already in today's shares
                    c.same(f"{name} US share in the long history", o["us"]["price"] / long_us(key[0]), 1, 0.001)
            if key[1] == "Sell":
                g = [y for y in book.closed if (y["asset"], y["sold"], y["broker"]) == (k, key[0], key[2])]
                c.same(f"{name} result", o["pnl"], sum(y["proceeds"] - y["cost"] for y in g))
        for i, o in enumerate(ops):
            if i + 1 == len(ops) or ops[i + 1]["day"] != o["day"]:
                c.same(f"{k} held after {o['day']}", o["after"], book.units(k, date.fromisoformat(o["day"])), 0.02)
        # Your own prices back the US ones: a CEDEAR is always worth about the same part of a share
        parts = [o["us"]["price"] / o["price"] * math.prod(f for t, s, f in SPLITS if t == k and s > d) for (d, _, _), o in theirs.items() if o["us"]]
        c.same(f"{k} US share against your prices", max((abs(x / statistics.median(parts) - 1) for x in parts), default=0), 0, 0.08)
        c.same(f"{k} moved to IEB", sum(o["qty"] for o in ops if o["side"] == "Moved"), sum(y["qty"] for y in book.carried if y["asset"] == k), 1e-6)
        c.same(f"{k} splits", [(o["day"], o["factor"]) for o in ops if o["side"] == "Split"], [(d.isoformat(), f) for t, d, f in SPLITS if t == k])

        past = api("history", key=k, fx=rate)
        price = {date.fromisoformat(d): v for d, v in zip(past["days"], past["price"])}
        today_units = lambda d: math.prod(f for s, f in past["splits"] if d < date.fromisoformat(s))
        own = [date.fromisoformat(past[x]) for x in ("own_from", "own_to")]
        p.same(f"{k} days in order", past["days"], sorted(set(past["days"])))
        for d, v in price.items():
            if own[0] <= d <= own[1]:
                p.same(f"{k} {d}", v, book.usd(lines[k](d), k in dollar, d) / today_units(d), 1e-6)
        for (d, side, _), (q, u, _) in done[k].items():
            if kind_of[k] != "Fund" and d in price:
                p.same(f"{k} {side} {d} against the line", u / q / today_units(d) / price[d], 1, 0.1)
        # Your average cost on any day, from the lots held that night
        since = {date.fromisoformat(x["day"]): x for x in window["averages"]}
        mine = [(y["day"], date.max, y["cost"]) for y in book.lots if y["asset"] == k] + [(y["bought"], y["sold"], y["cost"]) for y in book.closed if y["asset"] == k]
        c.same(f"{k} days its average cost changed", sorted(since), sorted({d for a, b, _ in mine for d in (a, b)} - {date.max}))
        for d, x in since.items():
            held = book.units(k, d)
            c.same(f"{k} held on {d}", x["units"], held, 0.02)
            c.same(f"{k} average cost on {d}", x["average"], sum(y for a, b, y in mine if a <= d < b) / held / today_units(d) if held > 0.02 else None, 1e-5)
        p.same(f"{k} indexes beside it", sorted(past["indexes"]), sorted(n for n, fund in (("S&P 500", "SPY"), ("Nasdaq 100", "QQQ"))
                                                                          if kind_of[k] in ("CEDEAR", "Argentine stock") and fund != k))
        for name, fund, times in (("S&P 500", "SPY", 10), ("Nasdaq 100", "QQQ", 41.1)):  # how many shares of the fund make the index
            # The line drawn beside it must move like the fund's own price
            ours = {d: v for d, v in zip(price, past["indexes"].get(name, [])) if d >= own[0]}
            share = us_share(fund)
            # Each file is saved on its own day, so only up to the last day both have
            both = {d: v for d, v in ours.items() if share and d <= max(share.v)}
            for d, v in both.items():
                p.same(f"{k} {name} value {d}", v / share(d) / times, 1, 0.02)
                p.same(f"{k} {name} line {d}", v / both[max(both)] / (share(d) / share(max(both))), 1, 0.01)
        # Decades back, a CEDEAR's chart must keep the same ratio to the US share
        saved = HISTORY / f"{k}.json"
        us = json.loads(saved.read_text(encoding="utf-8")).get("us") if saved.exists() else None
        if us:
            ratios = sorted(price[date.fromisoformat(d)] / v for d, v in us.items() if date.fromisoformat(d) in price)
            usual, n = ratios[len(ratios) // 2], len(ratios)
            p.same(f"{k} days off the US share", sum(abs(r / usual - 1) > 0.2 for r in ratios), 0)
            p.same(f"{k} usual gap to the US share", (ratios[n * 99 // 100] - ratios[n // 100]) / usual, 0, 0.15)
    c.done()
    p.done()


def main():
    spreadsheet_checks()
    quick = "--quick" in sys.argv
    only = [r for r in ("ccl", "mep") if r in sys.argv]
    views = [v for v in ("IEB", "Balanz", "all") if v in sys.argv]  # to run the parts side by side
    for view in views or (("IEB",) if quick else ("IEB", "Balanz", "all")):
        for rate in only or (("ccl",) if quick else ("ccl", "mep")):
            for period in ("ALL",) if quick or rate != "ccl" else ("ALL", "1Y", "YTD", "6M", "3M", "1M"):
                audit_view(view, rate, period)
    section, compared, wrong = None, 0, 0
    for where, what, count, bad in results:
        if where != section:
            print(f"\n{where}")
            section = where
        print(f"  {'OK  ' if not bad else 'FAIL'} {what}: {count} compared" + (f", {len(bad)} different" if bad else ""))
        for line in bad[:6]:
            print(f"         {line}")
        compared, wrong = compared + count, wrong + len(bad)
    print(f"\n{compared:,} numbers compared, {wrong} different.")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
