"""IEB PDFs to a workbook: what the page does, also available to other programs.

The portfolio tracker runs this file to import PDFs. It sends {"files": [{"name", "data"}]}
as JSON, with each PDF in base64, and gets the answer of convert() back as JSON. Keep both
shapes if you change the converter, and the tracker will follow every other change."""

import base64
import hashlib
import io
import json
import sys
import traceback

import ieb_parser
import workbook


def convert(files):
    """files: [{name, data(base64)}] -> response dict for the page."""
    statements, results, seen = [], [], {}
    for f in files:
        name, data = f["name"], base64.b64decode(f["data"])
        digest = hashlib.sha256(data).hexdigest()
        if digest in seen:
            results.append({"file": name, "skipped": f"Same file as {seen[digest]}, skipped."})
            continue
        seen[digest] = name
        try:
            st = ieb_parser.parse_statement(io.BytesIO(data), name)
        except ieb_parser.NotAnIebStatement as err:
            results.append({"file": name, "error": str(err)})
            continue
        except Exception as err:
            traceback.print_exc()
            results.append({"file": name, "error": f"Couldn't read this PDF ({type(err).__name__}: {err})."})
            continue
        statements.append(st)
        results.append({
            "file": name, "account": st.comitente,
            "from": f"{st.desde:%d/%m/%Y}", "to": f"{st.hasta:%d/%m/%Y}",
            "movements": len(st.rows[ieb_parser.DETALLE]),
            "checks": [{"name": n, "ok": ok, "detail": d} for n, ok, d in st.checks],
            "warnings": st.warnings,
        })
    if not statements:
        return {"files": results}

    sheets, repeated, warnings = workbook.build_sheets(statements)
    since, until = min(s.desde for s in statements), max(s.hasta for s in statements)
    accounts = "-".join(sorted({s.comitente for s in statements}))
    return {
        "files": results, "warnings": warnings, "repeated": repeated,
        "sheets": workbook.preview(sheets),
        "filename": f"IEB_{accounts}_{since:%Y-%m-%d}_{until:%Y-%m-%d}.xlsx",
        "xlsx": base64.b64encode(workbook.write_xlsx(sheets)).decode(),
    }


if __name__ == "__main__":
    print(json.dumps(convert(json.load(sys.stdin.buffer)["files"])))
