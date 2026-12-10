---
name: pia-bank-statement
description: "Techcombank bank statement (Sổ phụ kiêm phiếu báo nợ/có, T24) toolkit: read the PDF (text or flattened/printed), find and highlight transactions, export an Excel that reproduces the statement layout for review/editing, sync edits back, and export a PDF that is the bank original pixel-for-pixel plus highlights. Use for any Techcombank / TCB statement, sao kê, sổ phụ, highlight giao dịch, xuất Excel/PDF sao kê."
---

# PIA Bank Statement

One CLI does everything. Never parse the PDF yourself, never read `statement.json`/`marks.json` into context.

```bash
STMT=~/.pia-statement-agent/bin/stmt                          # macOS / Linux
# Windows PowerShell: & "$env:USERPROFILE\.pia-statement-agent\bin\stmt.cmd" <command> ...
# Missing? Install once (~1-2 min, no admin rights), then continue:
#   macOS:   curl -fsSL https://raw.githubusercontent.com/alextran8320/pia-bank-statement/main/install.sh | bash
#   Windows: powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://raw.githubusercontent.com/alextran8320/pia-bank-statement/main/install.ps1 | iex"
```

## Pipeline

| Step | Command | Prints |
|---|---|---|
| 1. Read | `$STMT extract "<pdf>"` | `WORK <dir>` + summary + `RECONCILE PASS/FAIL` |
| 2. Inspect | `$STMT status <dir>` / `$STMT find <dir> [filters]` | compact rows `#id date ±amount bal … \| ref \| remitter \| details [colour] <status>` |
| 3. Highlight | `$STMT mark <dir> [filters] --color <c> [--note "…"] [--cols debit,credit]` | count + rows |
| 4. Excel | `$STMT excel <dir>` | `EXCEL <path>` |
| 5. Sync Excel edits | `$STMT sync <dir> --xlsx <path>` | marks/notes/data-edit counts |
| 6. PDF | `$STMT pdf <dir>` | `PDF <path>` + `VERIFY PASS/FAIL` |

- `extract` prints `WORK <dir>`: pass that `<dir>` as the first positional argument of every other command.
- `--limit` only shortens what is printed; `mark`/`unmark` always apply to every matching row (the first output line gives the full count).
- `<dir>` defaults to `~/Documents/PIA-Statements/<pdf-name>/`; outputs go to `<dir>/out/`. Re-use an existing `<dir>`; only re-`extract` for a new PDF.
- Text PDFs extract in ~1 s. Flattened PDFs ("Print to PDF", no text layer) use the OS OCR (macOS Vision / Windows OCR): ~4 s/page in parallel (≈1 min for 18 pages), cached per page. Give `extract` a long timeout (≥ 10 min) or run it in the background; if it is interrupted, run the same command again — it resumes from the cache. Tell the user it takes about a minute before starting.

## Filters (find / mark / unmark)

`--ids 3,7,10-15` · `--q "text"` (repeat = AND, accent/case/space-insensitive, searches every column) · `--any "a" --any "b"` (OR) · `--ref FT2600…` · `--side debit|credit` (debit = Nợ = money out, credit = Có = money in) · `--min N --max N` (VND, on debit/credit) · `--from dd/mm/yyyy --to dd/mm/yyyy` · `--page N` · `--marked` · `--unmarked` · `--status auto|check` · `--limit N` (default 30).

Map the user's words to filters, e.g. "tô vàng các khoản nhận từ Vietcombank trên 100 triệu" → `mark <dir> --q vietcombank --side credit --min 100000000 --color vàng`.
Run `find` first when the request is fuzzy; if it matches > 30 rows or looks wrong, show the count + a few rows and ask before `mark`.

T24 wording (descriptions are unaccented): ATM withdrawal `RUT TIEN` / `ATM` · card purchase `GD THE` / `POS` · e-wallet/QR `THANH TOAN QUA` / `MOCA` / `VNPAY` · transfer `chuyen tien` / `CK` / `\BNK` · interest `LAI` · fee `PHI` (refs `CHG…`, fee/VAT columns) · salary `LUONG`. When unsure, `find --any` with 2–3 synonyms and check the hits before marking.

Colours: `vàng` (default), `xanh lá`, `hồng`, `cam`, `xanh dương`, `tím`, or `#RRGGBB`. `--cols` limits the highlight to columns: `date,remitter,remitter_bank,details,ref,debit,credit,fee,vat,balance`. `unmark <dir> [filters] | --all`. `note <dir> --ids 5 --text "…"` adds an internal note (Excel only).

## Accuracy gate (do not skip)

- `RECONCILE PASS` = every row satisfies previous balance − debit + credit (± fee/VAT) = balance, and the totals and the ending balance match the bank's own footer. Only then report numbers as correct.
- OCR mode resolves every row by itself: multi-pass reading with table rules erased, cell re-reads, and a global solver over the running balance + bank footer totals. `auto-repaired [...]` = proven by the chain and totals (trusted).
  `NEED CHECK [...]` should be empty. Only if it is not (badly photographed/skewed page): `$STMT crop <dir> --id N` → look → `$STMT fix <dir> --id N --field debit|credit|fee|vat|balance|date --value 123,000` until `RECONCILE PASS`. Never crop whole pages.
- `VERIFY PASS` after `pdf` = every page was compared pixel-by-pixel with the bank original and nothing changed outside the highlight boxes. If `VERIFY FAIL`, do not deliver the file; report it.

After any change to highlights, re-export every file already delivered in this conversation (Excel and/or PDF), not just the one the user named. `excel` never loses user edits: if the existing workbook was edited since the last export, it is synced first.

## Excel the user edits

Sheet `Sao ke`: columns A–J reproduce the statement (Times New Roman, sizes, bold/italic, yellow bilingual header, dashed grid, original line breaks, A4 landscape print). Column K `Đánh dấu` = colour drop-down (colours the row live), L `Ghi chú` = note. Hand-painted rows are also detected on sync. Users may edit A–J for their own analysis; `sync` records those as data edits.

## Integrity rule (hard)

The PDF output is always the bank's original file + highlight ink underneath the text. Data edits from Excel are never written into the PDF, and there is no command to change amounts, names, dates, balances or to build a statement from scratch. If asked to alter bank content in the PDF, or to make a document that passes as an unmodified Techcombank statement with different figures, refuse briefly (it would be a falsified bank document) and offer the allowed options: highlight, notes in Excel, a separate clearly-labelled summary.

## Errors

- `ERROR: … already holds a different statement` → add `--work <new dir>`.
- `sha256 mismatch` on sync → the Excel belongs to another statement; ask for the right file.
- Grid not found on a page (not a T24 statement layout) → tell the user this format is not supported yet.
