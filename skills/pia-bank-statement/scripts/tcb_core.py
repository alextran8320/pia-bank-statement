"""Techcombank T24 statement ("Sổ phụ kiêm phiếu báo nợ/có") -> structured JSON.

Works on two kinds of source PDF:
  * text   - real text layer (e.g. downloaded from T24 / iLovePDF)
  * ocr    - glyphs flattened to vector paths (e.g. "Microsoft Print to PDF") -> macOS Vision OCR

Geometry comes from the vector grid (yellow header band + dashed lines), never from guesses,
so every transaction keeps its exact page rectangle for highlighting later.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import re
import unicodedata
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pymupdf

COLS = ["date", "remitter", "remitter_bank", "details", "ref",
        "debit", "credit", "fee", "vat", "balance"]
AMOUNT_COLS = ["debit", "credit", "fee", "vat", "balance"]
# column boundaries of the T24 template, as offsets (pt) inside an 798-pt-wide table
TEMPLATE = [0, 60, 132, 216, 336, 426, 510, 594, 660, 720, 798]
DATE_RE = re.compile(r"(\d{2})[/.](\d{2})[/.](\d{4})")
AMT_RE = re.compile(r"-?\s?\d{1,3}(?:[,.]\d{3})*\.\d{2}|-?\d+\.\d{2}")
OCR_JUNK = " :;,.'\"`=_~|•·!*¦"


# ----------------------------------------------------------------- helpers
def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


OCR_DIGIT_MAP = str.maketrans({"O": "0", "o": "0", "D": "0", "Q": "0", "ĩ": "1", "í": "1", "ì": "1",
                              "l": "1", "I": "1", "|": "1", "S": "5", "B": "8"})


def parse_amount(text: str, ocr: bool = False) -> str | None:
    """Return a canonical decimal string ('-1234.00') or None.

    T24 always prints 2 decimals, so the value is all digits / 100. This survives OCR
    reading '.' for ',' or dropping separators. In OCR mode a '-' that is followed by a
    space or '=' is a dashed-grid artefact, not a sign.
    """
    if not text:
        return None
    t = text.strip()
    if ocr:
        t = t.translate(OCR_DIGIT_MAP)
    m = re.search(r"\d[\d,.\s]*\d", t)
    if not m:
        return None
    body = m.group(0)
    if not ocr and not re.search(r"\.\d{2}$", body):
        return None
    lead = t[:m.start()]
    # a minus glued to the number is a sign; '- 123' or '= 123' is a dashed-line artefact (OCR)
    sign = lead.endswith("-") and (not ocr or "=" not in lead)
    v = (Decimal(int(re.sub(r"\D", "", body))) / 100).quantize(Decimal("0.01"))
    return str(-v if sign else v)


def D(x) -> Decimal:
    return Decimal(x) if x not in (None, "") else Decimal(0)


def _cluster(values, tol):
    """values: list of (key, weight, extra) -> list of [mean_key, total_weight, min_extra, max_extra]."""
    out = []
    for k, w, lo, hi in sorted(values):
        if out and abs(k - out[-1][0]) <= tol:
            c = out[-1]
            c[0] = (c[0] * c[1] + k * w) / (c[1] + w) if (c[1] + w) else k
            c[1] += w
            c[2] = min(c[2], lo)
            c[3] = max(c[3], hi)
        else:
            out.append([k, w, lo, hi])
    return out


# ----------------------------------------------------------------- grid
def page_grid(page: pymupdf.Page) -> dict | None:
    yellow = None
    hs, vs = [], []  # (y, len, x0, x1) / (x, len, y0, y1)
    for dr in page.get_drawings():
        fill = dr.get("fill")
        r = dr["rect"]
        if fill and len(fill) >= 3 and fill[0] > .9 and fill[1] > .9 and fill[2] < .2 and r.width > 300:
            if yellow is None or r.width > yellow.width:
                yellow = pymupdf.Rect(r)
        stroke = dr["type"] in ("s", "fs")
        for it in dr["items"]:
            if it[0] == "l" and stroke:
                a, b = it[1], it[2]
                if abs(a.y - b.y) < .6 and abs(a.x - b.x) > .5:
                    hs.append(((a.y + b.y) / 2, abs(a.x - b.x), min(a.x, b.x), max(a.x, b.x)))
                elif abs(a.x - b.x) < .6 and abs(a.y - b.y) > .5:
                    vs.append(((a.x + b.x) / 2, abs(a.y - b.y), min(a.y, b.y), max(a.y, b.y)))
            elif it[0] == "re":
                rr = it[1]
                if rr.height < 1.5 and rr.width > .5:
                    hs.append(((rr.y0 + rr.y1) / 2, rr.width, rr.x0, rr.x1))
                elif rr.width < 1.5 and rr.height > .5:
                    vs.append(((rr.x0 + rr.x1) / 2, rr.height, rr.y0, rr.y1))
                elif stroke and rr.width > 300 and rr.height > 5:
                    hs += [(rr.y0, rr.width, rr.x0, rr.x1), (rr.y1, rr.width, rr.x0, rr.x1)]
                    vs += [(rr.x0, rr.height, rr.y0, rr.y1), (rr.x1, rr.height, rr.y0, rr.y1)]
    if yellow is None:
        return None
    x0, x1, width = yellow.x0, yellow.x1, yellow.width
    scale = width / TEMPLATE[-1]
    vcl = [c for c in _cluster([v for v in vs if x0 - 3 <= v[0] <= x1 + 3], 2.0) if c[1] > 40]
    cols = []
    for off in TEMPLATE:
        guess = x0 + off * scale
        near = [c[0] for c in vcl if abs(c[0] - guess) < 4]
        cols.append(min(near, key=lambda x: abs(x - guess)) if near else guess)
    bottom = max([c[3] for c in vcl] or [page.rect.height - 40])
    hcl = [c for c in _cluster([h for h in hs if h[2] >= x0 - 3 and h[3] <= x1 + 3
                                and yellow.y1 + .5 < h[0] < bottom + 2], 1.6)
           if (c[3] - c[2]) > .6 * width]
    ys = [yellow.y1] + [c[0] for c in hcl if c[0] < bottom - 1] + [bottom]
    bands = [(a, b) for a, b in zip(ys, ys[1:]) if b - a >= 4]
    return {"table": [round(x0, 2), round(yellow.y0, 2), round(x1, 2), round(bottom, 2)],
            "header_bottom": round(yellow.y1, 2),
            "cols": [round(c, 2) for c in cols],
            "bands": [[round(a, 2), round(b, 2)] for a, b in bands]}


# ----------------------------------------------------------------- text sources
def native_lines(page: pymupdf.Page) -> list[dict]:
    out = []
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            spans = [s for s in ln["spans"] if s["text"].strip()]
            if not spans:
                continue
            # split a visual line into per-span pieces so columns never merge
            for s in spans:
                x0, y0, x1, y1 = s["bbox"]
                out.append({"t": s["text"].strip(), "x0": x0, "y0": y0, "x1": x1, "y1": y1})
    return out


def ocr_backend() -> str:
    """'vision' (macOS), 'windows' (Windows.Media.Ocr) or '' (none)."""
    if sys.platform == "darwin":
        try:
            import ocrmac  # noqa: F401
            return "vision"
        except Exception:
            return ""
    if sys.platform == "win32":
        try:
            import winocr  # noqa: F401
            return "windows"
        except Exception:
            return ""
    return ""


def _ocr_png(png: Path, langs: tuple) -> list[tuple]:
    """-> [(text, conf, x0, y0, x1, y1)] with coordinates normalised 0..1, origin top-left."""
    backend = ocr_backend()
    if backend == "vision":
        from ocrmac import ocrmac
        res = ocrmac.OCR(str(png), language_preference=list(langs), recognition_level="accurate").recognize()
        return [(t, float(c), x, 1 - y - h, x + w, 1 - y) for t, c, (x, y, w, h) in res]
    if backend == "windows":
        import winocr
        from PIL import Image
        img = Image.open(png)
        W, H = img.size
        res = None
        # Vietnamese OCR pack if installed, else English (T24 table text is unaccented anyway)
        for lang in (["vi", "en"] if "vi-VT" in langs else ["en"]):
            try:
                res = winocr.recognize_pil_sync(img, lang)
                break
            except Exception:
                continue
        if res is None:
            raise SystemExit("ERROR: Windows OCR has no usable language (install the English or Vietnamese OCR pack)")
        out = []
        for line in res.get("lines", []):
            ws = line.get("words") or []
            rects = [w["bounding_rect"] for w in ws if w.get("bounding_rect")]
            if not rects:
                continue
            x0 = min(r["x"] for r in rects); y0 = min(r["y"] for r in rects)
            x1 = max(r["x"] + r["width"] for r in rects); y1 = max(r["y"] + r["height"] for r in rects)
            out.append((line.get("text", ""), 1.0, x0 / W, y0 / H, x1 / W, y1 / H))
        return out
    raise SystemExit("ERROR: this PDF has no text layer and no OCR engine is available on this machine "
                     "(macOS Vision or Windows OCR required)")


def ocr_lines(page: pymupdf.Page, cache: Path, dpi: int = 300, clip: pymupdf.Rect | None = None,
              langs: tuple = ("vi-VT", "en-US")) -> list[dict]:
    """OCR of a page (or a clip of it); boxes returned in page coordinates. Cached."""
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    png = cache.with_suffix(".png")
    page.get_pixmap(dpi=dpi, clip=clip).save(png)
    r = clip or page.rect
    out = []
    for text, conf, x0, y0, x1, y1 in _ocr_png(png, langs):
        out.append({"t": text.strip(), "conf": round(conf, 3),
                    "x0": r.x0 + x0 * r.width, "y0": r.y0 + y0 * r.height,
                    "x1": r.x0 + x1 * r.width, "y1": r.y0 + y1 * r.height})
    cache.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    png.unlink(missing_ok=True)
    return out


def split_by_cols(line: dict, cols: list[float]) -> list[dict]:
    """OCR may merge text from two neighbouring columns into one box: cut it at column lines."""
    cuts = [c for c in cols[1:-1] if line["x0"] + 3 < c < line["x1"] - 3]
    if not cuts:
        return [line]
    t, x0, x1 = line["t"], line["x0"], line["x1"]
    pieces, start_i, start_x = [], 0, x0
    for c in cuts:
        i = round((c - x0) / (x1 - x0) * len(t))
        sp = [j for j in range(max(start_i, i - 4), min(len(t), i + 5)) if t[j] == " "]
        if sp:
            i = min(sp, key=lambda j: abs(j - i))
        pieces.append({**line, "t": t[start_i:i].strip(), "x0": start_x, "x1": c})
        start_i, start_x = i, c
    pieces.append({**line, "t": t[start_i:].strip(), "x0": start_x, "x1": x1})
    return [p for p in pieces if p["t"]]


def col_of(x0: float, x1: float, cols: list[float]) -> int | None:
    cx = (x0 + x1) / 2
    for i in range(len(cols) - 1):
        if cols[i] - 1 <= cx < cols[i + 1] + 1:
            return i
    return None


FOOTER_RE = re.compile(r"Printed Time|Printed user|Ngày giờ in|Phiếu này được in|This paper is printed|not to sign", re.I)


def assign(lines: list[dict], grid: dict, ocr: bool) -> list[list[list[dict]]]:
    """Place text pieces into [band][col] using the vector grid."""
    cols, bands = grid["cols"], grid["bands"]
    ty1 = grid["table"][3]
    foot = min([l["y0"] for l in lines if FOOTER_RE.search(l["t"])] + [ty1 + 2])
    cells = [[[] for _ in COLS] for _ in bands]
    for ln in lines:
        if not ln["t"] or ln["y0"] < grid["header_bottom"] - 1 or ln["y0"] >= foot - 1 or ln["y1"] > ty1 + 2:
            continue
        for piece in (split_by_cols(ln, cols) if ocr else [ln]):
            ci = col_of(piece["x0"], piece["x1"], cols)
            if ci is None:
                continue
            cy = (piece["y0"] + piece["y1"]) / 2
            if COLS[ci] == "balance":  # balance is printed at the very top of its row
                bi = min(range(len(bands)), key=lambda k: abs(bands[k][0] - piece["y0"]))
            else:
                bi = next((k for k, (a, b) in enumerate(bands) if a - 1 <= cy < b + 1), None)
            if bi is not None:
                cells[bi][ci].append(piece)
    return cells


def strip_accents(s: str) -> str:
    """T24 prints transaction text without diacritics; Vision sometimes invents them."""
    s = s.replace("Đ", "D").replace("đ", "d")
    return "".join(ch for ch in unicodedata.normalize("NFD", s) if unicodedata.category(ch) != "Mn")


def clean_cell(col: str, text: str, ocr: bool) -> str:
    t = text.strip(OCR_JUNK) if ocr else text.strip()
    if ocr and col not in AMOUNT_COLS:
        t = strip_accents(t)
        if col == "ref":
            t = re.sub(r"^(FT\d{10,})\s*\\?\s*(BNK|BKB)$", r"\1\\\2", t)
    return t


# ----------------------------------------------------------------- extraction
def _amount_clip(grid: dict) -> pymupdf.Rect:
    cols = grid["cols"]
    return pymupdf.Rect(cols[5] - 1, grid["header_bottom"] - 8, cols[10] + 1, grid["table"][3] + 2)


def _ocr_page_job(args) -> int:
    """Worker: fill the OCR cache of one page (full page + two digit passes). Safe to re-run."""
    pdf, pno, cache = args
    page = pymupdf.open(pdf)[pno]
    ocr_lines(page, Path(cache) / f"p{pno + 1}.json")
    grid = page_grid(page)
    if grid:
        for dpi in (600, 900):
            ocr_lines(page, Path(cache) / f"p{pno + 1}_amt{dpi}.json", dpi=dpi, clip=_amount_clip(grid),
                      langs=("en-US",))
    return pno


def prefetch_ocr(pdf: Path, n_pages: int, cache: Path, workers: int = 4) -> None:
    from concurrent.futures import ProcessPoolExecutor
    todo = [(str(pdf), i, str(cache)) for i in range(n_pages) if not (cache / f"p{i + 1}_amt900.json").exists()]
    if not todo:
        return
    print(f"[ocr] reading {len(todo)} page(s) with {workers} workers (resumable)...", file=sys.stderr, flush=True)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for done, _ in enumerate(ex.map(_ocr_page_job, todo), 1):
            if done % 5 == 0 or done == len(todo):
                print(f"[ocr] {done}/{len(todo)}", file=sys.stderr, flush=True)


def extract(pdf: Path, work: Path, force_ocr: bool = False) -> dict:
    doc = pymupdf.open(pdf)
    mode = "ocr" if force_ocr or len(doc[0].get_text().strip()) < 50 else "text"
    ocr = mode == "ocr"
    cache = work / "ocr"
    cache.mkdir(parents=True, exist_ok=True)
    if ocr and not ocr_backend():
        raise SystemExit("ERROR: this PDF has no text layer (printed/scanned) and no OCR engine is available here "
                         "(needs macOS Vision or Windows OCR). Text PDFs still work.")
    if ocr:
        prefetch_ocr(pdf, doc.page_count, cache, workers=max(2, min(6, (os.cpu_count() or 4) // 2)))

    pages, txns, header_lines = [], [], []
    opening, summary = None, {}
    for pno, page in enumerate(doc):
        grid = page_grid(page)
        lines = ocr_lines(page, cache / f"p{pno + 1}.json") if ocr else native_lines(page)
        if pno == 0:
            header_lines = sorted(lines, key=lambda l: (round(l["y0"] / 3), l["x0"]))
        pages.append({"w": round(page.rect.width, 2), "h": round(page.rect.height, 2), "grid": grid})
        if grid is None:
            continue
        cells = assign(lines, grid, ocr)
        cand = [{k: [] for k in AMOUNT_COLS} for _ in grid["bands"]]
        if ocr:  # extra high-resolution, digits-only passes over the amount columns
            clip = _amount_clip(grid)
            for dpi in (600, 900):
                extra = ocr_lines(page, cache / f"p{pno + 1}_amt{dpi}.json", dpi=dpi, clip=clip, langs=("en-US",))
                for bi, row in enumerate(assign(extra, grid, True)):
                    for ci, k in enumerate(COLS):
                        if k in AMOUNT_COLS:
                            cand[bi][k] += [p["t"] for p in row[ci]]
        for bi, (top, bot) in enumerate(grid["bands"]):
            c = {}
            for i, k in enumerate(COLS):
                ps = sorted(cells[bi][i], key=lambda p: (round(p["y0"]), p["x0"]))
                c[k] = [x for x in (clean_cell(k, p["t"], ocr) for p in ps) if x]
            if not any(c.values()):
                continue
            label = " ".join(sum(c.values(), [])).lower()
            amounts = {k: parse_amount(" ".join(c[k]), ocr) for k in AMOUNT_COLS}
            if bi == len(grid["bands"]) - 1:  # last row of a page has no closing line: hug the text
                ink = max(p["y1"] for row in cells[bi] for p in row)
                bot = round(min(bot, ink + 3), 2)
            band = {"page": pno + 1, "top": top, "bottom": bot}
            if "đầu kỳ" in label or "opening balance" in label or "dau ky" in label:
                opening = next((v for v in amounts.values() if v), None)
                summary["opening_band"] = band
                continue
            if "doanh số" in label or "total volume" in label or "doanh so" in label:
                summary["total_debit"], summary["total_credit"] = amounts["debit"], amounts["credit"]
                summary["total_band"] = band
                continue
            if "cuối kỳ" in label or "ending balance" in label or "cuoi ky" in label:
                summary["ending"] = next((v for v in amounts.values() if v), None)
                summary["ending_band"] = band
                continue
            dm = DATE_RE.search(" ".join(c["date"]).translate(OCR_DIGIT_MAP) if ocr else " ".join(c["date"]))
            if ocr and not dm:  # tiny date missed on the page pass -> re-read just that cell
                cols = grid["cols"]
                clip = pymupdf.Rect(cols[0], top, cols[1], min(bot, top + 14))
                cell = ocr_lines(page, cache / f"p{pno + 1}_d{bi}.json", dpi=900, clip=clip, langs=("en-US",))
                dm = DATE_RE.search(" ".join(x["t"] for x in cell).translate(OCR_DIGIT_MAP))
                if dm:
                    c["date"] = [dm.group(0)]
            if not dm and txns and not c["ref"] and not any(amounts[k] for k in ("debit", "credit")):
                prev = txns[-1]  # continuation of a row broken across a page
                prev["parts"].append(band)
                for k in COLS:
                    prev["cells"][k] += c[k]
                continue
            t = {"id": len(txns) + 1,
                 "date": f"{dm.group(1)}/{dm.group(2)}/{dm.group(3)}" if dm else None,
                 "cells": c, **amounts, "parts": [band]}
            if ocr:
                t["_cand"] = {k: [v for v in [amounts[k]] + [parse_amount(x, True) for x in cand[bi][k]] if v]
                              for k in AMOUNT_COLS}
            txns.append(t)

    data = {"source": str(pdf), "sha256": sha256(pdf), "mode": mode,
            "header": {**parse_header(header_lines), "pages": doc.page_count},
            "opening": opening, "summary": summary, "pages": pages, "txns": txns}
    if ocr:
        solve_chain(data)
    data["checks"] = run_checks(data)
    return data


# ----------------------------------------------------------------- OCR chain solver
def _variants(prev: Decimal, a: dict) -> list[Decimal]:
    d, c, f, v = (D(a.get(k)) for k in ("debit", "credit", "fee", "vat"))
    return [prev - d + c, prev - d + c - f - v, prev - d + c + f - v]


def _combos(cand: dict) -> list[dict]:
    """Small cartesian product of candidate readings (most-voted first)."""
    opts = {}
    for k in ("debit", "credit", "fee", "vat"):
        vals = [x for x, _ in Counter(cand.get(k, [])).most_common(3)]
        opts[k] = vals or [None]
    out = []
    for d in opts["debit"]:
        for c in opts["credit"]:
            for f in opts["fee"]:
                for v in opts["vat"]:
                    out.append({"debit": d, "credit": c, "fee": f, "vat": v})
    return out


def _bal_cands(cand: dict) -> list[Decimal]:
    seen = []
    for x, _ in Counter(cand.get("balance", [])).most_common():
        for y in (D(x), -D(x)):  # sign may be lost/added by the dashed line
            if y not in seen:
                seen.append(y)
    return seen


def _fits(prev, t) -> list[tuple]:
    hits = []
    for b in _bal_cands(t["_cand"]):
        for a in _combos(t["_cand"]):
            if b in _variants(prev, a):
                hits.append((b, a))
    return hits


def solve_chain(data: dict) -> None:
    """Pick, per row, the OCR readings that make the running balance reconcile.

    status: ok (readings agree) | auto (repaired from the balance chain, confirmed by the next row)
            | check (could not be proven -> agent must look at the crop and `fix`)."""
    prev = D(data["opening"])
    txns = data["txns"]
    for i, t in enumerate(txns):
        hits = _fits(prev, t)
        nxt = txns[i + 1] if i + 1 < len(txns) else None
        if hits:
            b, a = hits[0]
            if len({h[0] for h in hits}) > 1 and nxt:  # ambiguous: let the next row decide
                b, a = next(((b2, a2) for b2, a2 in hits if _fits(b2, nxt)), hits[0])
            t.update({k: (str(a[k]) if a[k] is not None else None) for k in a})
            t["balance"], t["status"] = str(b), "ok"
        else:
            # balance proven by the next row -> amount = difference
            proven = next((b for b in _bal_cands(t["_cand"]) if nxt and _fits(b, nxt)), None)
            if proven is not None:
                delta = prev - proven
                side = "debit" if delta > 0 else "credit"
                for k in ("debit", "credit"):
                    t[k] = str(abs(delta)) if k == side else None
                if t.get("fee") or t.get("vat"):  # fee rows: keep fee/vat, no auto amount
                    t["debit"] = t["credit"] = None
                    t["status"] = "check"
                else:
                    t["status"] = "auto"
                t["balance"] = str(proven)
            elif nxt is None and data["summary"].get("ending"):
                t["balance"], t["status"] = data["summary"]["ending"], "check"
            else:
                # amount looks fine but balance unreadable -> compute it, verify with next row
                a = _combos(t["_cand"])[0]
                b = _variants(prev, a)[0]
                ok = bool(nxt and _fits(b, nxt)) and (a["debit"] or a["credit"])
                t.update({k: a[k] for k in a})
                t["balance"], t["status"] = str(b), ("auto" if ok else "check")
        prev = D(t["balance"])
        t.pop("_cand", None)


def parse_header(lines: list[dict]) -> dict:
    text = "\n".join(l["t"] for l in lines)

    def g(pat, flags=0):
        m = re.search(pat, text, flags)
        return m.group(1).strip(" :") if m else None

    h = {
        "bank": g(r"(NGÂN HÀNG[^\n]*)"),
        "branch": g(r"Branch:\s*([^\n]+)"),
        "tax_code": g(r"MST/\s*Tax code:\s*(\d+)"),
        "customer_name": g(r"Customer name:\s*([^\n]+)"),
        "customer_id": g(r"Customer ID:\s*(\d+)"),
        "address": g(r"Address:\s*([^\n]+)"),
        "currency": g(r"Currency:\s*([A-Z]{3})"),
        "account_no": g(r"Account No:\s*(\d+)"),
        "account_type": g(r"Type of Account:\s*([^\n]+)"),
        "account_name": g(r"Account name:\s*([^\n]+)"),
        "printed_time": None,
        "printed_user": g(r"Printed user:\s*(\S+)"),
    }
    pd = re.search(r"Printed Time:\s*(\d\d/\d\d/\d{4})", text)
    pt = re.search(r"(\d{1,2}:\d{2}:\d{2})\s*-\s*Người in", text)
    if pd:
        h["printed_time"] = f"{pd.group(1)}   - {pt.group(1)}" if pt else pd.group(1)
    m = re.search(r"From\s*(\d\d/\d\d/\d{4}).{0,30}?To\s*(\d\d/\d\d/\d{4})", text, re.S)
    h["period_from"], h["period_to"] = (m.group(1), m.group(2)) if m else (None, None)
    return h


# ----------------------------------------------------------------- checks
def run_checks(data: dict, corrections: dict | None = None) -> dict:
    """Running-balance reconciliation: every row must satisfy prev - debit + credit (+/- fee, vat) = balance."""
    corrections = corrections or {}
    bad = []
    prev = D(data.get("opening"))
    tot_d = tot_c = Decimal(0)
    for t in data["txns"]:
        v = {k: corrections.get(str(t["id"]), {}).get(k, t.get(k)) for k in AMOUNT_COLS}
        dbt, cr, fee, vat = D(v["debit"]), D(v["credit"]), D(v["fee"]), D(v["vat"])
        tot_d += dbt
        tot_c += cr
        if v["balance"] is None:
            bad.append({"id": t["id"], "why": "missing balance"})
            continue
        bal = D(v["balance"])
        cands = [prev - dbt + cr, prev - dbt + cr - fee - vat, prev - dbt + cr + fee - vat]
        if bal not in cands:
            bad.append({"id": t["id"], "why": f"expected {cands[0]} got {bal}"})
        if not t.get("date"):
            bad.append({"id": t["id"], "why": "missing date"})
        prev = bal
    s = data.get("summary", {})
    res = {
        "txn_count": len(data["txns"]),
        "rows_bad": bad,
        "sum_debit": str(tot_d), "sum_credit": str(tot_c),
        "last_balance": str(prev),
    }
    if s.get("total_debit") is not None:
        res["total_debit_ok"] = D(s["total_debit"]) == tot_d
    if s.get("total_credit") is not None:
        res["total_credit_ok"] = D(s["total_credit"]) == tot_c
    if s.get("ending") is not None:
        res["ending_ok"] = D(s["ending"]) == prev
    res["ok"] = not bad and all(res.get(k, True) for k in ("total_debit_ok", "total_credit_ok", "ending_ok"))
    return res
