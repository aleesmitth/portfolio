# IEB converter

Turns IEB "Resumen de Cuenta" PDFs into an Excel workbook, on this computer only.

Double-click `run.bat`, drop one or more PDFs on the page, and download the file.
For Google Sheets, upload the file to Drive and open it with Sheets.

- Several PDFs become one workbook. Movements that appear in more than one
  statement are kept once, and periods no statement covers are reported.
- Every PDF is checked against the totals and daily balances IEB prints in it.
  Results are on the page and in the `CONTROLES` tab.
- `IEB_INCREMENTOSDECREMENTOS_DE_L` and `IEB_DETALLE_DE_MOVIMIENTOS` follow the
  layout the portfolio tracker imports. Don't rename them or reorder their
  columns.

| File | Purpose |
| --- | --- |
| `ieb_parser.py` | PDF to rows, checks, combining statements |
| `workbook.py` | Tabs, columns and Excel formatting |
| `convert.py` | PDFs in, workbook out. The page uses it, and so does the portfolio tracker, which runs it as a program |
| `app.py`, `index.html` | Local server and page |
| `test_ieb.py` | Tests: `python -m unittest` |
