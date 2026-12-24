# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""PDF/docx/xlsx/pptx/text → markdown extractors (no new dependencies).

OOXML (docx/xlsx/pptx) is zip+XML: stdlib (zipfile + ElementTree) is enough for
text/tables. PDF uses `pypdf` (already a core dependency). All of them cap the
decompressed size (anti zip-bomb) and never execute file content.
"""

from __future__ import annotations

import io
import re
import zipfile
from xml.etree import ElementTree as ET

MAX_ENTRY_BYTES = 30 * 1024 * 1024
MAX_PDF_PAGES = 400
MAX_SHEET_ROWS = 5000
MAX_TABLE_COLS = 256

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

SUPPORTED = (".pdf", ".docx", ".xlsx", ".pptx", ".md", ".txt", ".csv")


class ExtractError(Exception):
    pass


def _read(zf: zipfile.ZipFile, name: str) -> bytes:
    try:
        info = zf.getinfo(name)
    except KeyError as exc:
        raise ExtractError(f"missing part: {name}") from exc
    if info.file_size > MAX_ENTRY_BYTES:
        raise ExtractError("file part too large")
    return zf.read(name)


def _open_zip(data: bytes) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ExtractError("invalid OOXML file") from exc


def _xml(raw: bytes) -> ET.Element:
    try:
        return ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ExtractError("invalid XML") from exc


def docx_to_md(data: bytes) -> str:
    with _open_zip(data) as zf:
        root = _xml(_read(zf, "word/document.xml"))
    out: list[str] = []
    body = root.find(f"{_W}body")
    if body is None:
        return ""
    for el in body:
        if el.tag == f"{_W}p":
            line = _docx_para(el)
            if line:
                out.append(line)
        elif el.tag == f"{_W}tbl":
            out.append(_docx_table(el))
    return "\n\n".join(x for x in out if x).strip()


def _docx_para(p: ET.Element) -> str:
    text = "".join(t.text or "" for t in p.iter(f"{_W}t")).strip()
    if not text:
        return ""
    style = p.find(f"{_W}pPr/{_W}pStyle")
    val = (style.get(f"{_W}val") if style is not None else "") or ""
    m = re.match(r"(?i)heading\s*(\d)", val) or re.match(r"(?i)t[ií]tulo\s*(\d)", val)
    if m:
        return f"{'#' * min(6, int(m.group(1)))} {text}"
    if val.lower() == "title":
        return f"# {text}"
    if p.find(f"{_W}pPr/{_W}numPr") is not None:
        return f"- {text}"
    return text


def _docx_table(tbl: ET.Element) -> str:
    rows = []
    for tr in tbl.iter(f"{_W}tr"):
        cells = []
        for tc in tr.findall(f"{_W}tc"):
            cells.append(" ".join(_docx_para(p) for p in tc.iter(f"{_W}p")).strip())
        rows.append(cells)
    return _md_table(rows)


def _trim(row: list[str]) -> list[str]:
    """Drops trailing empty cells: a formatted cell far to the right would
    otherwise widen every row of the table."""
    end = min(len(row), MAX_TABLE_COLS)
    while end and not row[end - 1].strip():
        end -= 1
    return row[:end]


def _md_table(rows: list[list[str]]) -> str:
    rows = [t for r in rows if (t := _trim(r))]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    norm = [[c.replace("|", "\\|").replace("\n", " ") for c in r] + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(norm[0]) + " |", "|" + "---|" * width]
    lines += ["| " + " | ".join(r) + " |" for r in norm[1:]]
    return "\n".join(lines)


def xlsx_to_md(data: bytes) -> str:
    with _open_zip(data) as zf:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sroot = _xml(_read(zf, "xl/sharedStrings.xml"))
            for si in sroot.findall(f"{_S}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{_S}t")))
        names: list[str] = []
        wb = _xml(_read(zf, "xl/workbook.xml"))
        for sh in wb.iter(f"{_S}sheet"):
            names.append(sh.get("name") or f"Planilha{len(names) + 1}")
        sheets = sorted(
            n for n in zf.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)
        )
        sheets.sort(key=lambda n: int(re.findall(r"\d+", n)[0]))
        out: list[str] = []
        for idx, name in enumerate(sheets):
            root = _xml(_read(zf, name))
            rows: list[list[str]] = []
            for r in root.iter(f"{_S}row"):
                if len(rows) >= MAX_SHEET_ROWS:
                    break
                cells: list[str] = []
                for c in r.findall(f"{_S}c"):
                    col = _col_index(c.get("r") or "")
                    if col is not None and col >= MAX_TABLE_COLS:
                        break
                    while col is not None and len(cells) < col:
                        cells.append("")
                    cells.append(_xlsx_cell(c, shared))
                rows.append(cells)
            table = _md_table(rows)
            if table:
                title = names[idx] if idx < len(names) else f"Planilha {idx + 1}"
                out.append(f"## {title}\n\n{table}")
    return "\n\n".join(out).strip()


def _col_index(ref: str) -> int | None:
    m = re.match(r"([A-Z]+)", ref)
    if not m:
        return None
    n = 0
    for ch in m.group(1):
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _xlsx_cell(c: ET.Element, shared: list[str]) -> str:
    kind = c.get("t")
    if kind == "inlineStr":
        return "".join(t.text or "" for t in c.iter(f"{_S}t"))
    v = c.find(f"{_S}v")
    if v is None or v.text is None:
        return ""
    if kind == "s":
        try:
            return shared[int(v.text)]
        except (ValueError, IndexError):
            return ""
    return v.text


def pptx_to_md(data: bytes) -> str:
    with _open_zip(data) as zf:
        slides = sorted(
            (n for n in zf.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
            key=lambda n: int(re.findall(r"\d+", n)[0]),
        )
        out: list[str] = []
        for i, name in enumerate(slides, 1):
            root = _xml(_read(zf, name))
            paras = []
            for p in root.iter(f"{_A}p"):
                text = "".join(t.text or "" for t in p.iter(f"{_A}t")).strip()
                if text:
                    paras.append(text)
            if paras:
                out.append(f"## Slide {i}\n\n" + "\n\n".join(paras))
    return "\n\n".join(out).strip()


def pdf_to_md(data: bytes) -> str:
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ExtractError("PDF is password-protected")
        pages = []
        for i, page in enumerate(reader.pages):
            if i >= MAX_PDF_PAGES:
                break
            text = (page.extract_text() or "").strip()
            if text:
                pages.append(f"## Página {i + 1}\n\n{text}")
    except ExtractError:
        raise
    except Exception as exc:
        raise ExtractError(f"unreadable PDF: {type(exc).__name__}") from exc
    return "\n\n".join(pages).strip()


def extract_markdown(filename: str, data: bytes) -> str:
    """Bytes → markdown; raises ExtractError when it cannot (the caller skips
    the file and records it, without taking down the sync)."""
    name = filename.lower()
    if name.endswith(".docx"):
        return docx_to_md(data)
    if name.endswith(".xlsx"):
        return xlsx_to_md(data)
    if name.endswith(".pptx"):
        return pptx_to_md(data)
    if name.endswith(".pdf"):
        return pdf_to_md(data)
    if name.endswith((".md", ".txt", ".csv")):
        return data.decode("utf-8", errors="replace").strip()
    raise ExtractError("unsupported file type")
