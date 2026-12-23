"""Lays out parsed statements as spreadsheet tabs and writes the .xlsx file."""

import io
from datetime import date
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import ieb_parser as p

SOURCE = ["Comitente", "Archivo"]

# The portfolio tracker imports the first two tabs by exact name and column
# position. New columns may only be added on the right.
TABS = [
    ("IEB_INCREMENTOSDECREMENTOS_DE_L", p.INCREMENTOS,
     ["Fecha Liq.", "Comprobante", "Numero", "Detalle", "Especie", "Cantidad", "Precio",
      "T.Cambio", "Importe en Pesos", "Importe en USD"]),
    ("IEB_DETALLE_DE_MOVIMIENTOS", p.DETALLE,
     ["Fecha Liq.", "Fecha Conc.", "Comprobante", "Numero", "Especie", "Cantidad", "Precio",
      "Importe en Pesos", "Importe USD", "Importe DOLAR EXT."]),
    ("IEB_POSICIONES", p.POSICIONES,
     ["Fecha", "Grupo", "Especie", "Detalle", "Custodia", "Cantidad", "Precio", "Importe en Pesos",
      "% de Cartera (Pesos)", "Importe en Dolares", "% de Cartera (Dolares)"]),
    ("IEB_MOVIMIENTOS_POR_ESPECIE", p.ESPECIE,
     ["Especie", "Fecha Liq.", "Fecha Conc.", "Comprobante", "Numero", "Detalle", "Custodia",
      "Corresponsal", "Cantidad", "Precio", "Saldo"]),
    ("IEB_COMISIONES", p.COMISIONES,
     ["Fecha", "Comprobante", "Numero", "Especie", "Moneda", "Importe", "Arancel", "Derechos",
      "Iva", "Perc.Iva", "Otros", "Total Gastos"]),
    ("IEB_SALDOS", p.SALDOS,
     ["Fecha", "Tipo", "Saldo en Pesos", "Saldo USD", "Saldo DOLAR EXT."]),
]
SUMMARY_COLUMNS = [
    "Archivo", "Comitente", "Desde", "Hasta", "Posicion Final (Pesos)", "Posicion Final (USD)",
    "Incremento Inversion (Pesos)", "Incremento Inversion (USD)", "Total Inversion (Pesos)",
    "Total Inversion (USD)", "Resultado (Pesos)", "Resultado (USD)"]
CHECK_COLUMNS = ["Archivo", "Control", "Estado", "Detalle"]


def build_sheets(statements):
    """Returns ([{name, columns, rows}], repeated, warnings)."""
    rows, repeated, warnings = p.merge(statements)

    summary = []
    for st in sorted(statements, key=lambda s: (s.comitente, s.desde)):
        final = st.posiciones_total[max(st.posiciones_total)] if st.posiciones_total else None
        line = [st.file, st.comitente, st.desde, st.hasta]
        for pair in (final, st.incremento, st.inversion, st.resultado):
            line += list(pair or (None, None))
        summary.append(line)

    checks = [[st.file, name, "OK" if ok else "REVISAR", detail or None]
              for st in statements for name, ok, detail in st.checks]
    checks += [[st.file, "Aviso", "REVISAR", w] for st in statements for w in st.warnings]
    checks += [[None, "Aviso", "REVISAR", w] for w in warnings]

    sheets = [{"name": "RESUMEN", "columns": SUMMARY_COLUMNS, "rows": summary}]
    sheets += [{"name": name, "columns": columns + SOURCE, "rows": rows[section]}
               for name, section, columns in TABS]
    sheets.append({"name": "CONTROLES", "columns": CHECK_COLUMNS, "rows": checks})
    return sheets, repeated, warnings


def number_format(column):
    return "#,##0.000" if column in ("Precio", "T.Cambio") else "#,##0.00"


def write_xlsx(sheets):
    wb = Workbook()
    wb.remove(wb.active)
    for sheet in sheets:
        ws = wb.create_sheet(sheet["name"])
        columns = sheet["columns"]
        ws.append(columns)
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F3A5F")
            cell.alignment = Alignment(vertical="center")
        widths = [len(c) + 4 for c in columns]
        for i, row in enumerate(sheet["rows"], start=2):
            for j, value in enumerate(row, start=1):
                if value is None:
                    continue  # leave truly empty: the tracker tells blank from zero
                cell = ws.cell(i, j, value)
                if isinstance(value, date):
                    cell.number_format = "dd/mm/yyyy"
                    size = 12
                elif isinstance(value, Decimal):
                    cell.number_format = number_format(columns[j - 1])
                    size = len(f"{value:,.3f}") + 2
                else:
                    if isinstance(value, str):
                        cell.data_type = "s"  # never let PDF text become a formula
                    size = len(str(value)) + 2
                widths[j - 1] = max(widths[j - 1], min(size, 60))
        for j, width in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(j)].width = width
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def preview(sheets):
    """The same tabs as display text, for the page."""
    def text(value, column):
        if value is None:
            return ""
        if isinstance(value, date):
            return f"{value:%d/%m/%Y}"
        if isinstance(value, Decimal):
            return f"{value:,.3f}" if number_format(column).endswith("000") else f"{value:,.2f}"
        return str(value)

    return [{
        "name": s["name"],
        "columns": s["columns"],
        "numeric": [any(isinstance(r[j], Decimal) for r in s["rows"]) for j in range(len(s["columns"]))],
        "rows": [[text(v, c) for v, c in zip(r, s["columns"])] for r in s["rows"]],
    } for s in sheets]
