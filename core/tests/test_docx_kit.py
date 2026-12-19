# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""docx-design: builds a branded docx end to end (skipped without python-docx / pandoc)."""
import importlib.util
import shutil
from pathlib import Path

import pytest

pytest.importorskip("docx")
if shutil.which("pandoc") is None:
    pytest.skip("pandoc not installed", allow_module_level=True)

ROOT = Path(__file__).resolve().parent.parent / "skills"
_spec = importlib.util.spec_from_file_location("docx_kit", ROOT / "docx-design" / "scripts" / "docx_kit.py")
docx_kit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(docx_kit)

MD = "# Seção\n\nTexto.\n\n> Destaque\n\n| A | B |\n|---|--:|\n| 1 | 2 |\n| 3 | 4 |\n"


def _build(tmp_path, **kw):
    md = tmp_path / "c.md"
    md.write_text(MD, "utf-8")
    brand = docx_kit.load_brand("default")
    return docx_kit.build(md, tmp_path / "o.docx", brand, title="T", **kw), brand


def test_build_applies_brand_to_tables_styles_and_footer(tmp_path):
    from docx import Document
    out, brand = _build(tmp_path, cover=True, toc=True)
    doc = Document(str(out))
    fill = doc.tables[0].rows[0].cells[0]._tc.xml
    assert brand["colors"]["primary"].lstrip("#").upper() in fill
    assert {"Title", "Heading 1", "Block Text"} <= {p.style.name for p in doc.paragraphs}
    import zipfile
    z = zipfile.ZipFile(out)
    assert "NUMPAGES" in z.read("word/footer1.xml").decode()
    xml = z.read("word/document.xml").decode()
    assert "TOC" in xml and "titlePg" in xml
    assert "Georgia" in z.read("word/styles.xml").decode()  # heading font from brand


def test_no_cover_has_no_title_page_flag(tmp_path):
    import zipfile
    out, _ = _build(tmp_path, cover=False)
    assert "titlePg" not in zipfile.ZipFile(out).read("word/document.xml").decode()
