"""Reads broker spreadsheets into one common list of transactions.

Every transaction is a Txn in its own currency. Conversion to dollars happens
later, in portfolio.py, using the exchange rate of the transaction's own day.
"""

import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import openpyxl

ASSETS = json.loads(Path(__file__).with_name("assets.json").read_text(encoding="utf-8"))

CEDEAR, STOCK, BOND, FUND, OTHER = "CEDEAR", "Argentine stock", "Bond", "Fund", "Other"
BALANZ, IEB = "Balanz", "IEB"
# Words in IEB's names for government bonds, letras and corporate bonds
BOND_NAME = re.compile(r"(?<!\w)(BONOS?|BONAR|BONCER|BONCAP|BONTES?|BOPREAL|GLOBAL|LETRAS?|LECAPS?|LECER|T[IÍ]TULOS?|OBLIG\w*|O\.?N\.?)(?!\w)")
MONTHLY_FEE = "Monthly fee"


class ImportProblem(Exception):
    """The file can't be used; the message is shown to the user."""


@dataclass
class Txn:
    day: date
    broker: str
    kind: str  # buy, sell, transfer_in, transfer_out, split, income, charge, deposit
    asset: str | None = None
    qty: float = 0.0
    amount: float = 0.0  # in `ccy`; for buys and sells it's before fees
    ccy: str = "ARS"
    fee: float = 0.0  # commissions and taxes on a buy or sell, in `fee_ccy`
    fee_ccy: str = "ARS"
    price: float | None = None
    ref: str = ""
    lot: int | None = None  # Balanz states which purchase each sale closes
    label: str = ""


@dataclass
class Ledger:
    txns: list = field(default_factory=list)
    assets: dict = field(default_factory=dict)  # key -> {ticker, name, type, sector, ccy}
    anchors: dict = field(default_factory=lambda: defaultdict(dict))  # key -> {day: price}
    dollar_prices: dict = field(default_factory=lambda: defaultdict(dict))  # the same, from trades in dollars of something quoted in pesos
    marks: dict = field(default_factory=lambda: defaultdict(dict))  # closing prices IEB prints
    warnings: list = field(default_factory=list)
    sources: list = field(default_factory=list)  # what each file covers
    # IEB prints these; they are used to verify the result
    snapshots: dict = field(default_factory=dict)  # day -> {asset: units}, {"cash": ars, "total": ars}
    cash: list = field(default_factory=list)  # (day, ars, usd) IEB cash movements
    opening_cash: tuple = (0.0, 0.0)
    # Exchange rates printed in the files, only used when none can be downloaded
    rates: dict = field(default_factory=lambda: {"ccl": {}, "mep": {}})

    def asset(self, key, name, kind, ccy="ARS"):
        if key not in self.assets:
            known = ASSETS.get(key, {})
            self.assets[key] = {
                "key": key, "ticker": key if len(key) <= 8 else "", "type": kind, "ccy": ccy,
                "name": known.get("name") or name,
                "sector": known.get("sector") or {FUND: "Funds", BOND: "Bonds"}.get(kind, "Unclassified")}
        return key


def _day(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    for pattern in ("%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(text[:10], pattern).date()
        except ValueError:
            pass
    return None


def _rows(ws):
    """Rows as dicts keyed by header, so column order doesn't matter."""
    rows = ws.iter_rows(values_only=True)
    header = [str(c).strip() if c is not None else "" for c in next(rows, [])]
    return header, [dict(zip(header, r)) for r in rows if any(c is not None for c in r)]


def _num(value):
    if value is None or value == "":
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    raise ImportProblem(f"Expected a number but found {value!r}.")


def detect(path):
    """Which broker a workbook comes from."""
    try:
        wb = openpyxl.load_workbook(path, read_only=True)
    except Exception:
        raise ImportProblem("This isn't a readable .xlsx file.")
    names = set(wb.sheetnames)
    wb.close()
    if "resultados_por_realizado" in names:
        return BALANZ
    if "IEB_DETALLE_DE_MOVIMIENTOS" in names:
        return IEB
    raise ImportProblem("Not recognised. Use an IEB \"Resumen de Cuenta\" PDF, the Balanz results export, or a workbook made by ieb-converter.")


def load(files):
    """files: [(path, display name)] -> Ledger with every broker combined."""
    ledger = Ledger()
    by_broker = defaultdict(list)
    for path, name in files:
        by_broker[detect(path)].append((path, name))
    if by_broker[BALANZ]:
        _load_balanz(ledger, by_broker[BALANZ])
    if by_broker[IEB]:
        _load_ieb(ledger, by_broker[IEB])
    ledger.txns.sort(key=lambda t: t.day)
    return ledger


# ── Balanz ───────────────────────────────────────────────────────────────────

BALANZ_TYPES = {"cedears": CEDEAR, "acciones": STOCK, "fondos": FUND}
BALANZ_REQUIRED = {"Cantidad", "Fecha", "FechaCompra", "Gastos", "Moneda Compra", "Moneda Venta",
                   "Operacion Compra", "Operacion Venta", "Precio Compra", "PrecioVenta", "Ticker",
                   "Tipo", "Tipo Movimiento", "Dividendos", "Intereses"}


def _is_usd(currency):
    return "lar" in str(currency or "").lower()  # Dólares, Dólares C.V. 7000


def _load_balanz(ledger, files):
    # The same row can appear in overlapping exports, and twice in one export when
    # an order filled in equal parts: keep the largest count seen in any one file.
    counts, order = Counter(), {}
    for path, name in files:
        wb = openpyxl.load_workbook(path, read_only=True)
        header, rows = _rows(wb["resultados_por_realizado"])
        missing = BALANZ_REQUIRED - set(header)
        if missing:
            raise ImportProblem(f"{name}: the Balanz sheet has no column {', '.join(sorted(missing))}.")
        if "resultados_por_lotes_finales" in wb.sheetnames:
            final_header, final_rows = _rows(wb["resultados_por_lotes_finales"])
            if final_rows:
                if BALANZ_REQUIRED - {"Fecha", "PrecioVenta"} <= set(final_header):
                    rows += [dict(r, **{"Tipo Movimiento": "No Realizado"}) for r in final_rows]
                else:
                    ledger.warnings.append(f"{name}: open Balanz lots were found in a layout this app doesn't know yet. "
                                           "They are not included.")
        seen = Counter()
        for r in rows:
            key = tuple(str(r.get(c)) for c in header)
            seen[key] += 1
            order.setdefault(key, r)
        counts |= seen
        days = [d for r in rows for d in (_day(r["Fecha"]), _day(r["FechaCompra"])) if d]
        ledger.sources.append({"file": name, "broker": BALANZ, "rows": len(rows),
                               "from": min(days, default=None), "to": max(days, default=None)})
        wb.close()

    lot = 0
    for key, r in order.items():
        for _ in range(counts[key]):
            lot += 1
            _balanz_row(ledger, r, lot)


def _balanz_row(ledger, r, lot):
    ticker, kind_text = str(r["Ticker"] or "").strip(), str(r["Tipo"] or "").strip().lower()
    kind = BALANZ_TYPES.get(kind_text) or (BOND if "bono" in kind_text or "corporativ" in kind_text or "oblig" in kind_text
                                           else None)
    day, bought, qty = _day(r["Fecha"]), _day(r["FechaCompra"]), _num(r["Cantidad"])
    movement = str(r["Tipo Movimiento"] or "")
    buy_op, sell_op = str(r["Operacion Compra"] or ""), str(r["Operacion Venta"] or "")
    gastos = _num(r["Gastos"])
    for when, leg in ((bought, "Compra"), (day, "Venta")):
        for name, column in (("ccl", "CCL"), ("mep", "MEP")):
            rate = _num(r.get(f"Operacion{leg}Dolar{column}"))
            if when and rate:
                ledger.rates[name][when] = rate
    buy_ccy, sell_ccy = ("USD" if _is_usd(r[c]) else "ARS" for c in ("Moneda Compra", "Moneda Venta"))

    asset = None
    if kind_text != "efectivo":
        if kind is None:
            kind = OTHER
            ledger.warnings.append(f"Balanz: {ticker} has an unknown type ({r['Tipo']}); shown as Other.")
        asset = ledger.asset(ticker, str(r["Descripcion"] or ticker).strip(), kind, buy_ccy if kind == FUND else "ARS")

    for column, label in (("Cupones", "Coupon"), ("Dividendos", "Dividend"), ("Intereses", "Interest")):
        amount = _num(r.get(column))
        if amount:
            ledger.txns.append(Txn(day, BALANZ, "income", asset, amount=amount, ccy=sell_ccy, ref=sell_op,
                                   label=label if asset else "Caución interest"))
            # On dividends Balanz fills Gastos with the peso value of the dividend
            # itself, not with a cost (checked against its monthly statement).
            if gastos and column == "Intereses":
                ledger.txns.append(Txn(day, BALANZ, "charge", asset, amount=gastos, ref=sell_op, label="Caución costs"))
    if _num(r.get("MTMFuturos")):
        ledger.warnings.append(f"Balanz: futures result on {day:%d/%m/%Y} is not supported and was left out.")
    if qty <= 0 or not bought:
        return

    buy_price, sell_price = _num(r["Precio Compra"]), _num(r["PrecioVenta"])
    is_open, moved_out = movement == "No Realizado", "Transferencia Externa" in sell_op
    # Gastos covers both legs in pesos; a lot that wasn't sold only paid the first.
    share = 1.0
    if not is_open and not moved_out:
        share = 0.0 if "Transferencia Externa" in buy_op else 0.5
        if buy_ccy == sell_ccy and share:
            share = buy_price / (buy_price + sell_price) if buy_price + sell_price else 0.5
    buy_fee, sell_fee = gastos * share, gastos * (1 - share)
    ledger.txns.append(Txn(bought, BALANZ, "buy", asset, qty, qty * buy_price, buy_ccy, buy_fee,
                           price=buy_price, ref=buy_op, lot=lot))
    _anchor(ledger, asset, bought, buy_price, buy_ccy)
    if is_open:
        return
    ledger.txns.append(Txn(day, BALANZ, "transfer_out" if moved_out else "sell", asset, qty, qty * sell_price,
                           sell_ccy, sell_fee, price=sell_price, ref=sell_op, lot=lot))
    _anchor(ledger, asset, day, sell_price, sell_ccy)


def _anchor(ledger, asset, day, price, ccy):
    """Prices seen in the files: they validate market data and stand in for it."""
    if asset and price and ledger.assets[asset]["ccy"] == ccy:
        ledger.anchors[asset][day] = price
    elif asset and price and ccy == "USD":
        ledger.dollar_prices[asset][day] = price


def _unit_price(price, qty, amount):
    """Bonds may be printed per 100 units; the amount always tells the price of one."""
    exact = abs(amount / qty) if qty else 0.0
    return exact if exact and abs(price / exact - 1) > 0.02 else price


# ── IEB (workbook made by ieb-converter) ─────────────────────────────────────

IEB_SHEETS = {
    "summary": "RESUMEN", "deposits": "IEB_INCREMENTOSDECREMENTOS_DE_L", "moves": "IEB_DETALLE_DE_MOVIMIENTOS",
    "positions": "IEB_POSICIONES", "units": "IEB_MOVIMIENTOS_POR_ESPECIE", "fees": "IEB_COMISIONES", "cash": "IEB_SALDOS"}
IEB_CASH_IN_OUT = {"COBW", "COUW", "PAGW", "PAUW"}
FUND_BUY, FUND_SELL = {"LSFW", "LSUW"}, {"LRFW", "LRUW"}
IEB_KNOWN = {"CPRA", "VTAS", "DIV", "DETR", "EGAJ", "NCCD", "ND", "NDMP", "CCCD", "CCTE"} | IEB_CASH_IN_OUT | FUND_BUY | FUND_SELL


def _load_ieb(ledger, files):
    books = []
    for path, name in files:
        wb = openpyxl.load_workbook(path, read_only=True)
        missing = [s for s in IEB_SHEETS.values() if s not in wb.sheetnames]
        if missing:
            raise ImportProblem(f"{name}: the IEB workbook has no {', '.join(missing)} tab. Create it with ieb-converter.")
        data = {k: _rows(wb[s])[1] for k, s in IEB_SHEETS.items()}
        doubts = [r for r in _rows(wb["CONTROLES"])[1] if r["Estado"] != "OK"] if "CONTROLES" in wb.sheetnames else []
        ledger.warnings += [f"{name}: ieb-converter says to review this: {r['Control']}. {r['Detalle'] or ''}".strip() for r in doubts]
        wb.close()
        periods = [(_day(r["Desde"]), _day(r["Hasta"])) for r in data["summary"]]
        if not periods:
            raise ImportProblem(f"{name}: the RESUMEN tab is empty.")
        data["from"], data["to"] = min(p[0] for p in periods), max(p[1] for p in periods)
        books.append(data)
        ledger.sources.append({"file": name, "broker": IEB, "rows": len(data["moves"]), "from": data["from"], "to": data["to"]})
    books.sort(key=lambda b: (b["to"], b["from"]))  # the most recent workbook wins on overlaps

    voucher = lambda r: (str(r.get("Fecha Liq.") or r.get("Fecha")), r["Comprobante"], r["Numero"])

    # Funds get renamed. Where files overlap, the same voucher shows both names: keep the newest
    names, latest = {}, {}
    for b in books:
        for r in b["moves"]:
            if r["Comprobante"] in FUND_BUY | FUND_SELL:
                before = latest.get(voucher(r))
                if before and before != r["Especie"]:
                    names = {old: r["Especie"] if new == before else new for old, new in names.items()}
                    names[before] = r["Especie"]
                    names.pop(r["Especie"], None)
                latest[voucher(r)] = r["Especie"]
    for b in books:
        for r in b["moves"] + b["units"] + b["positions"]:
            r["Especie"] = names.get(r["Especie"], r["Especie"])

    def merged(sheet, key):
        groups = {}
        for b in books:
            fresh = defaultdict(list)
            for r in b[sheet]:
                fresh[key(r)].append(r)
            groups.update(fresh)
        return [r for rows in groups.values() for r in rows]

    moves, units = merged("moves", voucher), merged("units", voucher)
    deposits = merged("deposits", voucher)
    fees, traded = {}, {}
    for r in merged("fees", voucher):
        fees[r["Comprobante"], r["Numero"]] = _num(r["Total Gastos"])
        traded[r["Comprobante"], r["Numero"]] = abs(_num(r.get("Importe")))
    positions = merged("positions", lambda r: str(r["Fecha"]))
    balances = merged("cash", lambda r: (str(r["Fecha"]), r["Tipo"]))
    trade_day = lambda r: _day(r["Fecha Conc."]) or _day(r["Fecha Liq."])

    covered = None
    for b in sorted(books, key=lambda b: b["from"]):
        if covered and (b["from"] - covered).days > 1:
            ledger.warnings.append(f"IEB: no file covers the days between {covered:%d/%m/%Y} and {b['from']:%d/%m/%Y}.")
        covered = max(covered, b["to"]) if covered else b["to"]
    start = min(b["from"] for b in books)

    # IEB's own snapshots, for the checks
    for r in positions:
        snap = ledger.snapshots.setdefault(_day(r["Fecha"]), {"units": {}, "cash": 0.0, "total": 0.0, "usd": 0.0})
        snap["total"] += _num(r["Importe en Pesos"])
        snap["usd"] += _num(r.get("Importe en Dolares"))
        if r["Grupo"] == "CASH":
            snap["cash"] += _num(r["Importe en Pesos"])
            continue
        is_fund = "FONDO" in str(r["Grupo"] or "").upper()
        key = _ieb_asset(ledger, r["Especie"], is_fund, "DOLAR" in str(r["Grupo"] or "").upper(), f"{r['Grupo']} {r.get('Detalle')}")
        qty, price = _num(r["Cantidad"]), _num(r["Precio"])
        snap["units"][key] = snap["units"].get(key, 0.0) + qty
        price = price / 1000 if is_fund else _unit_price(price, qty, _num(r["Importe en Pesos"]))
        ledger.anchors[key][_day(r["Fecha"])] = price
        ledger.marks[key][_day(r["Fecha"])] = price

    # A file that starts mid-history opens with holdings whose cost isn't stated.
    opening = [r for r in balances if r["Tipo"] == "Saldo inicial" and _day(r["Fecha"]) == start]
    if opening:
        ledger.opening_cash = (_num(opening[0]["Saldo en Pesos"]), _num(opening[0]["Saldo USD"]))
    first = ledger.snapshots.get(start)
    if first and first["units"]:
        ledger.warnings.append(f"IEB: history starts on {start:%d/%m/%Y} with holdings already open. Their value that day is "
                               "used as their cost. Import an earlier statement for the real cost.")
        for key, qty in first["units"].items():
            price = ledger.anchors[key][start]
            ledger.txns.append(Txn(start, IEB, "buy", key, qty, qty * price, ledger.assets[key]["ccy"], price=price,
                                   label="Opening position"))

    stated = {(r["Comprobante"], r["Numero"]): r for r in deposits}
    dividend_payer, cauciones = {}, []
    # Movements of a kind not seen yet still count: with units they're a purchase or a sale (a bond
    # that matures, say), and money alone is what a security paid or charged. Always with a warning.
    is_dollars = lambda r: str(r["Especie"]).startswith("DOLARUSA")
    new = [r for r in units if r["Comprobante"] not in IEB_KNOWN]
    new_units = {(r["Comprobante"], r["Numero"]): _num(r["Cantidad"]) for r in new if not is_dollars(r)}
    counted, payer = set(), {}
    unknown = lambda ref, day, what: ledger.warnings.append(
        f"IEB: {ref} on {day:%d/%m/%Y} is a kind of movement this app doesn't know. It was counted as {what}; check it on your statement.")

    for r in moves:
        code, number, day = r["Comprobante"], r["Numero"], trade_day(r)
        ars, usd = _num(r["Importe en Pesos"]), _num(r["Importe USD"])
        ledger.cash.append((day, ars, usd))
        amount, ccy, qty = abs(usd or ars), "USD" if usd else "ARS", abs(_num(r["Cantidad"]))
        ref = f"{code} {number}"
        traded_units = new_units.get((code, number), 0.0) if amount else 0.0
        if code in ("CPRA", "VTAS") or code in FUND_BUY | FUND_SELL or traded_units:
            is_fund = code in FUND_BUY | FUND_SELL
            key = _ieb_asset(ledger, r["Especie"], is_fund, ccy == "USD")
            fee = fees.get((code, number), 0.0)
            if code in ("CPRA", "VTAS") and traded.get((code, number)):
                # IEB's "Total Gastos" leaves out the post-trade rights. The real cost is the
                # difference between the amount traded and the cash that moved.
                fee = abs(amount - traded[code, number])
            buying = code == "CPRA" or code in FUND_BUY or traded_units > 0
            if traded_units:
                qty = abs(traded_units)
                counted.add((code, number))
                unknown(ref, day, f"a {'purchase' if buying else 'sale'} of {key}")
            # IEB's amounts already include costs; the price shown is before them
            gross = amount - fee if buying else amount + fee
            ledger.txns.append(Txn(day, IEB, "buy" if buying else "sell", key, qty, gross, ccy, fee, price=gross / qty, ref=ref))
            prices = ledger.anchors if ccy == ledger.assets[key]["ccy"] else ledger.dollar_prices if ccy == "USD" else None
            if prices is not None:
                prices[key].setdefault(day, gross / qty)
        elif code == "DIV":
            dividend_payer[number] = _ieb_asset(ledger, r["Especie"], False)
            if amount:
                ledger.txns.append(Txn(day, IEB, "charge", dividend_payer[number], amount=amount, ccy=ccy, ref=ref, label="Dividend fee"))
        elif code in ("ND", "NDMP"):
            # NDMP is a fixed fee for each month with trades. The statement doesn't explain ND.
            ledger.txns.append(Txn(day, IEB, "charge", amount=amount, ccy=ccy, ref=ref, label=MONTHLY_FEE if code == "NDMP" else "Other account charge"))
        elif code in ("CCCD", "CCTE"):
            cauciones.append((day, number, code, amount, ccy))
        elif code in IEB_CASH_IN_OUT:
            # Taken from the movements: IEB sometimes omits one from its deposits table
            ledger.txns.append(Txn(day, IEB, "deposit", amount=amount if code.startswith("CO") else -amount, ccy=ccy, ref=ref))
        elif code not in IEB_KNOWN and r["Especie"] and not is_dollars(r):
            key = payer[code, number] = _ieb_asset(ledger, r["Especie"], False)
            if amount:
                received = (usd or ars) > 0
                if received and usd:
                    counted.add((code, number))
                ledger.txns.append(Txn(day, IEB, "income" if received else "charge", key, amount=amount, ccy=ccy, ref=ref,
                                       label="Coupon" if received else "Other account charge"))
                unknown(ref, day, f"{'income from' if received else 'a charge on'} {key}")
        elif code != "NCCD":  # NCCD: dividend dollars reaching the cash account, already counted
            ledger.warnings.append(f"IEB: movement {ref} on {day:%d/%m/%Y} is of an unknown kind and was left out of the results.")

    # A caución is money lent (CCCD) and returned with interest (CCTE)
    lent = []
    for day, number, code, amount, ccy in sorted(cauciones, key=lambda c: (c[0], c[1])):
        if code == "CCCD":
            lent.append((amount, number))
        elif lent:
            principal, _ = lent.pop(0)
            cost = fees.get((code, number), 0.0)
            ledger.txns.append(Txn(day, IEB, "income", amount=amount - principal + cost, ccy=ccy, ref=f"CCTE {number}", label="Caución interest"))
            if cost:
                ledger.txns.append(Txn(day, IEB, "charge", amount=cost, ccy=ccy, ref=f"CCTE {number}", label="Caución costs"))
        else:
            ledger.warnings.append(f"IEB: caución CCTE {number} has no matching start; its interest was left out.")
    for amount, number in lent:
        ledger.warnings.append(f"IEB: caución CCCD {number} hasn't been returned yet.")

    for r in units:
        code, number, day, qty = r["Comprobante"], r["Numero"], trade_day(r), _num(r["Cantidad"])
        name, ref = str(r["Especie"]), f"{code} {number}"
        if name.startswith("DOLARUSA"):
            if code == "DIV" and qty > 0:
                paid_by = dividend_payer.get(number)
                if not paid_by:
                    ledger.warnings.append(f"IEB: dividend {number} doesn't say which holding paid it.")
                ledger.txns.append(Txn(day, IEB, "income", paid_by, amount=qty, ccy="USD", ref=ref, label="Dividend"))
            elif code not in IEB_KNOWN and (code, number) not in counted:
                key = payer.get((code, number))
                ledger.txns.append(Txn(day, IEB, "income" if qty > 0 else "charge", key, amount=abs(qty), ccy="USD", ref=ref,
                                       label="Coupon" if qty > 0 else "Other account charge"))
                unknown(ref, day, ("income" if qty > 0 else "a charge") + (f" from {key}" if key else ""))
            continue
        if code in ("CPRA", "VTAS") or code in FUND_BUY | FUND_SELL or (code, number) in counted:
            continue
        key = _ieb_asset(ledger, name, False)
        if code == "DETR":
            deposit = stated.get((code, number), {})
            price = _num(deposit.get("Precio")) or _num(r["Precio"])
            price = _unit_price(price, qty, _num(deposit.get("Importe en Pesos")))
            ledger.txns.append(Txn(day, IEB, "transfer_in" if qty > 0 else "transfer_out", key, abs(qty), abs(qty) * price,
                                   price=price, ref=ref))
            ledger.anchors[key].setdefault(day, price)
        elif code == "DIV" and qty > 0 and not _num(r["Precio"]) and _num(r["Saldo"]) > qty:
            # New units at no cost: a split or CEDEAR ratio change. qty holds the factor.
            ledger.txns.append(Txn(day, IEB, "split", key, _num(r["Saldo"]) / (_num(r["Saldo"]) - qty), ref=ref))
        else:
            ledger.warnings.append(f"IEB: {ref} changed the units of {key} in a way this app doesn't know.")


def _ieb_asset(ledger, especie, is_fund, usd=False, about=""):
    name = " ".join(str(especie).split())
    if is_fund:
        return ledger.asset(name, name, FUND, "USD" if usd else "ARS")
    ticker = name.split()[0].upper()
    if ticker in ledger.assets:
        return ticker
    kind = ASSETS.get(ticker, {}).get("type") or (
        CEDEAR if "CEDEAR" in name.upper() else BOND if BOND_NAME.search(f"{name} {about}".upper()) else OTHER)
    return ledger.asset(ticker, name, kind)
