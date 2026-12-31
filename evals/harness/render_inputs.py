"""Render fixture sources into input files for each case.

Usage: python render_inputs.py [caseNN ...]   (default: all cases)
"""
import json, os, re, shutil, sys, zlib
from pathlib import Path
from fpdf import FPDF
from docx import Document
from PIL import Image, ImageDraw, ImageFont

CASES = Path(__file__).resolve().parents[1] / "fixtures" / "cases"
FONT = "C:/Windows/Fonts/malgun.ttf"
FONT_B = "C:/Windows/Fonts/malgunbd.ttf"


def lines(md):
    for raw in md.splitlines():
        s = raw.rstrip().replace("**", "")
        if not s.strip():
            yield ("blank", "")
        elif s.lstrip().startswith("#"):
            yield ("h", s.lstrip("# ").strip())
        elif s.lstrip().startswith(("- ", "* ")):
            yield ("b", s.lstrip()[2:])
        else:
            yield ("p", s.strip())


def to_pdf(md, out, linkedin=False):
    pdf = FPDF()
    pdf.add_font("M", "", FONT)
    pdf.add_font("M", "B", FONT_B)
    pdf.set_auto_page_break(True, 15)
    pdf.add_page()
    if linkedin:
        pdf.set_font("M", "", 8)
        pdf.cell(0, 5, "www.linkedin.com/in/example-profile", new_x="LMARGIN", new_y="NEXT")
    for kind, text in lines(md):
        if kind == "blank":
            pdf.ln(2)
        elif kind == "h":
            pdf.set_font("M", "B", 13 if not linkedin else 12)
            pdf.multi_cell(0, 7, text, new_x="LMARGIN", new_y="NEXT")
        elif kind == "b":
            pdf.set_font("M", "", 10)
            pdf.multi_cell(0, 5.5, "• " + text, new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.set_font("M", "", 10)
            pdf.multi_cell(0, 5.5, text, new_x="LMARGIN", new_y="NEXT")
    if linkedin:
        pdf.set_font("M", "", 8)
        pdf.cell(0, 5, "Page 1 of 1", new_x="LMARGIN", new_y="NEXT")
    pdf.output(str(out))


def to_docx(md, out):
    d = Document()
    for kind, text in lines(md):
        if kind == "h":
            d.add_heading(text, level=2)
        elif kind == "b":
            d.add_paragraph(text, style="List Bullet")
        elif kind == "p":
            d.add_paragraph(text)
    d.save(str(out))


def to_hwp(out):
    # Not a readable HWP: OLE-like signature plus compressed noise, to test the fallback path.
    head = bytes.fromhex("D0CF11E0A1B11AE1") + b"\x00" * 24 + "HWP Document File".encode("ascii")
    out.write_bytes(head + zlib.compress(os.urandom(4000)))


def to_png(md, out):
    font = ImageFont.truetype(FONT, 22)
    bold = ImageFont.truetype(FONT_B, 26)
    width, margin, rows = 1100, 50, []
    for kind, text in lines(md):
        f = bold if kind == "h" else font
        prefix = "• " if kind == "b" else ""
        text = prefix + text
        line = ""
        for ch in text:
            if f.getlength(line + ch) > width - 2 * margin:
                rows.append((line, f)); line = ""
            line += ch
        rows.append((line, f))
    h = margin * 2 + 34 * len(rows)
    img = Image.new("RGB", (width, h), "white")
    dr = ImageDraw.Draw(img)
    y = margin
    for text, f in rows:
        dr.text((margin, y), text, fill="black", font=f)
        y += 34
    img.save(out)


def render(case_dir):
    case = json.loads((case_dir / "case.json").read_text(encoding="utf-8"))
    inp = case_dir / "inputs"
    hidden = case_dir / "hidden"
    shutil.rmtree(inp, ignore_errors=True); shutil.rmtree(hidden, ignore_errors=True)
    inp.mkdir()
    src = lambda n: (case_dir / n).read_text(encoding="utf-8")
    made = []
    for name in case.get("inputs", []):
        out = inp / name
        if name == "resume.pdf":
            to_pdf(src("resume_source.md"), out)
        elif name == "resume.docx":
            to_docx(src("resume_source.md"), out)
        elif name == "cover_letter.docx":
            to_docx(src("cover_letter_source.md"), out)
        elif name == "linkedin.pdf":
            to_pdf(src("resume_source.md"), out, linkedin=True)
        elif name == "resume.hwp":
            to_hwp(out)
        elif name == "portfolio.pdf":
            to_pdf(src("portfolio_source.md"), out)
        elif name == "portfolio_README.md":
            shutil.copy(case_dir / "portfolio_source.md", out)
        elif name == "posting.png":
            to_png(src("posting.md"), out)
        else:
            continue
        made.append(name)
    for key, rel in case.get("on_request", {}).items():
        hidden.mkdir(exist_ok=True)
        if rel == "resume.pdf":
            to_pdf(src("resume_source.md"), hidden / rel)
            made.append("hidden/" + rel)
    return made


if __name__ == "__main__":
    names = sys.argv[1:] or sorted(p.name for p in CASES.iterdir() if p.is_dir())
    for n in names:
        print(n, render(CASES / n))
