#!/usr/bin/env python3
"""Branded .docx builder: Markdown -> pandoc (brand-styled reference doc) -> python-docx polish.

Polish = cover/title block, header (logo + title), footer (page X of Y), table styling, optional TOC.
Brand comes from the brand-kit skill. Needs: pandoc; python-docx (venv of this skill).

  docx_kit.py build report.md -o report.docx --title "Relatório" --subtitle "Q4" --author "Acme" --cover --toc
  docx_kit.py reference -o ref.docx        # just the brand-styled pandoc reference doc
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import importlib.util
import shutil
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

# ───────────────────────────── brand ─────────────────────────────

def _brand_module():
    here = Path(__file__).resolve()
    for cand in (here.parents[2] / "brand-kit" / "scripts" / "brand.py",
                 Path.home() / ".nexus-platform" / "skills" / "brand-kit" / "scripts" / "brand.py"):
        if cand.is_file():
            spec = importlib.util.spec_from_file_location("nexus_brand", cand)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    sys.exit("brand-kit skill not found (expected next to docx-design or in ~/.nexus-platform/skills)")


def load_brand(name: str | None = None) -> dict:
    return _brand_module().resolve(name)[0]


def rgb(hex_: str) -> RGBColor:
    return RGBColor.from_string(hex_.lstrip("#").upper())


def _hex(h: str) -> str:
    return h.lstrip("#").upper()

# ───────────────────────────── xml helpers ─────────────────────────────

def set_font(style_or_run, name: str) -> None:
    """Set all four font slots and drop theme overrides (otherwise Word keeps the theme font)."""
    el = style_or_run.element if hasattr(style_or_run, "element") else style_or_run._element
    rpr = el.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    for attr in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
        rfonts.attrib.pop(qn(attr), None)
    for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        rfonts.set(qn(attr), name)


def shade(el_pr, fill_hex: str) -> None:
    for old in el_pr.findall(qn("w:shd")):
        el_pr.remove(old)
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), _hex(fill_hex))
    el_pr.append(shd)


def border(parent_pr, side: str, color: str, sz: int = 8, space: int = 4) -> None:
    pbdr = parent_pr.find(qn("w:pBdr"))
    if pbdr is None:
        pbdr = OxmlElement("w:pBdr")
        parent_pr.append(pbdr)
    b = OxmlElement(f"w:{side}")
    b.set(qn("w:val"), "single")
    b.set(qn("w:sz"), str(sz))
    b.set(qn("w:space"), str(space))
    b.set(qn("w:color"), _hex(color))
    pbdr.append(b)


def add_field(paragraph, instr: str, dirty: bool = False) -> None:
    def fc(kind):
        r = paragraph.add_run()
        f = OxmlElement("w:fldChar")
        f.set(qn("w:fldCharType"), kind)
        if dirty and kind == "begin":
            f.set(qn("w:dirty"), "true")
        r._r.append(f)
        return r
    fc("begin")
    r = paragraph.add_run()
    it = OxmlElement("w:instrText")
    it.set(qn("xml:space"), "preserve")
    it.text = f" {instr} "
    r._r.append(it)
    fc("separate")
    paragraph.add_run("1" if "PAGE" in instr else " ")
    fc("end")

# ───────────────────────────── reference doc ─────────────────────────────

def style_reference(doc: Document, b: dict) -> None:
    c, f, sc = b["colors"], b["fonts"], b["type_scale_pt"]
    if "Source Code" not in {s.name for s in doc.styles}:  # pandoc's reference omits it; its id must be SourceCode
        doc.styles.add_style("Source Code", WD_STYLE_TYPE.PARAGRAPH).base_style = doc.styles["Normal"]

    have = {s.name for s in doc.styles}

    def st(name, font=None, size=None, color=None, bold=None, italic=None, before=None, after=None, line=None):
        if name not in have:  # e.g. "Caption" is absent from pandoc's reference
            return None
        with warnings.catch_warnings():  # python-docx falls back to style_id for oddly-cased names
            warnings.simplefilter("ignore", UserWarning)
            s = doc.styles[name]
        if font:
            set_font(s, font)
        if size:
            s.font.size = Pt(size)
        if color:
            s.font.color.rgb = rgb(color)
        if bold is not None:
            s.font.bold = bold
        if italic is not None:
            s.font.italic = italic
        if not hasattr(s, "paragraph_format"):  # character style (Hyperlink, Verbatim Char)
            return s
        pf = s.paragraph_format
        if name in ("Title", "Subtitle", "Author", "Date"):
            pf.alignment = WD_ALIGN_PARAGRAPH.LEFT  # pandoc centers the title block
        if before is not None:
            pf.space_before = Pt(before)
        if after is not None:
            pf.space_after = Pt(after)
        if line:
            pf.line_spacing = line
        return s

    for n in ("Normal", "Body Text", "First Paragraph", "Compact"):
        st(n, f["body"], sc["body"], c["text"], line=1.2, after=6 if n != "Compact" else 2)
    st("Title", f["heading"], sc["display"], c["primary"], True, before=0, after=6)
    st("Subtitle", f["body"], sc["h2"], c["muted"], False, after=14)
    st("Author", f["body"], sc["body"], c["muted"], after=2)
    st("Date", f["body"], sc["body"], c["muted"], after=12)
    for n, size, col, bef, aft in (("Heading 1", sc["h1"], c["primary"], 22, 8),
                                   ("Heading 2", sc["h2"], c["secondary"], 16, 6),
                                   ("Heading 3", sc["h3"], c["text"], 12, 4)):
        s = st(n, f["heading"], size, col, True, False, bef, aft)
        if s is not None:
            s.paragraph_format.keep_with_next = True
    for n in ("Heading 4", "Heading 5", "Heading 6"):
        st(n, f["heading"], sc["body"] + 1, c["muted"], True, False, 10, 3)
    for n in ("Image Caption", "Table Caption", "Caption"):
        st(n, f["body"], sc["caption"], c["muted"], italic=True, before=2, after=10)
    bt = st("Block Text", f["body"], sc["body"], c["muted"], italic=True, before=8, after=8)
    if bt is not None:
        ppr = bt.element.get_or_add_pPr()
        border(ppr, "left", c["accent"], sz=24, space=10)
        shade(ppr, c["surface"])
        bt.paragraph_format.left_indent = Cm(0.6)
    sc_ = st("Source Code", f["mono"], max(sc["caption"], sc["body"] - 1.5), c["text"], line=1.1)
    if sc_ is not None:
        shade(sc_.element.get_or_add_pPr(), c["surface"])
    st("Verbatim Char", f["mono"], None, c["text"])
    hl = st("Hyperlink", None, None, c["secondary"])
    if hl is not None:
        hl.font.underline = True
    st("Footnote Text", f["body"], sc["caption"], c["muted"])


def make_reference(b: dict, out: Path) -> Path:
    pandoc = shutil.which("pandoc") or sys.exit("missing: pandoc -- install with: brew install pandoc | apt-get install pandoc")
    data = subprocess.run([pandoc, "--print-default-data-file", "reference.docx"], capture_output=True, check=True).stdout
    out.write_bytes(data)
    doc = Document(str(out))
    style_reference(doc, b)
    doc.save(str(out))
    return out

# ───────────────────────────── polish ─────────────────────────────

def logo_for(b: dict, dark_bg: bool = False) -> str | None:
    lg = b.get("logo", {})
    p = lg.get("dark_bg" if dark_bg else "light_bg") or lg.get("light_bg")
    return p if p and Path(p).is_file() and Path(p).suffix.lower() in (".png", ".jpg", ".jpeg") else None


def set_page(doc: Document, page: str, margin_cm: float) -> None:
    for s in doc.sections:
        s.page_width, s.page_height = (Cm(21.0), Cm(29.7)) if page == "A4" else (Cm(21.59), Cm(27.94))
        s.left_margin = s.right_margin = Cm(margin_cm)
        s.top_margin, s.bottom_margin = Cm(margin_cm + 0.5), Cm(margin_cm)
        s.header_distance = s.footer_distance = Cm(1.1)


def build_header_footer(doc: Document, b: dict, title: str, cover: bool) -> None:
    c, f, sc = b["colors"], b["fonts"], b["type_scale_pt"]
    sec = doc.sections[0]
    sec.different_first_page_header_footer = cover  # no header/footer on the cover
    # header: logo left, title right, hairline below
    hdr = sec.header
    hdr.is_linked_to_previous = False
    p = hdr.paragraphs[0]
    p.text = ""
    logo = logo_for(b)
    usable = sec.page_width - sec.left_margin - sec.right_margin
    p.paragraph_format.tab_stops.add_tab_stop(usable, alignment=2)  # right tab
    if logo:
        p.add_run().add_picture(logo, height=Cm(0.8))
    r = p.add_run("\t" + title)
    r.font.size, r.font.color.rgb = Pt(sc["caption"]), rgb(c["muted"])
    set_font(r, f["body"])
    border(p._p.get_or_add_pPr(), "bottom", c["surface"], sz=6, space=6)
    # footer: brand name left, "Página X de Y" right
    ftr = sec.footer
    ftr.is_linked_to_previous = False
    q = ftr.paragraphs[0]
    q.text = ""
    q.paragraph_format.tab_stops.add_tab_stop(usable, alignment=2)
    border(q._p.get_or_add_pPr(), "top", c["primary"], sz=6, space=6)
    runs = [q.add_run(b.get("name", ""))]
    q.add_run("\tPágina ")
    add_field(q, "PAGE")
    q.add_run(" de ")
    add_field(q, "NUMPAGES")
    for r in q.runs:
        r.font.size, r.font.color.rgb = Pt(sc["caption"]), rgb(c["muted"])
        set_font(r, f["body"])


def style_tables(doc: Document, b: dict) -> None:
    c, f, sc = b["colors"], b["fonts"], b["type_scale_pt"]
    grid = _hex(c["surface"])
    for t in doc.tables:
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        tblpr = t._tbl.tblPr
        for old in tblpr.findall(qn("w:tblBorders")) + tblpr.findall(qn("w:tblCellMar")):
            tblpr.remove(old)
        borders = OxmlElement("w:tblBorders")
        for side in ("top", "bottom", "insideH"):
            e = OxmlElement(f"w:{side}")
            e.set(qn("w:val"), "single"); e.set(qn("w:sz"), "4"); e.set(qn("w:color"), "D0D5DD")
            borders.append(e)
        tblpr.append(borders)
        mar = OxmlElement("w:tblCellMar")
        for side, w in (("top", 70), ("bottom", 70), ("left", 110), ("right", 110)):
            e = OxmlElement(f"w:{side}"); e.set(qn("w:w"), str(w)); e.set(qn("w:type"), "dxa"); mar.append(e)
        tblpr.append(mar)
        for ri, row in enumerate(t.rows):
            trpr = row._tr.get_or_add_trPr()
            cs = OxmlElement("w:cantSplit"); trpr.append(cs)
            if ri == 0:
                th = OxmlElement("w:tblHeader"); trpr.append(th)  # repeat header on each page
            for cell in row.cells:
                tcpr = cell._tc.get_or_add_tcPr()
                if ri == 0:
                    shade(tcpr, c["primary"])
                elif ri % 2 == 0:
                    shade(tcpr, c["surface"])
                for p in cell.paragraphs:
                    p.paragraph_format.space_after = Pt(0)
                    for r in p.runs:
                        r.font.size = Pt(sc["body"] - 1)
                        set_font(r, f["body"])
                        if ri == 0:
                            r.font.bold = True
                            r.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)


def title_block(doc: Document, b: dict, title: str, subtitle: str, author: str, date: str, cover: bool) -> None:
    c = b["colors"]
    body = doc.element.body
    first = doc.paragraphs[0] if doc.paragraphs else doc.add_paragraph()
    anchor = first

    def before(text="", style=None):
        p = anchor.insert_paragraph_before(text, style=style)
        return p

    if cover:
        logo = logo_for(b)
        if logo:
            p = before()
            p.add_run().add_picture(logo, height=Cm(1.6))
            p.paragraph_format.space_after = Pt(150)
        else:
            before().paragraph_format.space_after = Pt(170)
        bar = before()
        border(bar._p.get_or_add_pPr(), "bottom", c["accent"], sz=36, space=1)
        bar.paragraph_format.space_after = Pt(18)
        bar.paragraph_format.right_indent = Cm(11)
    if title:
        before(title, "Title")
    if subtitle:
        before(subtitle, "Subtitle")
    meta = " · ".join(x for x in (author, date) if x)
    if meta:
        before(meta, "Author")
    if cover:
        brk = before()
        brk.add_run().add_break(WD_BREAK.PAGE)
    elif title:
        rule = before()
        border(rule._p.get_or_add_pPr(), "bottom", c["surface"], sz=8, space=1)


def insert_toc(doc: Document, b: dict, label: str = "Sumário") -> None:
    """TOC field flagged dirty: Word offers to update it on open (LibreOffice/pandoc cannot fill it)."""
    h = doc.paragraphs[0].insert_paragraph_before(label, "Heading 1")
    p = h.insert_paragraph_before()  # placeholder, moved below heading
    h._p.addnext(p._p)
    add_field(p, 'TOC \\o "1-3" \\h \\z \\u', dirty=True)
    brk = OxmlElement("w:p")
    r = OxmlElement("w:r"); br = OxmlElement("w:br"); br.set(qn("w:type"), "page"); r.append(br); brk.append(r)
    p._p.addnext(brk)


def build(md: Path, out: Path, b: dict, *, title="", subtitle="", author="", date="", cover=False,
          toc=False, page="A4", margin_cm=2.4) -> Path:
    pandoc = shutil.which("pandoc") or sys.exit("missing: pandoc -- install with: brew install pandoc | apt-get install pandoc")
    with tempfile.TemporaryDirectory() as td:
        ref = make_reference(b, Path(td) / "ref.docx")
        raw = Path(td) / "raw.docx"
        subprocess.run([pandoc, str(md), "-f", "markdown+pipe_tables+grid_tables+smart", "-t", "docx",
                        "--reference-doc", str(ref), "--resource-path", str(md.parent), "-o", str(raw)], check=True)
        doc = Document(str(raw))
    set_page(doc, page, margin_cm)
    style_tables(doc, b)
    if toc:
        insert_toc(doc, b)
    title_block(doc, b, title, subtitle, author, date or dt.date.today().strftime("%d/%m/%Y"), cover)
    build_header_footer(doc, b, title or md.stem, cover)
    doc.core_properties.title = title or md.stem
    doc.core_properties.author = author or b.get("name", "")
    doc.save(str(out))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    bp = sub.add_parser("build")
    bp.add_argument("markdown")
    bp.add_argument("-o", "--out", required=True)
    bp.add_argument("--title", default=""); bp.add_argument("--subtitle", default="")
    bp.add_argument("--author", default=""); bp.add_argument("--date", default="")
    bp.add_argument("--cover", action="store_true", help="full cover page (logo, title, accent bar) + no header on page 1")
    bp.add_argument("--toc", action="store_true")
    bp.add_argument("--page", choices=["A4", "Letter"], default="A4")
    bp.add_argument("--margin-cm", type=float, default=2.4)
    bp.add_argument("--brand")
    rp = sub.add_parser("reference")
    rp.add_argument("-o", "--out", required=True)
    rp.add_argument("--brand")
    a = ap.parse_args()
    b = load_brand(a.brand)
    if a.cmd == "reference":
        print(make_reference(b, Path(a.out)))
        return
    md = Path(a.markdown)
    if not md.is_file():
        sys.exit(f"not found: {md}")
    print(build(md, Path(a.out), b, title=a.title, subtitle=a.subtitle, author=a.author, date=a.date,
                cover=a.cover, toc=a.toc, page=a.page, margin_cm=a.margin_cm))


if __name__ == "__main__":
    main()
