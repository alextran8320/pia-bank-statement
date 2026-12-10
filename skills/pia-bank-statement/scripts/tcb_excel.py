"""statement.json (+ marks) <-> .xlsx that reproduces the Techcombank T24 statement layout.

Columns A-J  = the bank statement exactly as printed (fonts, sizes, bold/italic, yellow header,
               dashed grid, line breaks, row heights, number format, A4 landscape print setup).
Column  K    = "Đánh dấu" highlight colour (drop-down) -> live conditional formatting on A:J.
Column  L    = "Ghi chú" internal note.  Column M (hidden) = transaction id.
K/L are outside the print area, so printing the sheet looks like the original statement.
"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.drawing.image import Image as XLImage
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from tcb_core import AMOUNT_COLS, COLS

FONT = "Times New Roman"
YELLOW = "FFFF00"
COLORS = {  # key: (display name in Vietnamese, hex) - single source of truth for PDF + Excel
    "vang": ("vàng", "FFFF00"),
    "xanh_la": ("xanh lá", "A8E6A1"),
    "hong": ("hồng", "FFB3D9"),
    "cam": ("cam", "FFC870"),
    "xanh_duong": ("xanh dương", "A6D8FF"),
    "tim": ("tím", "D5B8FF"),
}
NAME2KEY: dict[str, str] = {}
for _k, (_n, _h) in COLORS.items():
    NAME2KEY[_n] = _k
    NAME2KEY[_k] = _k
NAME2KEY.update({"yellow": "vang", "green": "xanh_la", "pink": "hong", "orange": "cam",
                 "blue": "xanh_duong", "purple": "tim", "xanh": "xanh_la"})

HEAD = [("Ngày giao dịch", "Transaction Date"), ("Đối tác", "Remitter"), ("NH Đối tác", "Remitter bank"),
        ("Diễn giải", "Details"), ("Số bút toán", "Transaction No."), ("Nợ", "Debit"), ("Có", "Credit"),
        ("Phí/Lãi", "Fee/Interest"), ("Thuế VAT", "Tax"), ("Số dư", "Balance")]
WIDTH_PT = [60, 72, 84, 120, 90, 84, 84, 66, 60, 78]          # T24 column widths in points
CELL_SIZE = {"date": 7.5, "debit": 6.5, "credit": 6.5, "fee": 6.5, "vat": 6.5, "balance": 6}
DASH = Side(style="dashed", color="000000")
GRID = Border(left=DASH, right=DASH, top=DASH, bottom=DASH)


def color_key(value) -> str | None:
    if value is None:
        return None
    v = str(value).strip().lower()
    if not v or v in ("xóa", "xoa", "none", "-"):
        return None
    if v.startswith("#") or (len(v) == 6 and all(c in "0123456789abcdef" for c in v)):
        return v.lstrip("#").upper()
    return NAME2KEY.get(v)


def color_hex(key: str) -> str:
    return COLORS[key][1] if key in COLORS else key


def _f(size=9, b=False, i=False):
    return Font(name=FONT, size=size, bold=b, italic=i)


def _rt(*parts):
    """parts: (text, size, bold, italic)"""
    return CellRichText(*[TextBlock(InlineFont(rFont=FONT, sz=s, b=b or None, i=i or None), t)
                          for t, s, b, i in parts])


def _dec(v):
    return float(Decimal(v)) if v not in (None, "") else None


def txn_view(t: dict, corr: dict) -> dict:
    """Effective cell values for one transaction (extracted + user corrections)."""
    out = {}
    for k in COLS:
        if k in AMOUNT_COLS:
            out[k] = _dec(corr.get(k, t.get(k)))
        elif k == "date":
            out[k] = corr.get(k, t.get("date") or "\n".join(t["cells"]["date"]))
        else:
            out[k] = corr.get(k, "\n".join(t["cells"][k]))
    return out


def build(data: dict, marks: dict, out: Path, logo: Path | None) -> Path:
    h = data["header"]
    corrections = marks.get("corrections", {})
    m = marks.get("marks", {})
    wb = Workbook()
    ws = wb.active
    ws.title = "Sao ke"
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 130
    for i, w in enumerate(WIDTH_PT, 1):
        ws.column_dimensions[get_column_letter(i)].width = round(w / 5.25, 2)
    ws.column_dimensions["K"].width = 12
    ws.column_dimensions["L"].width = 34
    ws.column_dimensions["M"].hidden = True
    ws.column_dimensions["N"].hidden = True

    # ---------------- header block (rows 1-10)
    ws["A1"] = h.get("bank") or "NGÂN HÀNG TMCP KỸ THƯƠNG VIỆT NAM"
    ws["A1"].font = _f(9, b=True)
    ws["A2"] = _rt(("Chi nhánh/", 9, 0, 0), ("Branch: ", 9, 0, 1), (h.get("branch") or "", 9, 0, 0))
    ws["A3"] = _rt(("MST/", 9, 0, 0), ("Tax code: ", 9, 0, 1), (h.get("tax_code") or "", 9, 0, 0))
    for r, (val, font) in {1: ("SỔ PHỤ KIÊM PHIẾU BÁO NỢ/CÓ", _f(12, b=True)),
                           2: ("BANK STATEMENT/ DEBIT - CREDIT TRANSACTION", _f(10, b=True)),
                           3: (f"(Từ ngày/From {h.get('period_from') or ''} Đến ngày/To {h.get('period_to') or ''})",
                               _f(9, i=True))}.items():
        ws.merge_cells(start_row=r, start_column=4, end_row=r, end_column=7)
        c = ws.cell(r, 4, val)
        c.font, c.alignment = font, Alignment(horizontal="center", vertical="center")
    ws["F5"] = _rt(("Loại tiền/", 9, 0, 0), ("Currency: ", 9, 0, 1), (h.get("currency") or "", 9, 0, 0))
    ws["A6"] = _rt(("Tên khách hàng/", 9, 0, 0), ("Customer name: ", 9, 0, 1), (h.get("customer_name") or "", 9, 1, 0))
    ws["F6"] = _rt(("Số tài khoản/", 9, 0, 0), ("Account No:", 9, 0, 1), (f" {h.get('account_no') or ''} ", 9, 0, 0))
    ws["A7"] = _rt(("Số ID khách hàng/", 9, 0, 0), ("Customer ID:", 9, 0, 1),
                   (f" {h.get('customer_id') or ''}            - MST/", 9, 0, 0), ("Tax code: ", 9, 0, 1))
    ws["F7"] = _rt(("Loại tài khoản/", 9, 0, 0), ("Type of Account:", 9, 0, 1), (f" {h.get('account_type') or ''}", 9, 0, 0))
    ws["A8"] = _rt(("Địa chỉ/", 9, 0, 0), ("Address: ", 9, 0, 1), (h.get("address") or "", 9, 0, 0))
    ws["F8"] = _rt(("Tên tài khoản/Account name: ", 9, 0, 0), (h.get("account_name") or "", 9, 0, 0))
    ws["A10"] = _rt(("Chúng tôi xin thông báo đã ghi nợ/ghi có vào tài khoản của Qúy khách số tiền chi tiết sau/ ", 8, 0, 0),
                    ("We would like to inform you debited/ credited to your account the amount of the following details:", 8, 0, 1))
    ws["J10"] = _rt(("Trang/", 8, 0, 0), ("Page:", 8, 0, 1), (f" 1/{h.get('pages', 1)} ", 8, 0, 0))
    ws["J10"].alignment = Alignment(horizontal="right")
    for r, ht in {1: 13, 2: 12, 3: 12, 4: 6, 5: 11, 6: 11, 7: 11, 8: 11, 9: 8, 10: 11}.items():
        ws.row_dimensions[r].height = ht
    if logo and logo.exists():
        img = XLImage(str(logo))
        ratio = img.height / img.width
        img.width, img.height = 168, int(168 * ratio)   # 126pt wide as in the PDF
        ws.add_image(img, "I1")

    # ---------------- table header (row 11)
    HR = 11
    for i, (vi, en) in enumerate(HEAD, 1):
        c = ws.cell(HR, i, _rt((vi + "\n", 9, 0, 0), (en, 8 if i == 1 else 9, 0, 1)))
        c.fill = PatternFill("solid", fgColor=YELLOW)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = GRID
    for col, label in ((11, "Đánh dấu\nHighlight"), (12, "Ghi chú\nNote")):
        c = ws.cell(HR, col, label)
        c.font, c.fill = _f(9, b=True), PatternFill("solid", fgColor="D9D9D9")
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.cell(HR, 13, "ID")
    ws.cell(HR, 14, "cols")
    ws.row_dimensions[HR].height = 22.4

    # ---------------- opening balance
    r = HR + 1
    ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=4)
    ws.cell(r, 2, "Số dư đầu kỳ/Opening balance").font = _f(8, b=True)
    ws.cell(r, 2).alignment = Alignment(horizontal="center", vertical="top")
    c = ws.cell(r, 7, _dec(data.get("opening")))
    c.font, c.number_format, c.alignment = _f(6.5, b=True), "#,##0.00", Alignment(horizontal="right", vertical="top")
    for i in range(1, 11):
        ws.cell(r, i).border = GRID
    ws.row_dimensions[r].height = 12.4

    # ---------------- transactions
    first = r + 1
    for t in data["txns"]:
        r += 1
        v = txn_view(t, corrections.get(str(t["id"]), {}))
        for i, k in enumerate(COLS, 1):
            c = ws.cell(r, i, v[k])
            c.font = _f(CELL_SIZE.get(k, 7))
            c.border = GRID
            if k in AMOUNT_COLS:
                c.number_format = "#,##0.00"
                c.alignment = Alignment(horizontal="right", vertical="top")
            else:
                c.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
        mk = m.get(str(t["id"]), {})
        key = mk.get("color")
        ws.cell(r, 11, COLORS[key][0] if key in COLORS else (("#" + key) if key else None)).font = _f(9)
        ws.cell(r, 12, mk.get("note")).font = _f(9)
        ws.cell(r, 12).alignment = Alignment(wrap_text=True, vertical="top")
        ws.cell(r, 13, t["id"])
        if mk.get("cols"):
            ws.cell(r, 14, ",".join(mk["cols"]))
        height = sum(p["bottom"] - p["top"] for p in t["parts"])
        ws.row_dimensions[r].height = round(max(height, 12), 1)
    last = r

    # ---------------- totals
    s = data.get("summary", {})
    r += 1
    ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=4)
    ws.cell(r, 2, "Cộng doanh số/Total Volume").font = _f(8)
    for col, val in ((6, s.get("total_debit")), (7, s.get("total_credit")), (8, "0"), (9, "0")):
        c = ws.cell(r, col, _dec(val))
        c.font, c.number_format, c.alignment = _f(6.5), "#,##0.00", Alignment(horizontal="right", vertical="top")
    r += 1
    ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=4)
    ws.cell(r, 2, "Số dư cuối kỳ/Ending Balance").font = _f(8, b=True)
    c = ws.cell(r, 6, _dec(s.get("ending")))
    c.font, c.number_format, c.alignment = _f(6.5, b=True), "#,##0.00", Alignment(horizontal="right", vertical="top")
    for rr in (r - 1, r):
        ws.cell(rr, 2).alignment = Alignment(horizontal="center", vertical="top")
        for i in range(1, 11):
            ws.cell(rr, i).border = GRID
        ws.row_dimensions[rr].height = 11
    end_table = r

    # ---------------- footer (as printed under every T24 page)
    r += 2
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=10)
    ws.cell(r, 1, _rt(("Ngày giờ in/", 8, 0, 0), ("Printed Time: ", 8, 0, 1),
                      (f"{h.get('printed_time') or ''} - Người in/", 8, 0, 0), ("Printed user:", 8, 0, 1),
                      (f" {h.get('printed_user') or ''}", 8, 0, 0))).alignment = Alignment(horizontal="center")
    r += 1
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=10)
    ws.cell(r, 1, _rt(("Phiếu này được in tự động từ hệ thống Corebanking T24 của Ngân hàng và không cần ký tên, đóng dấu/ ", 8, 1, 0),
                      ("This paper is printed automatically from the Bank 's T24 Core Banking system and not to sign and seal", 8, 0, 1))
            ).alignment = Alignment(horizontal="center")

    # ---------------- highlight UX: drop-down + live colouring
    names = ",".join(v[0] for v in COLORS.values()) + ",xóa"
    dv = DataValidation(type="list", formula1=f'"{names}"', allow_blank=True, showDropDown=False)
    dv.error, dv.errorTitle = "Chọn màu trong danh sách", "Màu không hợp lệ"
    ws.add_data_validation(dv)
    dv.add(f"K{first}:K{last}")
    for ci, colkey in enumerate(COLS, 1):  # colour a cell when its row is marked and (no col filter or col listed)
        L = get_column_letter(ci)
        for key, (name, hx) in COLORS.items():
            ws.conditional_formatting.add(
                f"{L}{first}:{L}{last}",
                FormulaRule(formula=[f'AND($K{first}="{name}",OR($N{first}="",ISNUMBER(SEARCH(",{colkey},",","&$N{first}&","))))'],
                            fill=PatternFill("solid", fgColor=hx, bgColor=hx)))
    ws.auto_filter.ref = f"A{HR}:L{last}"

    # ---------------- print setup = A4 landscape like the PDF
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_area = f"A1:J{r}"
    ws.print_title_rows = f"{HR}:{HR}"
    ws.page_margins.left = ws.page_margins.right = 0.33
    ws.page_margins.top, ws.page_margins.bottom = 0.25, 0.45
    ws.oddFooter.center.text = "&\"Times New Roman,Regular\"&8Trang/Page: &P/&N"

    meta = wb.create_sheet("_tcb")
    meta.sheet_state = "hidden"
    for i, (k, val) in enumerate((("sha256", data["sha256"]), ("source", data["source"]),
                                  ("first_row", first), ("last_row", last), ("end_table", end_table)), 1):
        meta.cell(i, 1, k), meta.cell(i, 2, str(val))
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return out


def read_back(data: dict, xlsx: Path) -> tuple[dict, dict, list[str]]:
    """Return (marks, corrections, report_lines) from an edited workbook."""
    wb = load_workbook(xlsx, rich_text=False)
    ws = wb["Sao ke"]
    ms = wb["_tcb"]
    meta = {ms.cell(i, 1).value: ms.cell(i, 2).value for i in range(1, 6)}
    if meta.get("sha256") != data["sha256"]:
        raise SystemExit("ERROR: workbook belongs to a different statement (sha256 mismatch)")
    by_id = {t["id"]: t for t in data["txns"]}
    marks, corr, report = {}, {}, []
    for r in range(int(meta["first_row"]), int(meta["last_row"]) + 1):
        tid = ws.cell(r, 13).value
        if tid not in by_id:
            continue
        key = color_key(ws.cell(r, 11).value)
        if not key:  # user painted the row by hand instead of using the drop-down
            fill = ws.cell(r, 1).fill
            rgb = (fill.fgColor.rgb if fill and fill.fill_type == "solid" and isinstance(fill.fgColor.rgb, str) else None)
            if rgb and rgb[-6:].upper() not in ("FFFFFF", "000000"):
                key = nearest_color(rgb[-6:])
        note = ws.cell(r, 12).value
        cols = [c for c in str(ws.cell(r, 14).value or "").split(",") if c in COLS]
        if key or note:
            marks[str(tid)] = {k: v for k, v in (("color", key), ("note", note), ("cols", cols if key else None)) if v}
        base = txn_view(by_id[tid], {})
        diff = {}
        for i, k in enumerate(COLS, 1):
            val = ws.cell(r, i).value
            if k in AMOUNT_COLS:
                a = None if val in (None, "") else Decimal(str(val)).quantize(Decimal("0.01"))
                b = None if base[k] is None else Decimal(str(base[k])).quantize(Decimal("0.01"))
                if a != b:
                    diff[k] = None if a is None else str(a)
            elif (val or "") != (base[k] or ""):
                diff[k] = val or ""
        if diff:
            corr[str(tid)] = diff
            report.append(f"#{tid}: " + ", ".join(f"{k}→{v}" for k, v in diff.items()))
    return marks, corr, report


def nearest_color(hx: str) -> str:
    def rgb(h):
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    target = rgb(hx)
    return min(COLORS, key=lambda k: sum((a - b) ** 2 for a, b in zip(rgb(COLORS[k][1]), target)))
