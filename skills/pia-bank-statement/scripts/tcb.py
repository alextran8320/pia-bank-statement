#!/usr/bin/env python3
"""stmt - bank statement (Techcombank T24 layout) toolkit (extract -> find/mark -> excel <-> sync -> pdf -> verify).

All output is compact plain text meant for an LLM agent: never dump statement.json.
Run through the `stmt` wrapper (it manages the Python venv).
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import unicodedata
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tcb_core  # noqa: E402
from tcb_core import AMOUNT_COLS, COLS, D  # noqa: E402

WORK_ROOT = Path.home() / "Documents" / "PIA-Statements"


# ----------------------------------------------------------------- io
def load(work: Path) -> tuple[dict, dict]:
    sj = work / "statement.json"
    if not sj.exists():
        sys.exit(f"ERROR: {work} has no statement.json - run `stmt extract <pdf>` first")
    data = json.loads(sj.read_text(encoding="utf-8"))
    mj = work / "marks.json"
    marks = json.loads(mj.read_text(encoding="utf-8")) if mj.exists() else {"marks": {}, "corrections": {}}
    marks.setdefault("marks", {})
    marks.setdefault("corrections", {})
    return data, marks


def save_marks(work: Path, marks: dict) -> None:
    marks["updated"] = datetime.now().isoformat(timespec="seconds")
    (work / "marks.json").write_text(json.dumps(marks, ensure_ascii=False, indent=1), encoding="utf-8")


def fmt(v) -> str:
    return "" if v in (None, "") else f"{D(v):,.0f}" if D(v) == D(v).to_integral() else f"{D(v):,.2f}"


def cname(key: str) -> str:
    from tcb_excel import COLORS
    return COLORS[key][0] if key in COLORS else "#" + key


def norm(s: str) -> str:
    s = (s or "").replace("Đ", "D").replace("đ", "d").lower()
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def eff(t: dict, marks: dict) -> dict:
    """transaction with user corrections applied (for search/Excel only, never for the PDF)."""
    c = marks["corrections"].get(str(t["id"]), {})
    return {**t, **{k: v for k, v in c.items() if k in AMOUNT_COLS or k == "date"}}


def line(t: dict, marks: dict) -> str:
    e = eff(t, marks)
    amt = f"-{fmt(e['debit'])}" if e.get("debit") else (f"+{fmt(e['credit'])}" if e.get("credit") else "")
    if not amt and (e.get("fee") or e.get("vat")):
        amt = f"fee {fmt(e.get('fee'))} vat {fmt(e.get('vat'))}"
    who = " ".join(t["cells"]["remitter"])[:28]
    det = " ".join(t["cells"]["details"])[:70]
    mk = marks["marks"].get(str(t["id"]), {})
    tag = f" [{cname(mk['color'])}{'/' + ','.join(mk['cols']) if mk.get('cols') else ''}]" if mk.get("color") else ""
    st = f" <{t['status']}>" if t.get("status") in ("auto", "check") else ""
    return f"#{t['id']} {e.get('date') or '??'} {amt:>16} bal {fmt(e.get('balance')):>14} | {''.join(t['cells']['ref'])} | {who} | {det}{tag}{st}"


# ----------------------------------------------------------------- filters
def parse_ids(s: str) -> set[int]:
    out = set()
    for part in s.replace(" ", "").split(","):
        if "-" in part:
            a, b = part.split("-")
            out |= set(range(int(a), int(b) + 1))
        elif part:
            out.add(int(part.lstrip("#")))
    return out


def ddmmyyyy(s: str) -> str:
    d, m, y = s.split("/")
    return f"{y}{m}{d}"


def add_filters(p: argparse.ArgumentParser) -> None:
    p.add_argument("--ids", help="e.g. 3,7,10-15")
    p.add_argument("--q", action="append", default=[], help="text (accent/case-insensitive); repeat = AND")
    p.add_argument("--any", action="append", default=[], help="text; repeat = OR")
    p.add_argument("--ref", help="transaction number substring")
    p.add_argument("--side", choices=["debit", "credit"], help="debit = money out (Nợ), credit = money in (Có)")
    p.add_argument("--min", type=Decimal, help="min amount (debit or credit)")
    p.add_argument("--max", type=Decimal)
    p.add_argument("--from", dest="dfrom", help="dd/mm/yyyy")
    p.add_argument("--to", dest="dto", help="dd/mm/yyyy")
    p.add_argument("--page", type=int)
    p.add_argument("--marked", action="store_true")
    p.add_argument("--unmarked", action="store_true")
    p.add_argument("--status", choices=["ok", "auto", "check"])


def has_filter(a) -> bool:
    return any([a.ids, a.q, a.any, a.ref, a.side, a.min is not None, a.max is not None, a.dfrom, a.dto,
                a.page, a.marked, a.unmarked, a.status])


def select(data: dict, marks: dict, a) -> list[dict]:
    ids = parse_ids(a.ids) if a.ids else None
    out = []
    for t in data["txns"]:
        e = eff(t, marks)
        blob = norm(" ".join(sum(t["cells"].values(), [])))
        blob2 = blob.replace(" ", "")
        amount = D(e.get("debit")) or D(e.get("credit"))
        if ids is not None and t["id"] not in ids:
            continue
        if a.q and not all(norm(q) in blob or norm(q).replace(" ", "") in blob2 for q in a.q):
            continue
        if a.any and not any(norm(q) in blob or norm(q).replace(" ", "") in blob2 for q in a.any):
            continue
        if a.ref and norm(a.ref).replace(" ", "") not in norm("".join(t["cells"]["ref"])):
            continue
        if a.side and not e.get(a.side):
            continue
        if a.min is not None and amount < a.min:
            continue
        if a.max is not None and amount > a.max:
            continue
        if (a.dfrom or a.dto) and e.get("date"):
            k = ddmmyyyy(e["date"])
            if (a.dfrom and k < ddmmyyyy(a.dfrom)) or (a.dto and k > ddmmyyyy(a.dto)):
                continue
        if a.page and not any(p["page"] == a.page for p in t["parts"]):
            continue
        mk = marks["marks"].get(str(t["id"]), {})
        if a.marked and not mk.get("color"):
            continue
        if a.unmarked and mk.get("color"):
            continue
        if a.status and t.get("status", "ok") != a.status:
            continue
        out.append(t)
    return out


def print_list(rows: list[dict], marks: dict, limit: int) -> None:
    deb = sum(D(eff(t, marks).get("debit")) for t in rows)
    cre = sum(D(eff(t, marks).get("credit")) for t in rows)
    print(f"{len(rows)} rows | total out (Nợ) {fmt(deb) or 0} | total in (Có) {fmt(cre) or 0}")
    for t in rows[:limit]:
        print(line(t, marks))
    if len(rows) > limit:
        print(f"... {len(rows) - limit} more (raise --limit or narrow the filter)")


# ----------------------------------------------------------------- commands
def cmd_extract(a):
    pdf = Path(a.pdf).expanduser().resolve()
    if not pdf.exists():
        sys.exit(f"ERROR: file not found: {pdf}")
    work = Path(a.work).expanduser() if a.work else WORK_ROOT / pdf.stem.replace(" ", "_")
    work.mkdir(parents=True, exist_ok=True)
    original = work / "original.pdf"
    if original.exists() and tcb_core.sha256(original) != tcb_core.sha256(pdf):
        sys.exit(f"ERROR: {work} already holds a different statement; pass --work <new dir>")
    shutil.copyfile(pdf, original)
    data = tcb_core.extract(original, work, force_ocr=a.force_ocr)
    data["source_name"] = pdf.name
    (work / "statement.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    page = pymupdf.open(original)[0]
    imgs = [i for i in page.get_image_info() if i["bbox"][0] > page.rect.width * .6 and i["bbox"][1] < 80]
    if imgs:
        page.get_pixmap(dpi=300, clip=pymupdf.Rect(imgs[0]["bbox"])).save(work / "logo.png")
    print(f"WORK {work}")
    status_text(data, {"marks": {}, "corrections": {}})


def status_text(data: dict, marks: dict) -> None:
    h, c = data["header"], tcb_core.run_checks(data, marks.get("corrections"))
    print(f"source {data.get('source_name', Path(data['source']).name)} | mode {data['mode']} | pages {h['pages']}")
    print(f"customer {h.get('customer_name')} | account {h.get('account_no')} | {h.get('currency')} | "
          f"period {h.get('period_from')} -> {h.get('period_to')} | branch {h.get('branch')}")
    print(f"transactions {c['txn_count']} | opening {fmt(data.get('opening'))} | out(Nợ) {fmt(c['sum_debit'])} | "
          f"in(Có) {fmt(c['sum_credit'])} | ending {fmt(c['last_balance'])}")
    flags = [f"{k}={'OK' if c[k] else 'FAIL'}" for k in ("total_debit_ok", "total_credit_ok", "ending_ok") if k in c]
    print(f"RECONCILE {'PASS' if c['ok'] else 'FAIL'} " + " ".join(flags) +
          (f" | bad rows: {', '.join('#%s(%s)' % (b['id'], b['why']) for b in c['rows_bad'][:10])}" if c["rows_bad"] else ""))
    st = {}
    for t in data["txns"]:
        st.setdefault(t.get("status", "ok"), []).append(t["id"])
    if data["mode"] == "ocr":
        print(f"OCR rows: ok {len(st.get('ok', []))} | auto-repaired {len(st.get('auto', []))} {st.get('auto', [])[:15]}"
              f" | NEED CHECK {len(st.get('check', []))} {st.get('check', [])[:15]}")
    mk = [k for k, v in marks["marks"].items() if v.get("color")]
    print(f"marked {len(mk)} | corrections {len(marks['corrections'])}")


def cmd_status(a):
    data, marks = load(Path(a.work))
    status_text(data, marks)


def cmd_find(a):
    data, marks = load(Path(a.work))
    print_list(select(data, marks, a), marks, a.limit)


def cmd_mark(a):
    work = Path(a.work)
    data, marks = load(work)
    if not has_filter(a):
        sys.exit("ERROR: give a filter (--ids/--q/--ref/...) - refusing to mark every row")
    from tcb_excel import color_key, COLORS
    key = color_key(a.color)
    if not key:
        sys.exit(f"ERROR: unknown colour '{a.color}'. Use: {', '.join(v[0] for v in COLORS.values())} or #RRGGBB")
    rows = select(data, marks, a)
    cols = [c.strip() for c in a.cols.split(",")] if a.cols else None
    if cols and any(c not in COLS for c in cols):
        sys.exit(f"ERROR: --cols must be among {COLS}")
    for t in rows:
        m = marks["marks"].setdefault(str(t["id"]), {})
        m["color"] = key
        if a.note:
            m["note"] = a.note
        if cols:
            m["cols"] = cols
        else:
            m.pop("cols", None)
    save_marks(work, marks)
    print(f"MARKED {len(rows)} rows as {cname(key)}" + (f" (cols {','.join(cols)})" if cols else ""))
    print_list(rows, marks, a.limit)


def cmd_unmark(a):
    work = Path(a.work)
    data, marks = load(work)
    rows = data["txns"] if a.all else select(data, marks, a) if has_filter(a) else []
    if not rows:
        sys.exit("ERROR: give a filter or --all")
    n = 0
    for t in rows:
        m = marks["marks"].get(str(t["id"]))
        if m and m.pop("color", None):
            m.pop("cols", None)
            n += 1
            if not m:
                marks["marks"].pop(str(t["id"]))
    save_marks(work, marks)
    print(f"UNMARKED {n} rows")


def cmd_note(a):
    work = Path(a.work)
    data, marks = load(work)
    for i in parse_ids(a.ids):
        marks["marks"].setdefault(str(i), {})["note"] = a.text
    save_marks(work, marks)
    print(f"NOTE set on {a.ids}")


def cmd_crop(a):
    work = Path(a.work)
    data, _ = load(work)
    t = next((x for x in data["txns"] if x["id"] == a.id), None)
    if not t:
        sys.exit("ERROR: no such id")
    doc = pymupdf.open(work / "original.pdf")
    (work / "crops").mkdir(exist_ok=True)
    for n, p in enumerate(t["parts"]):
        g = data["pages"][p["page"] - 1]["grid"]
        clip = pymupdf.Rect(g["table"][0], p["top"] - 6, g["table"][2], p["bottom"] + 1)
        out = work / "crops" / f"{a.id}_{n}.png"
        doc[p["page"] - 1].get_pixmap(dpi=a.dpi, clip=clip).save(out)
        print(out)


def cmd_fix(a):
    work = Path(a.work)
    data, marks = load(work)
    if a.field not in COLS:
        sys.exit(f"ERROR: --field must be one of {COLS}")
    val = a.value
    if a.field in AMOUNT_COLS:
        val = None if a.value in ("", "none", "null") else str(Decimal(a.value.replace(",", "")).quantize(Decimal("0.01")))
    t = next((x for x in data["txns"] if x["id"] == a.id), None)
    if not t:
        sys.exit("ERROR: no such id")
    if data["mode"] == "ocr" and a.field in AMOUNT_COLS + ["date"]:
        t[a.field] = val  # OCR reading error -> fix the extracted value itself
        t["status"] = "fixed"
        (work / "statement.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    else:
        marks["corrections"].setdefault(str(a.id), {})[a.field] = val
        save_marks(work, marks)
    c = tcb_core.run_checks(data, marks["corrections"])
    print(f"FIXED #{a.id} {a.field}={val} | RECONCILE {'PASS' if c['ok'] else 'FAIL'} bad={[b['id'] for b in c['rows_bad']][:10]}")


def default_out(work: Path, data: dict, ext: str, suffix: str = "") -> Path:
    stem = Path(data.get("source_name", "statement")).stem
    return work / "out" / f"{stem}{suffix}.{ext}"


def _fp(path: Path) -> str:
    st = path.stat()
    return f"{st.st_mtime_ns}:{st.st_size}"


def cmd_excel(a):
    work = Path(a.work)
    data, marks = load(work)
    from tcb_excel import build
    out = Path(a.out) if a.out else default_out(work, data, "xlsx")
    if out.exists() and _fp(out) != marks.get("excel_fp"):
        print("Existing Excel was edited after the last export -> syncing it first (no edits are lost).")
        _sync(work, data, marks, out)
    build(data, marks, out, work / "logo.png")
    marks["excel_fp"] = _fp(out)
    marks["excel_base"] = json.loads(json.dumps({"marks": marks["marks"], "corrections": marks["corrections"]}))
    save_marks(work, marks)
    print(f"EXCEL {out}")
    print("Cột K 'Đánh dấu' = chọn màu highlight; cột L = ghi chú. Sửa xong lưu file rồi gửi lại cho Agent.")


def cmd_sync(a):
    work = Path(a.work)
    data, marks = load(work)
    _sync(work, data, marks, Path(a.xlsx))


def _sync(work: Path, data: dict, marks: dict, xlsx: Path) -> None:
    from tcb_excel import read_back
    ex_marks, ex_corr, report = read_back(data, xlsx)
    old = {k for k, v in marks["marks"].items() if v.get("color")}
    # 3-way merge: base = state written into this workbook. Take the Excel value only where the
    # user changed it in Excel; keep changes made in chat since the export.
    base = marks.get("excel_base")
    for field, ex in (("marks", ex_marks), ("corrections", ex_corr)):
        if base is None:
            marks[field] = ex
            continue
        b, cur = base.get(field, {}), marks[field]
        for k in set(b) | set(ex):
            if ex.get(k) != b.get(k):
                if ex.get(k) is None:
                    cur.pop(k, None)
                else:
                    cur[k] = ex[k]
    save_marks(work, marks)
    new = {k for k, v in marks["marks"].items() if v.get("color")}
    print(f"SYNC marked {len(new)} (+{len(new - old)} / -{len(old - new)}) | notes {sum(1 for v in marks['marks'].values() if v.get('note'))}"
          f" | data edits {len(report)}")
    for r in report[:15]:
        print("  edit", r)
    if report:
        print("NOTE: data edits stay in Excel/analysis only. The PDF is always the bank original + highlights.")


BG_RE = re.compile(rb"q\s+1(?:\.0+)?\s+1(?:\.0+)?\s+1(?:\.0+)?\s+(?:rg|sc|scn)\s+[^Q]*?\bf\*?\s+Q")
CM_RE = re.compile(rb"(q|Q|(?:[-\d.]+\s+){6}cm)\b")


def _ctm(prefix: bytes) -> pymupdf.Matrix:
    """CTM in effect at the end of `prefix` (tracks q/Q nesting of cm operators)."""
    stack, cur = [], pymupdf.Matrix(1, 1)
    for m in CM_RE.finditer(prefix):
        tok = m.group(1)
        if tok == b"q":
            stack.append(cur)
        elif tok == b"Q":
            cur = stack.pop() if stack else pymupdf.Matrix(1, 1)
        else:
            cur = pymupdf.Matrix(*[float(x) for x in tok.split()[:6]]) * cur
    return cur


def underlay(page: pymupdf.Page, items: list) -> str:
    """Paint highlight boxes UNDER the original page content (like ink under the text).

    The bank's own drawing operators are left byte-for-byte untouched, so the page renders
    identically outside the boxes. items: [(Rect in page coords, (r,g,b)), ...]"""
    doc = page.parent
    to_pdf = ~page.transformation_matrix
    first = page.get_contents()[0]
    raw = doc.xref_stream(first)
    head = raw[:8000]
    bg = BG_RE.search(head)
    covers = [d for d in page.get_drawings()[:3] if d.get("fill") == (1.0, 1.0, 1.0)
              and d["rect"].get_area() > .8 * page.rect.get_area()]
    if bg and covers:  # opaque white page background -> insert right after it
        inv = ~_ctm(raw[:bg.start()])
        ops = [b"q %g %g %g %g %g %g cm" % tuple(inv)]
    else:
        ops = [b"q"]
    for r, rgb in items:
        q = (r * to_pdf)
        ops.append(b"%.4f %.4f %.4f rg %.3f %.3f %.3f %.3f re f" % (*rgb, q.x0, q.y0, q.width, q.height))
    ops.append(b"Q\n")
    block = b"\n".join(ops)
    if bg and covers:
        doc.update_stream(first, raw[:bg.end()] + b"\n" + block + raw[bg.end():])
        return "after-background"
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, block)
    contents = page.get_contents()
    arr = "[" + " ".join(f"{x} 0 R" for x in [xref] + contents) + "]"
    doc.xref_set_key(page.xref, "Contents", arr)
    return "prepended"


def cmd_pdf(a):
    work = Path(a.work)
    data, marks = load(work)
    from tcb_excel import color_hex
    doc = pymupdf.open(work / "original.pdf")
    rects, per_page = [], {}
    for sid, m in marks["marks"].items():
        if not m.get("color"):
            continue
        t = next((x for x in data["txns"] if str(x["id"]) == sid), None)
        if not t:
            continue
        hx = color_hex(m["color"])
        rgb = tuple(int(hx[i:i + 2], 16) / 255 for i in (0, 2, 4))
        for p in t["parts"]:
            cols = data["pages"][p["page"] - 1]["grid"]["cols"]
            spans = ([(cols[COLS.index(c)], cols[COLS.index(c) + 1]) for c in m["cols"]] if m.get("cols")
                     else [(cols[0], cols[-1])])
            for x0, x1 in spans:
                r = pymupdf.Rect(x0 + .4, p["top"] + .4, x1 - .4, p["bottom"] - .4)
                per_page.setdefault(p["page"], []).append((r, rgb))
                rects.append({"page": p["page"], "rect": [r.x0, r.y0, r.x1, r.y1]})
    for pno, items in per_page.items():
        underlay(doc[pno - 1], items)
    out = Path(a.out) if a.out else default_out(work, data, "pdf", "_highlight")
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out, garbage=1, deflate=True)
    (work / "last_pdf.json").write_text(json.dumps({"pdf": str(out), "rects": rects}), encoding="utf-8")
    print(f"PDF {out} | highlighted rows {sum(1 for m in marks['marks'].values() if m.get('color'))} | rects {len(rects)}")
    if marks["corrections"]:
        print(f"NOTE: {len(marks['corrections'])} Excel data edits are NOT written into the PDF (bank content is never altered).")
    if not a.no_verify:
        verify(work, data, out, rects)


def verify(work: Path, data: dict, out: Path, rects: list) -> bool:
    import numpy as np
    a_doc, b_doc = pymupdf.open(work / "original.pdf"), pymupdf.open(out)
    if a_doc.page_count != b_doc.page_count:
        print(f"VERIFY FAIL page count {a_doc.page_count} vs {b_doc.page_count}")
        return False
    z = 1.5
    bad_pages, hl_pages = [], 0
    for i in range(a_doc.page_count):
        pa = a_doc[i].get_pixmap(matrix=pymupdf.Matrix(z, z), alpha=False)
        pb = b_doc[i].get_pixmap(matrix=pymupdf.Matrix(z, z), alpha=False)
        A = np.frombuffer(pa.samples, np.uint8).reshape(pa.h, pa.w, pa.n)
        B = np.frombuffer(pb.samples, np.uint8).reshape(pb.h, pb.w, pb.n)
        diff = (A != B).any(axis=2)
        allowed = np.zeros_like(diff)
        for r in rects:
            if r["page"] == i + 1:
                x0, y0, x1, y1 = (int(v * z) for v in r["rect"])
                allowed[max(y0 - 2, 0):y1 + 3, max(x0 - 2, 0):x1 + 3] = True
        outside = int((diff & ~allowed).sum())
        if allowed.any():
            hl_pages += 1
        if outside:
            bad_pages.append((i + 1, outside))
        if data["mode"] == "text" and a_doc[i].get_text() != b_doc[i].get_text():
            bad_pages.append((i + 1, "text layer changed"))
    ok = not bad_pages
    print(f"VERIFY {'PASS' if ok else 'FAIL'} | {a_doc.page_count} pages compared pixel-by-pixel with the bank original | "
          f"{hl_pages} pages carry highlights | outside highlights: {'identical' if ok else bad_pages[:5]}")
    return ok


def cmd_verify(a):
    work = Path(a.work)
    data, _ = load(work)
    lp = json.loads((work / "last_pdf.json").read_text(encoding="utf-8"))
    sys.exit(0 if verify(work, data, Path(a.pdf or lp["pdf"]), lp["rects"]) else 1)


# ----------------------------------------------------------------- cli
SKILL_DIR = Path(__file__).resolve().parent.parent
KIT_ROOT = SKILL_DIR.parent.parent


def cmd_version(a):
    v = (KIT_ROOT / "VERSION").read_text(encoding="utf-8").strip() if (KIT_ROOT / "VERSION").exists() else "dev"
    be = tcb_core.ocr_backend()
    ocr = {"vision": "available (macOS Vision)", "windows": "available (Windows OCR)"}.get(
        be, "NOT available on this machine -> text PDFs only")
    print(f"stmt {v} | python {sys.version.split()[0]} | pymupdf {pymupdf.__version__} | OCR {ocr}")


def cmd_guide(a):
    """Print the usage guide (the skill text) - for conversations where the skill is not loaded."""
    for name in ("pia-bank-statement", "pia-statement-feedback"):
        f = SKILL_DIR.parent / name / "SKILL.md"
        if f.exists():
            body = f.read_text(encoding="utf-8").split("---", 2)[-1].strip()
            print(body + "\n")


def run_feedback(argv: list[str]) -> None:
    sys.path.insert(0, str(SKILL_DIR.parent / "pia-statement-feedback" / "scripts"))
    import feedback
    sys.argv = ["stmt feedback"] + argv
    feedback.main()


def main():
    for stream in (sys.stdout, sys.stderr):  # Vietnamese output on Windows consoles
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    if len(sys.argv) > 1 and sys.argv[1] == "feedback":
        return run_feedback(sys.argv[2:])
    ap = argparse.ArgumentParser(prog="stmt", description=__doc__)
    sp = ap.add_subparsers(dest="cmd", required=True)

    p = sp.add_parser("extract", help="read a statement PDF into a work dir")
    p.add_argument("pdf")
    p.add_argument("--work")
    p.add_argument("--force-ocr", action="store_true")
    p.set_defaults(fn=cmd_extract)

    p = sp.add_parser("status")
    p.add_argument("work")
    p.set_defaults(fn=cmd_status)

    for name, fn, hlp in (("find", cmd_find, "list matching transactions"),
                          ("mark", cmd_mark, "highlight matching transactions"),
                          ("unmark", cmd_unmark, "remove highlight")):
        p = sp.add_parser(name, help=hlp)
        p.add_argument("work")
        add_filters(p)
        p.add_argument("--limit", type=int, default=30)
        if name == "mark":
            p.add_argument("--color", "--mau", dest="color", default="vàng")
            p.add_argument("--note")
            p.add_argument("--cols", help="only these columns, e.g. debit,credit,balance (default: whole row)")
        if name == "unmark":
            p.add_argument("--all", action="store_true")
        p.set_defaults(fn=fn)

    p = sp.add_parser("note")
    p.add_argument("work")
    p.add_argument("--ids", required=True)
    p.add_argument("--text", required=True)
    p.set_defaults(fn=cmd_note)

    p = sp.add_parser("crop", help="PNG of one transaction row (for visual check)")
    p.add_argument("work")
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--dpi", type=int, default=140)
    p.set_defaults(fn=cmd_crop)

    p = sp.add_parser("fix", help="correct one extracted value")
    p.add_argument("work")
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--field", required=True)
    p.add_argument("--value", required=True)
    p.set_defaults(fn=cmd_fix)

    p = sp.add_parser("excel")
    p.add_argument("work")
    p.add_argument("--out")
    p.set_defaults(fn=cmd_excel)

    p = sp.add_parser("sync", help="read highlights/notes/edits back from an edited Excel")
    p.add_argument("work")
    p.add_argument("--xlsx", required=True)
    p.set_defaults(fn=cmd_sync)

    p = sp.add_parser("pdf", help="bank original + highlights, then pixel-verify")
    p.add_argument("work")
    p.add_argument("--out")
    p.add_argument("--no-verify", action="store_true")
    p.set_defaults(fn=cmd_pdf)

    p = sp.add_parser("verify")
    p.add_argument("work")
    p.add_argument("--pdf")
    p.set_defaults(fn=cmd_verify)

    sp.add_parser("version").set_defaults(fn=cmd_version)
    sp.add_parser("guide", help="print the usage guide").set_defaults(fn=cmd_guide)
    sp.add_parser("feedback", help="lesson memory: load | add | list | retire")

    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
