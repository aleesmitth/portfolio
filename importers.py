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
from openpyxl.utils.datetime import from_excel

ASSETS = json.loads(Path(__file__).with_name("assets.json").read_text(encoding="utf-8"))

CEDEAR, STOCK, BOND, FUND, OTHER = "CEDEAR", "Argentine stock", "Bond", "Fund", "Other"
BALANZ, IEB = "Balanz", "IEB"
# Words in IEB's names for government bonds, letras and corporate bonds
BOND_NAME = re.compile(r"(?<!\w)(BONOS?|BONAR|BONCER|BONCAP|BONTES?|BOPREAL|GLOBAL|LETRAS?|LECAPS?|LECER|T[IÍ]TULOS?|OBLIG\w*|O\.?N\.?)(?!\w)")
MONTHLY_FEE = "Monthly fee"
MOST_COST = 0.05  # a trade that seems to cost more than this was read wrong
DUST = 1e-6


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
    balances: list = field(default_factory=list)  # (day, ars, usd) cash at the end of a day
    units_after: dict = field(default_factory=dict)  # (asset, day) -> units after that day's movements
    unexplained: dict = field(default_factory=dict)  # currency -> cash that moved without a transaction to explain it
    pdfs: dict = field(default_factory=dict)  # file -> what the converter found that doesn't add up in it
    no_costs: list = field(default_factory=list)  # purchases and sales missing from IEB's list of costs
    result: dict = field(default_factory=dict)  # what the user put in and earned, by IEB's own account
    read: Counter = field(default_factory=Counter)  # what each Balanz row was counted as
    cash: list = field(default_factory=list)  # (day, ars, usd) IEB cash movements
    opening_cash: tuple = (0.0, 0.0)
    apart: list = field(default_factory=list)  # (day, usd) dividends IEB holds until they reach the cash account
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
    if isinstance(value, (int, float)) and 20000 < value < 80000:
        return from_excel(value).date()  # a date without its format is a count of days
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


BALANZ_MONEY = ("Cupones", "Dividendos", "Intereses")
USD_NAME, ARS_NAME = re.compile(r"d[oó]lar|usd|u\$s|us\$", re.I), re.compile(r"peso|ars|^\$?$", re.I)


def _is_usd(currency):
    return bool(USD_NAME.search(str(currency or "")))  # Dólares, Dólares C.V. 7000


def _same_row(r):
    """What makes two Balanz rows the same one, however each export writes or orders them."""
    days, numbers = ("Fecha", "FechaCompra"), ("Cantidad", "Gastos", "Precio Compra", "PrecioVenta", *BALANZ_MONEY)
    texts = ("Ticker", "Moneda Compra", "Moneda Venta", "Operacion Compra", "Operacion Venta", "Tipo Movimiento")
    return (*(_day(r.get(c)) or str(r.get(c) or "") for c in days), *(round(_num(r.get(c)), 6) for c in numbers),
            *(" ".join(str(r.get(c) or "").split()) for c in texts))


def _load_balanz(ledger, files):
    # The same row can appear in overlapping exports, and twice in one export when
    # an order filled in equal parts: keep the largest count seen in any one file.
    counts, order, open_lots = Counter(), {}, []
    for at, (path, name) in enumerate(files):
        wb = openpyxl.load_workbook(path, read_only=True)
        header, rows = _rows(wb["resultados_por_realizado"])
        missing = BALANZ_REQUIRED - set(header)
        if missing:
            raise ImportProblem(f"{name}: the Balanz sheet has no column {', '.join(sorted(missing))}.")
        final = None
        if "resultados_por_lotes_finales" in wb.sheetnames:
            final_header, final = _rows(wb["resultados_por_lotes_finales"])
            if final and not BALANZ_REQUIRED - {"Fecha", "PrecioVenta"} <= set(final_header):
                ledger.warnings.append(f"{name}: open Balanz lots were found in a layout this app doesn't know yet. "
                                       "They are not included.")
                final = None
            final = final and [dict(r, **{"Tipo Movimiento": "No Realizado"}) for r in final]
        seen = Counter()
        for r in rows:
            key = _same_row(r)
            seen[key] += 1
            order.setdefault(key, r)
        ledger.read["repeated"] += sum((counts & seen).values())
        counts |= seen
        days = [d for r in rows + (final or []) for d in (_day(r.get("Fecha")), _day(r["FechaCompra"])) if d]
        until = max(days, default=None)
        if final is not None and until:
            open_lots.append((until, at, name, final))
        ledger.sources.append({"file": name, "broker": BALANZ, "rows": len(rows) + len(final or []), "from": min(days, default=None), "to": until})
        wb.close()

    # What was open is only true on the day of the export: a newer one says what's left of it
    if open_lots:
        until, _, name, final = max(open_lots, key=lambda x: x[:2])
        for r in final:
            key = _same_row(r)
            counts[key] += 1
            order.setdefault(key, r)
        newer = max(s["to"] for s in ledger.sources if s["to"])
        if final and newer > until:
            ledger.warnings.append(f"Balanz: what you still hold there comes from {name}, which ends on {until:%d/%m/%Y}. "
                                   "A newer file doesn't list it, so something sold since then may be counted twice.")

    lot = 0
    for key, r in order.items():
        for _ in range(counts[key]):
            lot += 1
            _balanz_row(ledger, r, lot)
    lost = [w for w in ledger.warnings if " was left out: " in w]
    if len(lost) > 6:  # the first ones are enough to see what they have in common
        ledger.warnings = [w for w in ledger.warnings if w not in lost[5:]] + [f"Balanz: {len(lost) - 5} more rows were left out too."]


def _balanz_row(ledger, r, lot):
    ticker, kind_text = str(r["Ticker"] or "").strip(), str(r["Tipo"] or "").strip().lower()
    kind = BALANZ_TYPES.get(kind_text) or (BOND if "bono" in kind_text or "corporativ" in kind_text or "oblig" in kind_text
                                           else None)
    day, bought, qty = _day(r["Fecha"]), _day(r["FechaCompra"]), _num(r["Cantidad"])
    movement = str(r["Tipo Movimiento"] or "")
    buy_op, sell_op = str(r["Operacion Compra"] or ""), str(r.get("Operacion Venta") or "")
    gastos = _num(r["Gastos"])
    where = f"Balanz: the row of {ticker or r['Tipo']}" + (f" on {day or bought:%d/%m/%Y}" if day or bought else "")
    for when, leg in ((bought, "Compra"), (day, "Venta")):
        for name, column in (("ccl", "CCL"), ("mep", "MEP")):
            rate = _num(r.get(f"Operacion{leg}Dolar{column}"))
            if when and rate:
                ledger.rates[name][when] = rate
    buy_ccy, sell_ccy = ("USD" if _is_usd(r.get(c)) else "ARS" for c in ("Moneda Compra", "Moneda Venta"))
    for c in ("Moneda Compra", "Moneda Venta"):
        if not _is_usd(r.get(c)) and not ARS_NAME.search(str(r.get(c) or "").strip()):
            ledger.warnings.append(f"{where} is in a currency this app doesn't know ({r[c]}). It was counted as pesos, so check it.")

    asset = None
    if kind_text != "efectivo":
        if kind is None:
            kind = OTHER
            ledger.warnings.append(f"Balanz: {ticker} has an unknown type ({r['Tipo']}); shown as Other.")
        asset = ledger.asset(ticker, str(r["Descripcion"] or ticker).strip(), kind, buy_ccy if kind == FUND else "ARS")

    paid = {c: _num(r.get(c)) for c in BALANZ_MONEY}
    if day is None and (any(paid.values()) or movement != "No Realizado" and qty > 0 and bought):
        ledger.read["left out"] += 1
        ledger.warnings.append(f"{where} was left out: its date can't be read ({r.get('Fecha')!r}).")
        return
    for column, label in zip(BALANZ_MONEY, ("Coupon", "Dividend", "Interest")):
        amount = paid[column]
        if amount:
            ledger.txns.append(Txn(day, BALANZ, "income", asset, amount=amount, ccy=sell_ccy, ref=sell_op,
                                   label=label if asset else "Caución interest"))
            # On some dividends Gastos is about as much as the dividend itself, far above
            # Balanz's published fee. It's counted anyway: the file is what's followed.
            if gastos:
                ledger.txns.append(Txn(day, BALANZ, "charge", asset, amount=gastos, ref=sell_op,
                                       label="Caución costs" if column == "Intereses" else "Dividend fee"))
                gastos = 0.0  # one figure for the whole row
    if _num(r.get("MTMFuturos")):
        ledger.warnings.append(f"Balanz: futures result on {day:%d/%m/%Y} is not supported and was left out.")
    if qty <= 0 or not bought:
        lost = (qty or gastos) and not any(paid.values())
        ledger.read["left out" if lost else "paid" if any(paid.values()) else "empty"] += 1
        if lost:
            why = f"its purchase date can't be read ({r['FechaCompra']!r})" if qty > 0 else f"it has {qty:,.2f} units" if qty else "it only has costs"
            ledger.warnings.append(f"{where} was left out: {why}.")
        return

    buy_price, sell_price = _num(r["Precio Compra"]), _num(r["PrecioVenta"])
    is_open, moved_out = movement == "No Realizado", "Transferencia Externa" in sell_op
    ledger.read["still open" if is_open else "moved out" if moved_out else "sold"] += 1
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
        if "CONTROLES" in wb.sheetnames:
            ledger.pdfs[name] = [r["Control"] for r in doubts]
        ledger.warnings += [f"{name}: ieb-converter says to review this: {r['Control']}. {r['Detalle'] or ''}".strip() for r in doubts]
        wb.close()
        periods = [(_day(r["Desde"]), _day(r["Hasta"])) for r in data["summary"]]
        if not periods:
            raise ImportProblem(f"{name}: the RESUMEN tab is empty.")
        data["from"], data["to"] = min(p[0] for p in periods), max(p[1] for p in periods)
        for r in data["moves"]:
            # Dollars held abroad have their own column, and are dollars all the same
            r["Importe USD"] = _num(r["Importe USD"]) + _num(r.get("Importe DOLAR EXT."))
        for r in data["cash"]:
            r["Saldo USD"] = _num(r["Saldo USD"]) + _num(r.get("Saldo DOLAR EXT."))
        books.append(data)
        ledger.sources.append({"file": name, "broker": IEB, "rows": len(data["moves"]), "from": data["from"], "to": data["to"]})
    books.sort(key=lambda b: (b["to"], b["from"]))  # the most recent workbook wins on overlaps

    account = lambda r: r.get("Comitente")
    accounts = {account(r) for b in books for r in b["summary"]}
    voucher = lambda r: (account(r), str(r.get("Fecha Liq.") or r.get("Fecha")), r["Comprobante"], r["Numero"])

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
    positions = merged("positions", lambda r: (account(r), str(r["Fecha"])))
    balances = merged("cash", lambda r: (account(r), str(r["Fecha"]), r["Tipo"]))
    trade_day = lambda r: _day(r["Fecha Conc."]) or _day(r["Fecha Liq."])

    # What each voucher cost, by its own day: a number can come back another year
    printed = {}
    for r in merged("fees", voucher):
        days = printed.setdefault((account(r), r["Comprobante"], r["Numero"]), {})
        costs, traded = days.get(_day(r["Fecha"]), (0.0, 0.0))
        days[_day(r["Fecha"])] = costs + _num(r["Total Gastos"]), traded + abs(_num(r.get("Importe")))
    moved = Counter()
    for r in moves:
        moved[voucher(r)] += abs(r["Importe USD"] or _num(r["Importe en Pesos"]))

    def costs_of(r, day):
        """(costs listed, amount traded before costs) for a movement, or its part of the voucher"""
        days = printed.get((account(r), r["Comprobante"], r["Numero"]))
        if not days:
            return 0.0, 0.0
        whole, amount = days[min(days, key=lambda d: abs((d - day).days))], abs(r["Importe USD"] or _num(r["Importe en Pesos"]))
        return tuple(x * amount / moved[voucher(r)] for x in whole) if moved[voucher(r)] else whole

    covered = None
    for b in sorted(books, key=lambda b: b["from"]):
        if covered and (b["from"] - covered).days > 1:
            ledger.warnings.append(f"IEB: no file covers the days between {covered:%d/%m/%Y} and {b['from']:%d/%m/%Y}.")
        covered = max(covered, b["to"]) if covered else b["to"]
    start = min(b["from"] for b in books)

    # IEB's own snapshots, for the checks. With two accounts, only the days that have both
    is_dollars = lambda r: str(r["Especie"]).startswith("DOLARUSA")
    both = lambda rows: {d for d in {_day(r["Fecha"]) for r in rows} if len({account(r) for r in rows if _day(r["Fecha"]) == d}) == len(accounts)}
    complete = both(positions)
    for r in positions:
        if _day(r["Fecha"]) not in complete:
            continue
        snap = ledger.snapshots.setdefault(_day(r["Fecha"]), {"units": {}, "cash": 0.0, "total": 0.0, "usd": 0.0})
        snap["total"] += _num(r["Importe en Pesos"])
        snap["usd"] += _num(r.get("Importe en Dolares"))
        waiting = is_dollars(r)
        if r["Grupo"] == "CASH" or waiting:
            snap["cash"] += _num(r["Importe en Pesos"])
            if waiting:
                snap["apart"] = snap.get("apart", 0.0) + _num(r["Cantidad"])
            continue
        is_fund = "FONDO" in str(r["Grupo"] or "").upper()
        key = _ieb_asset(ledger, r["Especie"], is_fund, "DOLAR" in str(r["Grupo"] or "").upper(), f"{r['Grupo']} {r.get('Detalle')}")
        qty, price = _num(r["Cantidad"]), _num(r["Precio"])
        snap["units"][key] = snap["units"].get(key, 0.0) + qty
        in_dollars = is_fund and ledger.assets[key]["ccy"] == "USD"
        price = _unit_price(price / 1000 if is_fund else price, qty, _num(r.get("Importe en Dolares" if in_dollars else "Importe en Pesos")))
        ledger.anchors[key][_day(r["Fecha"])] = price
        ledger.marks[key][_day(r["Fecha"])] = price

    # A file that starts mid-history opens with holdings whose cost isn't stated.
    opening = [r for r in balances if r["Tipo"] == "Saldo inicial" and _day(r["Fecha"]) == start]
    if opening:
        ledger.opening_cash = tuple(sum(_num(r[c]) for r in opening) for c in ("Saldo en Pesos", "Saldo USD"))
    complete = both([r for r in balances if r["Tipo"] == "Saldo"])
    by_day = {}
    for r in balances:
        if r["Tipo"] == "Saldo" and _day(r["Fecha"]) in complete:
            ars, usd = by_day.get(_day(r["Fecha"]), (0.0, 0.0))
            by_day[_day(r["Fecha"])] = ars + _num(r["Saldo en Pesos"]), usd + _num(r["Saldo USD"])
    ledger.balances = [(d, *by_day[d]) for d in sorted(by_day)]
    if len(accounts) > 1:
        ledger.warnings.append(f"IEB: these files are from {len(accounts)} accounts ({', '.join(sorted(map(str, accounts)))}), added together here.")
    first = ledger.snapshots.get(start)
    if first and first.get("apart"):
        ledger.apart.append((start, first["apart"]))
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
    new = [r for r in units if r["Comprobante"] not in IEB_KNOWN]
    new_units = {(r["Comprobante"], r["Numero"]): _num(r["Cantidad"]) for r in new if not is_dollars(r)}
    # Dividends arrive as dollars held apart, and reach the cash account days later
    set_apart = {r["Numero"] for r in units if r["Comprobante"] == "DIV" and is_dollars(r)}
    counted, payer = set(), {}
    unknown = lambda ref, day, what: ledger.warnings.append(
        f"IEB: {ref} on {day:%d/%m/%Y} is a kind of movement this app doesn't know. It was counted as {what}; check it on your statement.")

    for r in moves:
        code, number, day = r["Comprobante"], r["Numero"], trade_day(r)
        ars, usd = _num(r["Importe en Pesos"]), _num(r["Importe USD"])
        ledger.cash.append((day, ars, usd))
        received, ccy, qty = usd or ars, "USD" if usd else "ARS", abs(_num(r["Cantidad"]))
        amount, ref = abs(received), f"{code} {number}"
        if ars and usd:
            ledger.warnings.append(f"IEB: {ref} on {day:%d/%m/%Y} moved both pesos and dollars. Only the dollars were counted.")
        traded_units = new_units.get((code, number), 0.0) if amount else 0.0
        if code in ("CPRA", "VTAS") or code in FUND_BUY | FUND_SELL or traded_units:
            is_fund = code in FUND_BUY | FUND_SELL
            key = _ieb_asset(ledger, r["Especie"], is_fund, ccy == "USD")
            fee, before_costs = costs_of(r, day)
            if code in ("CPRA", "VTAS") and not before_costs:
                ledger.no_costs.append(f"{ref} on {day:%d/%m/%Y}")
            elif code in ("CPRA", "VTAS"):
                # IEB's "Total Gastos" leaves out the post-trade rights. The real cost is the
                # difference between the amount traded and the cash that moved.
                if abs(amount - before_costs) <= max(amount, before_costs) * MOST_COST:
                    fee = abs(amount - before_costs)
                else:
                    ledger.warnings.append(f"IEB: {ref} on {day:%d/%m/%Y} moved {amount:,.2f} but its list of costs says {before_costs:,.2f} "
                                           f"was traded. Only the costs listed there were counted.")
            buying = code == "CPRA" or code in FUND_BUY or traded_units > 0
            if traded_units:
                qty = abs(traded_units)
                counted.add((code, number))
                unknown(ref, day, f"a {'purchase' if buying else 'sale'} of {key}")
            elif not qty:
                if amount:
                    ledger.txns.append(Txn(day, IEB, "charge", key, amount=-received, ccy=ccy, ref=ref, label="Other account charge"))
                ledger.warnings.append(f"IEB: {ref} on {day:%d/%m/%Y} trades {key} without saying how many units. Only its money was counted; check it on your statement.")
                continue
            elif buying == (received > 0) and amount:
                # Money the wrong way round: a trade being undone. Take out the one it undoes
                undone = next((t for t in reversed(ledger.txns) if t.asset == key and t.kind == ("buy" if buying else "sell")
                               and t.ccy == ccy and abs(t.qty - qty) < DUST and abs(t.amount - amount) <= amount * MOST_COST), None)
                ledger.warnings.append(f"IEB: {ref} on {day:%d/%m/%Y} undoes a {'purchase' if buying else 'sale'} of {key}. " + (
                    f"{undone.ref} was taken out with it." if undone else f"It was counted as a {'sale' if buying else 'purchase'}, because the original isn't here."))
                if undone:
                    ledger.txns.remove(undone)
                    left = received - (undone.amount + undone.fee if buying else undone.fee - undone.amount)
                    if abs(left) >= 0.01:  # what undoing it cost
                        ledger.txns.append(Txn(day, IEB, "charge", key, amount=-left, ccy=ccy, ref=ref, label="Other account charge"))
                    continue
                buying = not buying
            # IEB's amounts already include costs; the price shown is before them
            gross = amount - fee if buying else amount + fee
            ledger.txns.append(Txn(day, IEB, "buy" if buying else "sell", key, qty, gross, ccy, fee, ccy, gross / qty, ref))
            prices = ledger.anchors if ccy == ledger.assets[key]["ccy"] else ledger.dollar_prices if ccy == "USD" else None
            if prices is not None:
                prices[key].setdefault(day, gross / qty)
        elif code == "DIV":
            dividend_payer[number] = _ieb_asset(ledger, r["Especie"], False)
            if received > 0 and not (usd and number in set_apart):  # paid into the cash account, as Argentine shares do
                ledger.txns.append(Txn(day, IEB, "income", dividend_payer[number], amount=amount, ccy=ccy, ref=ref, label="Dividend"))
            elif received < 0:
                ledger.txns.append(Txn(day, IEB, "charge", dividend_payer[number], amount=amount, ccy=ccy, ref=ref, label="Dividend fee"))
        elif code in ("ND", "NDMP"):
            # NDMP is a fixed fee for each month with trades. The statement doesn't explain ND.
            # One given back comes with money in, and takes from the charges
            ledger.txns.append(Txn(day, IEB, "charge", amount=-received, ccy=ccy, ref=ref, label=MONTHLY_FEE if code == "NDMP" else "Other account charge"))
        elif code in ("CCCD", "CCTE"):
            cauciones.append((day, number, code, amount, ccy, costs_of(r, day)[0], account(r)))
        elif code in IEB_CASH_IN_OUT:
            # Taken from the movements: IEB sometimes omits one from its deposits table
            ledger.txns.append(Txn(day, IEB, "deposit", amount=received, ccy=ccy, ref=ref))
        elif code not in IEB_KNOWN and r["Especie"] and not is_dollars(r):
            key = payer[code, number] = _ieb_asset(ledger, r["Especie"], False)
            if amount:
                if received > 0 and usd:
                    counted.add((code, number))
                ledger.txns.append(Txn(day, IEB, "income" if received > 0 else "charge", key, amount=amount, ccy=ccy, ref=ref,
                                       label="Coupon" if received > 0 else "Other account charge"))
                unknown(ref, day, f"{'income from' if received > 0 else 'a charge on'} {key}")
        elif code != "NCCD":  # NCCD: dividend dollars reaching the cash account, already counted
            ledger.warnings.append(f"IEB: movement {ref} on {day:%d/%m/%Y} is of an unknown kind and was left out of the results.")

    # A caución is money lent (CCCD) and returned with interest (CCTE), usually with the next number.
    # Otherwise it's the one that leaves the least interest, of those lent before in the same currency
    lent, returned = ([c for c in sorted(cauciones, key=lambda c: (c[0], c[1])) if c[2] == code] for code in ("CCCD", "CCTE"))
    for day, number, _, amount, ccy, cost, who in returned:
        fits = [c for c in lent if c[0] <= day and c[4] == ccy and c[6] == who and c[3] <= amount + cost]
        start_of = next((c for c in fits if isinstance(number, int) and c[1] == number - 1), None) or max(fits, key=lambda c: c[3], default=None)
        if not start_of:
            ledger.warnings.append(f"IEB: caución CCTE {number} has no matching start; its interest was left out.")
            continue
        lent.remove(start_of)
        ledger.txns.append(Txn(day, IEB, "income", amount=amount - start_of[3] + cost, ccy=ccy, ref=f"CCTE {number}", label="Caución interest"))
        if cost:
            ledger.txns.append(Txn(day, IEB, "charge", amount=cost, ccy=ccy, ref=f"CCTE {number}", label="Caución costs"))
    for _, number, _, amount, ccy, *_ in lent:
        ledger.warnings.append(f"IEB: caución CCCD {number} hasn't been returned yet. Its {ccy} {amount:,.2f} are in your total only when they come back.")

    for r in units:
        code, number, day, qty = r["Comprobante"], r["Numero"], trade_day(r), _num(r["Cantidad"])
        name, ref = str(r["Especie"]), f"{code} {number}"
        if is_dollars(r):
            ledger.apart.append((day, qty))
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
            amount = abs(_num(deposit.get("Importe en Pesos")))
            if price and amount and min(abs(abs(qty) * price / per / amount - 1) for per in (1, 100, 1000)) > 0.02:
                ledger.warnings.append(f"IEB: the amount of {ref} ({key}) isn't its units times its price. Check it in the statement.")
            price = _unit_price(price, qty, amount)
            ledger.txns.append(Txn(day, IEB, "transfer_in" if qty > 0 else "transfer_out", key, abs(qty), abs(qty) * price,
                                   price=price, ref=ref))
            ledger.anchors[key].setdefault(day, price)
        elif code == "DIV" and qty and not _num(r["Precio"]) and _num(r["Saldo"]) > max(qty, 0):
            # Units added or taken away at no cost: a split or CEDEAR ratio change. qty holds the factor.
            ledger.txns.append(Txn(day, IEB, "split", key, _num(r["Saldo"]) / (_num(r["Saldo"]) - qty), ref=ref))
        else:
            ledger.warnings.append(f"IEB: {ref} changed the units of {key} in a way this app doesn't know.")
    _keep_ieb_figures(ledger, books, moves, units, stated, sum(-c[3] if c[4] == "ARS" else 0 for c in lent), sum(-c[3] if c[4] == "USD" else 0 for c in lent))


def _keep_ieb_figures(ledger, books, moves, units, stated, *lent):
    """What IEB prints about units and money, for app.checks() to compare with the result."""
    several = len({r.get("Comitente") for b in books for r in b["summary"]}) > 1
    for r in units:
        if not several:
            key = " ".join(str(r["Especie"]).split())
            key = key if key in ledger.assets else key.split()[0].upper()
            ledger.units_after[key, _day(r["Fecha Conc."]) or _day(r["Fecha Liq."])] = _num(r["Saldo"])

    # Every peso and dollar that moved should come from a transaction. Dividends are held apart
    # until they reach the cash account
    apart = sum(_num(r["Cantidad"]) for r in units if str(r["Especie"]).startswith("DOLARUSA"))
    signs = {"buy": -1, "sell": 1, "income": 1, "charge": -1, "deposit": 1}
    for ccy, moved, waiting in (("ARS", sum(c[1] for c in ledger.cash), lent[0]), ("USD", sum(c[2] for c in ledger.cash), lent[1] - apart)):
        mine = sum(signs[t.kind] * t.amount - t.fee for t in ledger.txns
                   if t.broker == IEB and t.ccy == ccy and t.kind in signs and t.label != "Opening position")
        if abs(moved - mine - waiting) >= 0.05:
            ledger.unexplained[ccy] = moved - mine - waiting

    # IEB's own result, in dollars at its own rate, when its statement covers the whole history
    last = max((r for b in books for r in b["summary"]), key=lambda r: (_day(r["Hasta"]), _day(r["Desde"])))
    if several or any(ledger.opening_cash) or _day(last["Desde"]) != min(b["from"] for b in books) or not last.get("Total Inversion (USD)") or any(
            t.label == "Opening position" for t in ledger.txns):
        return
    rates = {_day(r["Fecha Liq."]): _num(r["T.Cambio"]) for r in stated.values() if _num(r["T.Cambio"])}
    invested, missing = sum(_num(r["Importe en USD"]) for r in stated.values()), []
    for r in moves:
        if r["Comprobante"] in IEB_CASH_IN_OUT and (r["Comprobante"], r["Numero"]) not in stated:
            day, ars = _day(r["Fecha Liq."]), _num(r["Importe en Pesos"])
            amount = r["Importe USD"] or (ars / rates[min(rates, key=lambda d: abs((d - day).days))] if rates else 0.0)
            missing.append((f"{r['Comprobante']} {r['Numero']}", day, amount))
            invested += amount
    ledger.result = {"day": _day(last["Hasta"]), "result": _num(last["Resultado (USD)"]), "invested": invested, "missing": missing}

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
