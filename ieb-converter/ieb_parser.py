"""Reads IEB "Resumen de Cuenta" PDFs into plain rows, and checks them against
the totals and running balances IEB prints in the same document."""

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

import pdfplumber

POSICIONES = "POSICIONES"
INCREMENTOS = "INCREMENTOS"
DETALLE = "DETALLE"
ESPECIE = "ESPECIE"
COMISIONES = "COMISIONES"
SALDOS = "SALDOS"

# Each table is recognised by its exact header row, so a layout change at IEB is
# reported as a warning instead of being read into the wrong columns.
HEADERS = {
    ("Especie", "Detalle", "Custodia", "Cantidad", "Precio", "Importe en Pesos",
     "% de Cartera", "Importe en Dolares", "% de Cartera"): POSICIONES,
    ("Fecha Liq.", "Comprobante", "Numero", "Detalle", "Especie", "Cantidad",
     "Precio", "T.Cambio", "Importe en Pesos", "Importe en USD"): INCREMENTOS,
    ("Fecha Liq.", "Fecha Conc.", "Comprobante", "Numero", "Especie", "Cantidad",
     "Precio", "Importe en Pesos", "Importe USD", "Importe DOLAR EXT.", ""): DETALLE,
    ("Fecha Liq.", "Fecha Conc.", "Comprobante", "Numero", "Detalle", "Custodia",
     "Corresponsal", "Cantidad", "Precio", "Saldo"): ESPECIE,
    ("Fecha", "Comprobante", "Numero", "Especie", "Moneda", "Importe", "Arancel",
     "Derechos", "Iva", "Perc.Iva", "Otros", "Total Gastos"): COMISIONES,
}

DATE_RE = re.compile(r"^\d{2}/\d{2}/\d{2}$")
DATED_LINE_RE = re.compile(r"^\d{2}/\d{2}/\d{2}\s", re.M)
NUMBER_RE = re.compile(r"^(\d[\d,]*(?:\.\d+)?|\.\d+)(-?)$")
TOLERANCE = Decimal("0.05")
ZERO = Decimal(0)


class NotAnIebStatement(Exception):
    pass


@dataclass
class Statement:
    file: str
    comitente: str = ""
    desde: date | None = None
    hasta: date | None = None
    emitido: date | None = None  # day IEB generated the PDF
    rows: dict = field(default_factory=lambda: {
        k: [] for k in (POSICIONES, INCREMENTOS, DETALLE, ESPECIE, COMISIONES, SALDOS)})
    # (pesos, dolares) figures printed by IEB
    posiciones_total: dict = field(default_factory=dict)  # date -> pair
    incremento: tuple | None = None
    inversion: tuple | None = None
    resultado: tuple | None = None
    checks: list = field(default_factory=list)  # (name, ok, detail)
    warnings: list = field(default_factory=list)


def to_number(text):
    """'1,234,567.00' -> 1234567.00 and '4,321.50-' -> -4321.50 (IEB puts the
    minus sign last). Blank -> None. Anything else raises."""
    text = (text or "").strip()
    if not text:
        return None
    m = NUMBER_RE.match(text)
    if not m:
        raise ValueError(f"not a number: {text!r}")
    value = Decimal(m.group(1).replace(",", ""))
    return -value if m.group(2) else value


def to_date(text):
    text = (text or "").strip()
    return datetime.strptime(text, "%d/%m/%y").date() if text else None


def to_int(text):
    text = (text or "").strip()
    return int(text) if text.isdigit() else (text or None)


def clean(cell):
    return " ".join((cell or "").split())


def fmt(value):
    return f"{value:,.2f}"


def parse_statement(source, name):
    st = Statement(file=name)
    totals_comisiones = []
    group = ""
    pos_date = None
    previous_section = None
    missing_rows = []

    with pdfplumber.open(source) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            _read_page_header(st, text)
            dated_rows = 0

            for table in page.extract_tables():
                first = clean(table[0][0])
                if first.startswith("Comitente") or first == "RESUMEN DE CUENTA":
                    continue
                section = HEADERS.get(tuple(clean(c) for c in table[0]))
                if section is None:
                    st.warnings.append(
                        f"Page {page.page_number} has a table this app doesn't know "
                        f"(first column: {first!r}). It was not converted.")
                    continue

                if section == POSICIONES:
                    m = re.search(r"^POSICION AL (\d{2}/\d{2}/\d{2})", text, re.M)
                    new_date = to_date(m.group(1)) if m else pos_date
                    if new_date != pos_date:
                        group = ""
                    pos_date = new_date
                if section != previous_section:
                    group = ""
                previous_section = section

                for raw in table[1:]:
                    row = [clean(c) for c in raw]
                    if not any(row):
                        continue
                    if len(raw) > 1 and all(c is None for c in raw[1:]):
                        group = row[0]  # full-width band: asset class or security
                        continue
                    if DATE_RE.match(row[0]):
                        dated_rows += 1
                    try:
                        known = _read_row(st, section, row, group, pos_date, totals_comisiones)
                    except ValueError as err:
                        known = False
                        row = [str(err)] + row
                    if not known:
                        st.warnings.append(
                            f"Page {page.page_number}: row not converted: "
                            + " | ".join(c for c in row if c))

            printed = len(DATED_LINE_RE.findall(text))
            if printed != dated_rows:
                missing_rows.append(f"page {page.page_number}: {printed} printed, {dated_rows} read")

    if not st.comitente or not any(st.rows.values()):
        raise NotAnIebStatement("This doesn't look like an IEB 'Resumen de Cuenta' PDF.")

    st.checks.append(("Every dated line was read", not missing_rows, "; ".join(missing_rows)))
    _reconcile(st, totals_comisiones)
    return st


def _read_page_header(st, text):
    if st.comitente:
        return  # page 1 has the full period; later pages may narrow it
    who = re.search(r"Comitente:\s*(\d+)", text)
    issued = re.search(r"Comitente:.*?\bFecha:\s*(\d{2}/\d{2}/\d{2})", text)
    since = re.search(r"Desde Fecha:\s*(\d{2}/\d{2}/\d{2})", text)
    until = re.search(r"Hasta Fecha:\s*(\d{2}/\d{2}/\d{2})", text)
    if who and since and until:
        st.comitente = who.group(1)
        st.desde, st.hasta = to_date(since.group(1)), to_date(until.group(1))
        st.emitido = to_date(issued.group(1)) if issued else st.hasta


def _read_row(st, section, r, group, pos_date, totals_comisiones):
    """Stores one table row. Returns False if the row isn't a known kind."""
    n = to_number

    if section == POSICIONES:
        if r[0]:
            st.rows[POSICIONES].append(
                [pos_date, group or None, r[0], r[1] or None, r[2] or None] + [n(c) for c in r[3:9]])
            return True
        pair = (n(r[5]) or ZERO, n(r[7]) or ZERO)
        if r[1].startswith("TOTAL POSICION"):
            st.posiciones_total[pos_date] = pair
        elif r[1] == "TOTAL DE LA INVERSION":
            st.inversion = pair
        elif r[1] == "RESULTADO":
            st.resultado = pair
        else:
            return False
        return True

    if section == INCREMENTOS:
        if r[0]:
            st.rows[INCREMENTOS].append(
                [to_date(r[0]), r[1], to_int(r[2]), r[3] or None, r[4] or None] + [n(c) for c in r[5:10]])
            return True
        pair = (n(r[8]) or ZERO, n(r[9]) or ZERO)
        if r[3] == "INCREMENTO DE LA INVERSION":
            st.incremento = pair
        elif r[3] == "TOTAL DE LA INVERSION":
            st.inversion = pair
        else:
            return False
        return True

    if section == DETALLE:
        if r[10]:
            return False  # unnamed last column has always been empty
        if r[0]:
            st.rows[DETALLE].append(
                [to_date(r[0]), to_date(r[1]), r[2], to_int(r[3]), r[4] or None] + [n(c) for c in r[5:10]])
            return True
        balances = [n(c) or ZERO for c in r[7:10]]  # IEB leaves zero balances blank
        if r[4] == "SALDO INICIAL":
            st.rows[SALDOS].append([st.desde, "Saldo inicial"] + balances)
        elif r[4].startswith("Saldo al "):
            st.rows[SALDOS].append([to_date(r[4][9:]), "Saldo"] + balances)
        else:
            return False
        # Position in the movement list, so balances can be re-added later.
        st.rows[SALDOS][-1].append(len(st.rows[DETALLE]))
        return True

    if section == ESPECIE:
        if not r[0]:
            return False
        st.rows[ESPECIE].append(
            [group or None, to_date(r[0]), to_date(r[1]), r[2], to_int(r[3])]
            + [c or None for c in r[4:7]] + [n(r[7]), n(r[8]), n(r[9]) or ZERO])
        return True

    if section == COMISIONES:
        amounts = [n(c) for c in r[5:12]]
        if r[0]:
            st.rows[COMISIONES].append(
                [to_date(r[0]), r[1], to_int(r[2]), r[3] or None, r[4] or None] + amounts)
            return True
        if r[3] == "TOTALES":
            totals_comisiones.append((r[4] or None, amounts))
            return True
    return False


def _reconcile(st, totals_comisiones):
    def total(rows, col):
        return sum((r[col] or ZERO for r in rows), ZERO)

    def check(name, pairs):
        """pairs: (label, computed, printed)"""
        bad = [f"{label}: computed {fmt(a)}, IEB says {fmt(b)}"
               for label, a, b in pairs if abs(a - b) > TOLERANCE]
        st.checks.append((name, not bad, "; ".join(bad)))

    by_date = {}
    for r in st.rows[POSICIONES]:
        by_date.setdefault(r[0], []).append(r)
    for day in sorted(set(by_date) | set(st.posiciones_total)):
        name = f"Holdings on {day:%d/%m/%Y} add up to IEB's total"
        printed = st.posiciones_total.get(day)
        if printed is None:
            st.checks.append((name, False, "no printed total found"))
            continue
        rows = by_date.get(day, [])
        check(name, [("pesos", total(rows, 7), printed[0]), ("dollars", total(rows, 9), printed[1])])

    if st.rows[INCREMENTOS]:
        rows = st.rows[INCREMENTOS]
        if st.incremento:
            check("Deposits and withdrawals add up to IEB's total",
                  [("pesos", total(rows, 8), st.incremento[0]), ("dollars", total(rows, 9), st.incremento[1])])
        else:
            st.checks.append(("Deposits and withdrawals add up to IEB's total", False, "no printed total found"))

    if st.rows[DETALLE]:
        pairs, running, done = [], None, 0
        for row in st.rows[SALDOS]:
            balances, position = row[2:5], row[5]
            if running is None:
                running = list(balances) if row[1] == "Saldo inicial" else [ZERO] * 3
            for mov in st.rows[DETALLE][done:position]:
                running = [a + (b or ZERO) for a, b in zip(running, mov[7:10])]
            done = position
            pairs += [(f"{row[0]:%d/%m/%Y} {cur}", a, b)
                      for cur, a, b in zip(("pesos", "USD", "dolar ext."), running, balances)]
        check("Movements reproduce every daily cash balance", pairs)
        if done != len(st.rows[DETALLE]):
            st.warnings.append(f"The last {len(st.rows[DETALLE]) - done} cash movements have no balance after them to check against.")

    if st.rows[ESPECIE]:
        pairs, last = [], {}
        for r in st.rows[ESPECIE]:
            if r[0] in last:
                pairs.append((f"{r[0]} {r[1]:%d/%m/%Y}", last[r[0]] + (r[8] or ZERO), r[10]))
            last[r[0]] = r[10]
        check("Units per security follow the printed balance", pairs)

    if st.rows[COMISIONES]:
        labels = ("Arancel", "Derechos", "Iva", "Perc.Iva", "Otros", "Total Gastos")
        pairs = []
        for currency, amounts in totals_comisiones:
            rows = [r for r in st.rows[COMISIONES] if r[4] == currency]
            pairs += [(f"{currency} {label}", total(rows, 6 + i), amounts[1 + i] or ZERO)
                      for i, label in enumerate(labels)]
        if pairs:
            check("Fees add up to IEB's totals", pairs)
        else:
            st.checks.append(("Fees add up to IEB's totals", False, "no printed total found"))

    if st.resultado and st.inversion and st.posiciones_total:
        final = st.posiciones_total[max(st.posiciones_total)]
        check("Result = final holdings - investment",
              [("pesos", final[0] - st.inversion[0], st.resultado[0]),
               ("dollars", final[1] - st.inversion[1], st.resultado[1])])


# What identifies "the same" operation when two statements overlap: date and
# voucher. The security's name is left out on purpose, because IEB renames funds
# (the same fund, a new brand) and reprints old movements with the new
# name. Positions are taken as a whole snapshot per day, so two versions of one
# day are never mixed.
MERGE_KEYS = {
    POSICIONES: lambda r: r[0],
    INCREMENTOS: lambda r: (r[0], r[1], r[2]),
    DETALLE: lambda r: (r[0], r[2], r[3]),
    ESPECIE: lambda r: (r[1], r[3], r[4]),
    COMISIONES: lambda r: (r[0], r[1], r[2]),
    SALDOS: lambda r: (r[0], r[1]),
}
SORT_KEYS = {
    POSICIONES: lambda r: r[0],
    INCREMENTOS: lambda r: r[0],
    DETALLE: lambda r: r[1] or r[0],
    ESPECIE: lambda r: (r[0] or "", r[2] or r[1]),
    COMISIONES: lambda r: r[0],
    SALDOS: lambda r: r[0],
}


def merge(statements):
    """Combines statements into one set of rows. Where they overlap, the row from
    the most recently issued statement is kept once. Returns (rows, repeated, warnings);
    each row ends with its account number and source file."""
    rows, repeated = {}, 0
    for section, key in MERGE_KEYS.items():
        chosen = {}
        for st in sorted(statements, key=lambda s: (s.emitido or s.hasta, s.hasta)):
            groups = {}
            for r in st.rows[section]:
                body = r[:5] if section == SALDOS else r
                groups.setdefault((st.comitente, key(r)), []).append(body + [st.comitente, st.file])
            repeated += sum(len(chosen[k]) for k in groups if k in chosen)
            chosen.update(groups)
        merged = [r for group in chosen.values() for r in group]
        if len(statements) > 1:
            merged.sort(key=SORT_KEYS[section])
        rows[section] = merged

    warnings = []
    for account in sorted({s.comitente for s in statements}):
        covered = None
        for st in sorted((s for s in statements if s.comitente == account), key=lambda s: s.desde):
            if covered and st.desde > covered + timedelta(days=1):
                warnings.append(
                    f"No statement covers {covered + timedelta(days=1):%d/%m/%Y} to "
                    f"{st.desde - timedelta(days=1):%d/%m/%Y} for account {account}. "
                    "Movements in that gap are missing.")
            covered = max(covered, st.hasta) if covered else st.hasta
    return rows, repeated, warnings
