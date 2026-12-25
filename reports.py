from copy import copy
from io import BytesIO
from pathlib import Path

from fastapi.responses import Response
from openpyxl import load_workbook
from openpyxl.styles import Font

ROOT = Path(__file__).resolve().parent
KG_PER_PACK = 3
TEMPLATES = {
    "fitrah": "LAPORAN_FITRAH2026.xlsx",
    "maal": "ZAKAT MAAL_INFAQ_SHODAQOH 2026.xlsx",
    "penyaluran": "PENYALURAN.xlsx",
}


def put(ws, row, values):
    for col, value in enumerate(values, 1):
        cell = ws.cell(row, col)
        cell.value = value
        if isinstance(value, str):
            # Keep leading zeroes, long identifiers and formula-like names literal.
            cell.data_type = "s"
            cell.number_format = "@"


def rice(wb, table, rows):
    fitrah = table == "fitrah"
    capacity = 250 if fitrah else 100
    base = wb.active
    sheets = [base] + [wb.copy_worksheet(base) for _ in range(capacity, len(rows), capacity)]
    for index, ws in enumerate(sheets):
        ws.title = f"{table.capitalize()} {index+1}"
        ws.print_title_rows = "1:4"
        ws.print_area = f"A1:I{capacity+9}"
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        start = index * capacity
        for j in range(capacity):
            n = start + j
            if n >= len(rows):
                ws.cell(j+5, 1).value = None
                continue
            r = rows[n]
            kg = r["bungkus" if fitrah else "jumlah_bungkus"] * KG_PER_PACK
            tail = (r["jiwa"], kg) if fitrah else (kg, r["tanda_tangan"])
            put(ws, j+5, (n+1, r["nama"], r["nik"], r["alamat"], r["rt"], r["rw"], r["kecamatan"], *tail))
    summary = wb.create_sheet("Rekap")
    field = "bungkus" if fitrah else "jumlah_bungkus"
    packs = sum(r[field] for r in rows)
    summary.append(["Uraian", "Jumlah"])
    summary.append(["Transaksi", len(rows)])
    if fitrah:
        summary.append(["Jiwa", sum(r["jiwa"] for r in rows)])
    summary.append(["Bungkus", packs])
    summary.append(["Kg per bungkus", KG_PER_PACK])
    summary.append(["Total beras (kg)", packs * KG_PER_PACK])
    summary.column_dimensions["A"].width = 24
    summary.column_dimensions["B"].width = 16
    for cell in summary[1]:
        cell.font = Font(bold=True)


def money(ws, rows):
    ws.title = "Maal Infaq Shodaqoh"
    ws.freeze_panes = "A6"
    last = max(6, len(rows)+5)
    ws.print_title_rows = "1:5"
    ws.print_area = f"A1:S{max(last,22)}"
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    for i, r in enumerate(rows, 1):
        if i > 1:
            for col in range(1, 11):
                ws.cell(i+5, col)._style = copy(ws.cell(6, col)._style)
        put(ws, i+5, (i, r["tanggal"], r["jam"], r["nama"], r["alamat"], r["rt"],
                      r["rw"], r["kategori"], r["jenis"], r["nominal"]))
        ws.cell(i+5, 2).number_format = "dd/mm/yyyy"
        ws.cell(i+5, 10).number_format = '"Rp" #,##0'
    for pos, label in enumerate(("perorangan", "instansi", "Zakat Maal", "Infaq", "Shodaqoh")):
        col = "H" if pos < 2 else "I"
        ws.cell(11+pos*2, 15).value = f'=SUMIF({col}6:{col}{last},"{label}",J6:J{last})'
    ws["O21"] = f"=SUM(J6:J{last})"


def workbook_response(table, rows):
    wb = load_workbook(ROOT / TEMPLATES[table])
    if table == "maal":
        money(wb.active, rows)
    else:
        rice(wb, table, rows)
    stream = BytesIO()
    wb.save(stream)
    return Response(stream.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="laporan_{table}.xlsx"'})
