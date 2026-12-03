"""Render the demo invoice PDFs in samples/ from app/sample_data.py.

    .venv/Scripts/python tools/make_samples.py

Each sample picks one of four layouts with its `template` key, so the files
look like they came from different vendors' billing systems:

    modern   colour header band, initials badge, light tables   (Helvetica)
    classic  big title on the right, grey boxed tables           (Helvetica)
    elegant  letterhead with a centred name and thin rules       (Times)
    typed    plain print-out with dashed rules                   (Courier)

Samples with scan=True are then turned into what a mailroom scanner makes: a
grey, slightly crooked, stamped picture of the page with no text layer.

Text-layer rules, so a plain extractor (pdfplumber) reads clean lines:
  * every label/value pair, item row and totals row is one line of text, e.g.
    "Invoice No. INV-30418" or "Poster, A2, 200gsm matte 120 14.00 1,680.00";
  * a description that is too long is printed smaller (then narrower), never wrapped;
  * when two blocks sit side by side, the right one is set half a line lower,
    because lines that share a baseline get merged into one by extractors;
  * the vendor name is the first line of text on the page.
Every run writes the same bytes (fixed PDF timestamps, random seed per sample),
so file hashes stay stable.
"""
import io
import random
import sys
import time
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.colors import Color, HexColor, white
from reportlab.lib.pagesizes import letter
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.sample_data import SAMPLES  # noqa: E402  (needs ROOT on the path)

OUT_DIR = ROOT / "samples"
PAGE_W, PAGE_H = letter                     # 612 x 792 points (72 points = 1 inch)
LEFT, RIGHT = 50, PAGE_W - 50               # side margins
PAD = 8                                     # space between a table cell's edge and its text
INK, MUTED, RULE = HexColor("#1f2328"), HexColor("#5b6670"), HexColor("#d3d8de")
NUMERIC_COLUMNS = {"Qty", "Unit Price", "Rate", "Amount", "Line Total"}   # right-aligned
INVOICE_NO_LABELS = {"Invoice No.", "Invoice #", "Invoice Number", "Invoice No"}
SCAN_DPI = 150


# ---------------------------------------------------------------- helpers

def money(value):
    """Decimal('2600.00') -> '2,600.00'. Negatives keep a leading minus."""
    return f"{value:,.2f}"


def tint(color, strength):
    """Mix a colour with white: strength 1 is the colour itself, 0 is white."""
    return Color(*(1 - strength * (1 - v) for v in color.rgb()))


def put(c, x, y, text, font, size, color=INK, align="left", space=0, width=None):
    """Draw one line of text with its baseline at y.

    space: letter spacing. Keep it under 3 pt or extractors split the word into letters.
    width: if the text is wider than this, make it fit on one line: first a smaller
        size, at most 25% smaller (extractors group letters into lines by their top
        edge, so much smaller letters would land on a line of their own), then
        narrower letters (horizontal scaling) for whatever still sticks out."""
    squeeze = 1.0
    if width and stringWidth(text, font, size) > width:
        size = max(0.75 * size, size * width / stringWidth(text, font, size))
        squeeze = min(1.0, width / stringWidth(text, font, size))
    w = (stringWidth(text, font, size) + space * (len(text) - 1)) * squeeze
    x -= {"left": 0, "center": w / 2, "right": w}[align]
    t = c.beginText(x, y)
    t.setFont(font, size)
    t.setFillColor(color)
    t.setCharSpace(space)
    t.setHorizScale(100 * squeeze)
    t.textOut(text)
    c.drawText(t)


def hline(c, x0, x1, y, color=RULE, width=0.5, dash=None):
    """Horizontal rule; `dash` like [2, 2] makes it dashed."""
    c.setStrokeColor(color)
    c.setLineWidth(width)
    c.setDash(dash or [])
    c.line(x0, y, x1, y)


def box(c, x, y, w, h, edge, fill=None):
    """Rectangle with a thin border, optionally filled."""
    c.setStrokeColor(edge)
    c.setLineWidth(0.6)
    if fill is not None:
        c.setFillColor(fill)
    c.rect(x, y, w, h, stroke=1, fill=fill is not None)


def table_rows(s):
    """Item rows as the strings to print. A statement lists past invoices instead."""
    if "statement_rows" in s:
        return [(day, ref, text, money(amount), status)
                for day, ref, text, amount, status in s["statement_rows"]]
    return [(text, str(qty), money(price), money(amount))
            for text, qty, price, amount in s["lines"]]


def columns(s, rows, x0, x1, font, bold, size):
    """(left x, width, align) for each column. A column is as wide as its widest
    cell (at least 56 pt); the Description column takes the width that is left."""
    names = s["columns"]
    widths = [max(56, 2 * PAD + max([stringWidth(name, bold, size)] +
                                    [stringWidth(row[i], font, size) for row in rows]))
              for i, name in enumerate(names)]
    desc = next(i for i, name in enumerate(names) if "Description" in name)
    widths[desc] += (x1 - x0) - sum(widths)
    cols, x = [], x0
    for name, w in zip(names, widths):
        cols.append((x, w, "right" if name in NUMERIC_COLUMNS else "left"))
        x += w
    return cols


def draw_row(c, cols, cells, y, font, size, color=INK):
    """One table row on baseline y. Text cells shrink to stay on one line."""
    for (x, w, align), text in zip(cols, cells):
        if align == "right":
            put(c, x + w - PAD, y, text, font, size, color, "right")
        else:
            put(c, x + PAD, y, text, font, size, color, width=w - 2 * PAD)


# ---------------------------------------------------------------- layouts
# Coordinates are PDF points from the bottom-left corner; y goes up the page.

def draw_modern(c, s):
    """Colour band with an initials badge, airy tables (Helvetica)."""
    accent, v = HexColor(s["accent"]), s["vendor"]
    pale = tint(accent, 0.25)                       # light text on the band

    # Band across the top: badge, vendor name and contacts, title.
    c.setFillColor(accent)
    c.rect(0, PAGE_H - 112, PAGE_W, 112, stroke=0, fill=1)
    c.setFillColor(white)
    c.roundRect(LEFT, 711, 50, 50, 9, stroke=0, fill=1)
    initials = "".join(word[0] for word in v["name"].split()[:2])
    put(c, LEFT + 25, 729, initials, "Helvetica-Bold", 19, accent, "center")
    put(c, 116, 746, v["name"], "Helvetica-Bold", 19, white)
    put(c, 116, 730, f"{v['lines'][0]}, {v['lines'][1]}", "Helvetica", 9, pale)
    put(c, 116, 717, "   |   ".join(v["lines"][2:]), "Helvetica", 9, pale)
    put(c, RIGHT, 732, s["title"], "Helvetica-Bold", 26, white, "right", space=1.5)

    # Bill-to on the left; invoice details in a tinted panel on the right. The
    # panel starts level with the bill-to name, its rows half a line (7 pt) off
    # the left-hand lines: extracted text reads "BILL TO", then the name.
    top = 640
    put(c, LEFT, top, "BILL TO", "Helvetica-Bold", 7.5, accent, space=1)
    for i, line in enumerate(s["bill_to"], 1):
        put(c, LEFT, top - 14 * i, line, "Helvetica-Bold" if i == 1 else "Helvetica", 10)
    meta, first = s["meta"], top - 21
    panel_top, panel_bottom = first + 16, first - 9 - 14 * (len(meta) - 1)
    c.setFillColor(tint(accent, 0.07))
    c.roundRect(300, panel_bottom, RIGHT - 300, panel_top - panel_bottom, 6, stroke=0, fill=1)
    value_x = 314 + max(stringWidth(label, "Helvetica", 9) for label, _ in meta) + 16
    for i, (label, value) in enumerate(meta):
        y = first - 14 * i
        put(c, 314, y, label, "Helvetica", 9, MUTED)
        put(c, value_x, y, value, "Helvetica-Bold", 9.5, width=RIGHT - 12 - value_x)

    # Items: tinted header row, a hairline under each row.
    y = min(top - 14 * len(s["bill_to"]), panel_bottom) - 30
    rows = table_rows(s)
    cols = columns(s, rows, LEFT, RIGHT, "Helvetica", "Helvetica-Bold", 9.5)
    c.setFillColor(tint(accent, 0.1))
    c.rect(LEFT, y - 22, RIGHT - LEFT, 22, stroke=0, fill=1)
    draw_row(c, cols, s["columns"], y - 14.5, "Helvetica-Bold", 8.5, accent)
    y -= 22
    for row in rows:
        draw_row(c, cols, row, y - 16.5, "Helvetica", 9.5)
        y -= 26
        hline(c, LEFT, RIGHT, y, RULE, 0.6)

    # Totals on the right; the last row (the amount to pay) on an accent bar.
    *rest, (due_label, due) = s["totals"]
    y -= 8
    for label, amount in rest:
        y -= 18
        put(c, 360, y, label, "Helvetica", 9.5, MUTED)
        put(c, RIGHT - 10, y, money(amount), "Helvetica", 9.5, INK, "right")
    y -= 32
    c.setFillColor(accent)
    c.roundRect(350, y - 10, RIGHT - 350, 28, 5, stroke=0, fill=1)
    put(c, 360, y, due_label, "Helvetica-Bold", 10.5, white)
    put(c, RIGHT - 10, y, money(due), "Helvetica-Bold", 12, white, "right")
    put(c, RIGHT, y - 26, "All amounts in USD", "Helvetica", 7.5, MUTED, "right")

    # Notes below the totals (beside them, their lines would merge with the totals).
    y -= 62
    put(c, LEFT, y, "NOTES", "Helvetica-Bold", 7.5, accent, space=1)
    for note in s["notes"]:
        y -= 13
        put(c, LEFT, y, note, "Helvetica", 9, MUTED)
    c.setFillColor(accent)
    c.rect(0, 0, PAGE_W, 8, stroke=0, fill=1)


def draw_classic(c, s):
    """Big title on the right, grey boxed tables (Helvetica)."""
    dark, v = HexColor(s["accent"]), s["vendor"]
    grey, edge = HexColor("#e9ebee"), HexColor("#9aa1a9")

    put(c, LEFT, 744, v["name"], "Helvetica-Bold", 16, dark)
    for i, line in enumerate(v["lines"]):
        put(c, LEFT, 730 - 12 * i, line, "Helvetica", 9, MUTED)
    # Title at 30 pt, or smaller to fit 250 pt (text width grows with font size).
    # Its top sits at y=748 whatever the size, a little below the vendor name.
    size = min(30, 30 * 250 / stringWidth(s["title"], "Helvetica-Bold", 30))
    put(c, RIGHT, 748 - 0.72 * size, s["title"], "Helvetica-Bold", size, tint(dark, 0.55), "right")

    # Details box under the title: grey label cells, white value cells.
    x0, label_w, y = 372, 86, 712
    for label, value in s["meta"]:
        y -= 18
        box(c, x0, y, label_w, 18, edge, grey)
        box(c, x0 + label_w, y, RIGHT - x0 - label_w, 18, edge)
        put(c, x0 + 6, y + 6, label, "Helvetica-Bold", 8.5, dark)
        put(c, x0 + label_w + 6, y + 6, value, "Helvetica", 9)

    # Bill-to and ship-to boxes. Ship-to lines are centred in a box as tall as
    # the bill-to box, which also keeps them off the bill-to baselines.
    y = min(y, 690) - 20
    parties = [("BILL TO", s["bill_to"])] + ([("SHIP TO", s["ship_to"])] if s.get("ship_to") else [])
    height = 26 + 13 * len(s["bill_to"])
    for i, (title, lines) in enumerate(parties):
        x = LEFT + 262 * i
        box(c, x, y - height, 250, height, edge)
        box(c, x, y - 16, 250, 16, edge, grey)
        put(c, x + 6, y - 11.5, title, "Helvetica-Bold", 8, dark, space=0.8)
        first = y - 29 - 13 * (len(s["bill_to"]) - len(lines)) / 2
        for j, line in enumerate(lines):
            put(c, x + 8, first - 13 * j, line, "Helvetica", 9.5)
    y -= height + 18

    # Items: boxed grid with a grey header; the box is at least six rows tall.
    rows = table_rows(s)
    cols = columns(s, rows, LEFT, RIGHT, "Helvetica", "Helvetica-Bold", 9)
    body = 20 * max(len(rows), 6)
    box(c, LEFT, y - 20, RIGHT - LEFT, 20, edge, grey)
    box(c, LEFT, y - 20 - body, RIGHT - LEFT, body, edge)
    for x, _, _ in cols[1:]:
        c.line(x, y, x, y - 20 - body)
    draw_row(c, cols, s["columns"], y - 13.5, "Helvetica-Bold", 8.5, dark)
    for i, row in enumerate(rows):
        draw_row(c, cols, row, y - 33.5 - 20 * i, "Helvetica", 9)
    y -= 20 + body

    # Totals box hangs under the last money column, its labels under the price
    # column when they fit. The last row is the amount to pay.
    n = max(i for i, col in enumerate(cols) if col[2] == "right")
    vx, vw, _ = cols[n]
    lw = max(stringWidth(label, "Helvetica-Bold", 8.5) for label, _ in s["totals"]) + 2 * PAD
    if cols[n - 1][2] == "right":
        lw = max(lw, cols[n - 1][1])
    for i, (label, amount) in enumerate(s["totals"]):
        y -= 18
        box(c, vx - lw, y, lw, 18, edge, grey)
        box(c, vx, y, vw, 18, edge)
        put(c, vx - lw + PAD, y + 6, label, "Helvetica-Bold", 8.5, dark)
        last = i == len(s["totals"]) - 1
        put(c, vx + vw - PAD, y + 6, money(amount), "Helvetica-Bold" if last else "Helvetica", 9, INK, "right")
    put(c, vx + vw, y - 12, "All amounts in USD", "Helvetica", 7.5, MUTED, "right")

    y -= 40
    put(c, LEFT, y, "Notes", "Helvetica-Bold", 9, dark)
    for note in s["notes"]:
        y -= 12.5
        put(c, LEFT, y, note, "Helvetica", 9)
    put(c, PAGE_W / 2, 36, "Page 1 of 1", "Helvetica", 7.5, MUTED, "center")


def draw_elegant(c, s):
    """Letterhead: centred serif name, thin rules, no boxes (Times)."""
    accent, v = HexColor(s["accent"]), s["vendor"]
    put(c, PAGE_W / 2, 736, v["name"], "Times-Roman", 24, accent, "center", space=0.8)
    put(c, PAGE_W / 2, 720, f"{v['lines'][0]}  ·  {v['lines'][1]}", "Times-Roman", 9.5, MUTED, "center")
    put(c, PAGE_W / 2, 708, f"{v['lines'][2]}  ·  {v['lines'][3]}", "Times-Roman", 9.5, MUTED, "center")
    hline(c, LEFT, RIGHT, 694, accent, 0.7)
    hline(c, LEFT, RIGHT, 691.5, accent, 0.3)

    # Bill-to on the left. Title and details on the right, labels right-aligned
    # to a gutter; detail rows sit half a line (7 pt) below the left-hand lines.
    top = 660
    put(c, LEFT, top, "Billed to", "Times-Italic", 9.5, MUTED)
    for i, line in enumerate(s["bill_to"], 1):
        put(c, LEFT, top - 14 * i, line, "Times-Roman", 10.5)
    put(c, RIGHT, top + 4, s["title"], "Times-Roman", 16, accent, "right", space=1.8)
    first = top - 21
    for i, (label, value) in enumerate(s["meta"]):
        y = first - 14 * i
        put(c, 396, y, label, "Times-Italic", 9.5, MUTED, "right")
        put(c, 406, y, value, "Times-Roman", 10.5, width=RIGHT - 406)

    # Items between accent rules, hairlines between rows.
    y = min(top - 14 * len(s["bill_to"]), first - 14 * (len(s["meta"]) - 1)) - 30
    rows = table_rows(s)
    cols = columns(s, rows, LEFT, RIGHT, "Times-Roman", "Times-Bold", 10.5)
    hline(c, LEFT, RIGHT, y, accent, 0.8)
    draw_row(c, cols, s["columns"], y - 14, "Times-Bold", 10, accent)
    y -= 20
    hline(c, LEFT, RIGHT, y, accent, 0.4)
    for i, row in enumerate(rows):
        draw_row(c, cols, row, y - 15.5, "Times-Roman", 10.5)
        y -= 24
        if i < len(rows) - 1:
            hline(c, LEFT, RIGHT, y, RULE, 0.4)
    hline(c, LEFT, RIGHT, y, accent, 0.8)

    # Totals: labels right-aligned to a gutter; double rule above the amount to pay.
    *rest, (due_label, due) = s["totals"]
    y -= 6
    for label, amount in rest:
        y -= 17
        put(c, 466, y, label, "Times-Roman", 10.5, MUTED, "right")
        put(c, RIGHT, y, money(amount), "Times-Roman", 10.5, INK, "right")
    y -= 10
    hline(c, 300, RIGHT, y, accent, 0.4)
    hline(c, 300, RIGHT, y - 2.5, accent, 0.4)
    y -= 20
    put(c, 466, y, due_label, "Times-Bold", 12, accent, "right")
    put(c, RIGHT, y, money(due), "Times-Bold", 12, accent, "right")
    put(c, RIGHT, y - 16, "All amounts in US dollars", "Times-Italic", 8.5, MUTED, "right")

    y -= 52
    for note in s["notes"]:
        put(c, LEFT, y, note, "Times-Italic", 10.5, MUTED)
        y -= 14
    hline(c, LEFT, RIGHT, 50, accent, 0.4)


def draw_typed(c, s):
    """Plain print-out from a small office: one monospaced font, dashed rules (Courier)."""
    v, dash = s["vendor"], [2, 2]
    put(c, LEFT, 740, v["name"], "Courier-Bold", 15)
    for i, line in enumerate(v["lines"]):
        put(c, LEFT, 726 - 12 * i, line, "Courier", 9.5)
    put(c, RIGHT, 728, s["title"], "Courier-Bold", 20, align="right")

    # Details on the right, half a line (6 pt) below the address lines.
    meta = s["meta"]
    value_x = 356 + max(stringWidth(label, "Courier", 9.5) for label, _ in meta) + 14
    for i, (label, value) in enumerate(meta):
        put(c, 356, 708 - 12 * i, label, "Courier", 9.5)
        put(c, value_x, 708 - 12 * i, value, "Courier-Bold", 9.5)

    y = min(690, 708 - 12 * (len(meta) - 1)) - 22
    put(c, LEFT, y, "BILL TO", "Courier-Bold", 9.5)
    for line in s["bill_to"]:
        y -= 12
        put(c, LEFT, y, line, "Courier", 9.5)

    y -= 26
    rows = table_rows(s)
    cols = columns(s, rows, LEFT, RIGHT, "Courier", "Courier-Bold", 9.5)
    hline(c, LEFT, RIGHT, y, INK, 0.7, dash)
    draw_row(c, cols, s["columns"], y - 13, "Courier-Bold", 9.5)
    y -= 19
    hline(c, LEFT, RIGHT, y, INK, 0.7, dash)
    for row in rows:
        draw_row(c, cols, row, y - 15, "Courier", 9.5)
        y -= 18
    y -= 6
    hline(c, LEFT, RIGHT, y, INK, 0.7, dash)

    *rest, (due_label, due) = s["totals"]
    for label, amount in rest:
        y -= 15
        put(c, 380, y, label, "Courier", 9.5)
        put(c, RIGHT - PAD, y, money(amount), "Courier", 9.5, align="right")
    y -= 8
    hline(c, 380, RIGHT, y, INK, 0.7)
    hline(c, 380, RIGHT, y - 2, INK, 0.7)
    y -= 16
    put(c, 380, y, due_label, "Courier-Bold", 10.5)
    put(c, RIGHT - PAD, y, money(due), "Courier-Bold", 10.5, align="right")
    put(c, RIGHT - PAD, y - 14, "Amounts in USD", "Courier", 8, MUTED, "right")

    y -= 46
    for note in s["notes"]:
        put(c, LEFT, y, note, "Courier", 9)
        y -= 12


TEMPLATES = {"modern": draw_modern, "classic": draw_classic,
             "elegant": draw_elegant, "typed": draw_typed}


# ---------------------------------------------------------------- scans

def stamp(img, text, rng):
    """Ink `text` onto the page like a rubber stamp: framed, tilted, patchy."""
    first, _, rest = text.partition(" ")            # "RECEIVED" / "NOV 26 2026"
    w, h = 360, 120
    ink = Image.new("L", (w, h), 255)
    draw = ImageDraw.Draw(ink)
    draw.rounded_rectangle((3, 3, w - 4, h - 4), radius=12, outline=0, width=5)
    draw.rounded_rectangle((13, 13, w - 14, h - 14), radius=7, outline=0, width=2)
    draw.text((w / 2, 50), first, font=ImageFont.load_default(size=44), fill=0,
              anchor="mm", stroke_width=1, stroke_fill=0)
    draw.text((w / 2, 88), rest, font=ImageFont.load_default(size=28), fill=0, anchor="mm")
    # Patchy ink: small blotches where the stamp did not take.
    blotches = Image.frombytes("L", (w, h), rng.randbytes(w * h)).filter(ImageFilter.GaussianBlur(1.5))
    ink = ImageChops.lighter(ink, blotches.point(lambda v: 255 if v > 140 else 0))
    ink = ink.point(lambda v: 90 + v * 165 // 255)  # mid-grey ink, not black
    ink = ink.rotate(7, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255)
    x, y = int(img.width * 0.6), int(img.height * 0.17)   # blank space right of the bill-to
    area = (x, y, x + ink.width, y + ink.height)
    img.paste(ImageChops.multiply(img.crop(area), ink), area)


def save_scan(pdf_bytes, s, path):
    """Save the page as a mailroom scanner would: a 150 dpi grey picture, stamped,
    fed in slightly crooked, with speckle and soft focus. Image only: no text layer."""
    rng = random.Random(s["id"])                   # same noise on every run
    page = pdfium.PdfDocument(pdf_bytes)[0]
    size = (round(PAGE_W * SCAN_DPI / 72), round(PAGE_H * SCAN_DPI / 72))   # 1275 x 1650 px
    # pdfium rounds the height up by a pixel; crop back to exactly 8.5 x 11 in.
    img = page.render(scale=SCAN_DPI / 72, grayscale=True).to_pil().crop((0, 0, *size))
    if s.get("stamp"):
        stamp(img, s["stamp"], rng)
    img = img.rotate(0.7, resample=Image.Resampling.BICUBIC, fillcolor=255)
    noise = Image.frombytes("L", img.size, rng.randbytes(img.width * img.height))
    img = Image.blend(img, noise, 0.07).filter(ImageFilter.GaussianBlur(0.6))
    # A scanner names the file and knows nothing about its content, so the title
    # is the file name. Fixed dates keep the bytes identical between runs.
    when = time.strptime("2026-11-26 09:32:14", "%Y-%m-%d %H:%M:%S")
    img.save(path, "PDF", resolution=SCAN_DPI, title=path.stem, creationDate=when, modDate=when)


# ---------------------------------------------------------------- main

def pdf_title(s):
    """Document title such as "INVOICE INV-30418" (no number if none is printed)."""
    number = next((value for label, value in s["meta"] if label in INVOICE_NO_LABELS), None)
    return f"{s['title']} {number}" if number else s["title"]


def render(s):
    """Draw one sample with its layout and return the PDF bytes."""
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=letter, invariant=True)    # invariant: fixed timestamp and file ID
    c.setTitle(pdf_title(s))
    c.setAuthor(s["vendor"]["name"])
    TEMPLATES[s["template"]](c, s)
    c.showPage()
    c.save()
    return buf.getvalue()


def main():
    OUT_DIR.mkdir(exist_ok=True)
    for s in SAMPLES:
        path = OUT_DIR / s["file"]
        if s["scan"]:
            save_scan(render(s), s, path)
        else:
            path.write_bytes(render(s))
        print(f"samples/{s['file']}  ({s['template']}{', scanned' if s['scan'] else ''})")


if __name__ == "__main__":
    main()
