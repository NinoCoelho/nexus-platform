# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""rich-pptx-design/deck_lint: cada regra dispara no defeito certo e um slide limpo passa."""
import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("pptx")
pytest.importorskip("PIL")
from pptx import Presentation  # noqa: E402
from pptx.dml.color import RGBColor  # noqa: E402
from pptx.util import Inches, Pt  # noqa: E402

SK = Path(__file__).resolve().parent.parent / "skills" / "rich-pptx-design" / "scripts"
_spec = importlib.util.spec_from_file_location("deck_lint", SK / "deck_lint.py")
dl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dl)


def deck():
    p = Presentation()
    p.slide_width, p.slide_height = Inches(10), Inches(5.625)
    return p


def slide(p, layout=None):
    s = p.slides.add_slide(p.slide_layouts[6])
    if layout:
        s.notes_slide.notes_text_frame.text = f"layout:{layout}"
    return s


def text(s, x, y, w, h, txt, pt=18, color="1B2430", name="body", bold=False, wrap=True):
    tb = s.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tb.name = name
    tf = tb.text_frame
    tf.word_wrap = wrap
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    r = tf.paragraphs[0].add_run()
    r.text = txt
    r.font.size, r.font.bold, r.font.name = Pt(pt), bold, "Arial"
    r.font.color.rgb = RGBColor.from_string(color)
    return tb


def run(p, tmp_path):
    f = tmp_path / "d.pptx"
    p.save(f)
    res = dl.lint(str(f), None)
    return {x["rule"] for sl in res["slides"] for x in sl["findings"]}, res


def clean_slide(p, layout="bullets"):
    s = slide(p, layout)
    text(s, 0.6, 0.4, 7.8, 0.9, "Receita cresceu 18% no ano", 28, "0A2540", "title", True)
    text(s, 0.6, 1.6, 8.8, 3.3, "Contratos enterprise somaram nove novos clientes no ano.", 20)
    return s


def test_clean_slide_has_no_errors(tmp_path):
    p = deck()
    clean_slide(p)
    rules, res = run(p, tmp_path)
    assert res["summary"]["error"] == 0, rules


def test_text_overflow(tmp_path):
    p = deck()
    s = slide(p, "bullets")
    text(s, 0.6, 0.4, 7.8, 0.9, "Título curto e claro aqui", 28, "0A2540", "title")
    text(s, 0.6, 1.6, 2.0, 0.4, "Um texto muito longo que não cabe de jeito nenhum nesta caixa pequena " * 3, 18)
    assert "text_overflow" in run(p, tmp_path)[0]


def test_off_slide_text_but_decor_is_ignored(tmp_path):
    p = deck()
    s = clean_slide(p)
    text(s, 9.4, 2.0, 2.0, 0.5, "fora", 18)
    d = s.shapes.add_shape(1, Inches(9), Inches(5), Inches(3), Inches(3))
    d.name = "decor:bleed"
    rules, _ = run(p, tmp_path)
    assert "off_slide" in rules
    p2 = deck()
    s2 = clean_slide(p2)
    d2 = s2.shapes.add_shape(1, Inches(9), Inches(5), Inches(3), Inches(3))
    d2.name = "decor:bleed"
    rules2, _ = run(p2, tmp_path)
    assert "off_slide" not in rules2 and "bleed" not in rules2


def test_text_overlap(tmp_path):
    p = deck()
    s = clean_slide(p)
    text(s, 0.8, 1.7, 4.0, 0.5, "Outro texto em cima do corpo", 18, name="caption")
    assert "text_overlap" in run(p, tmp_path)[0]


def test_text_under_picture(tmp_path):
    from PIL import Image
    Image.new("RGB", (40, 40), "red").save(tmp_path / "i.png")
    p = deck()
    s = clean_slide(p)
    s.shapes.add_picture(str(tmp_path / "i.png"), Inches(1), Inches(1.7), Inches(3), Inches(1))
    rules, _ = run(p, tmp_path)
    assert "text_under_picture" in rules and "image_alt_missing" in rules


def test_min_font_and_contrast(tmp_path):
    p = deck()
    s = slide(p, "bullets")
    text(s, 0.6, 0.4, 7.8, 0.9, "Título pequeno demais", 20, "0A2540", "title")
    text(s, 0.6, 1.6, 8.8, 1.0, "Cinza claro sobre branco", 18, "CCCCCC")
    rules, _ = run(p, tmp_path)
    assert {"min_font", "contrast"} <= rules


def test_placeholder_text(tmp_path):
    p = deck()
    s = clean_slide(p)
    text(s, 0.6, 4.2, 4, 0.4, "Key readout", 14, name="caption")
    assert "placeholder_text" in run(p, tmp_path)[0]


def test_number_wrap_in_kpi_value(tmp_path):
    p = deck()
    s = clean_slide(p, "kpis")
    text(s, 0.6, 2.0, 1.4, 1.2, "R$ 14.100.000,00 total", 30, "0A2540", "kpi-value", True)
    assert "number_wrap" in run(p, tmp_path)[0]


def test_empty_area_and_repeated_layout(tmp_path):
    p = deck()
    for _ in range(3):
        s = slide(p, "cards")
        text(s, 0.6, 0.4, 7.8, 0.9, "Título de conclusão claro", 28, "0A2540", "title")
        text(s, 0.6, 1.6, 8.8, 0.5, "Só uma linha no topo", 18)
    rules, _ = run(p, tmp_path)
    assert {"empty_area", "repeated_layout"} <= rules


def test_misaligned_edge(tmp_path):
    p = deck()
    s = clean_slide(p)
    for y in (2.4, 3.0):
        text(s, 0.6, y, 4, 0.4, "alinhado", 18)
    text(s, 0.68, 3.6, 4, 0.4, "quase alinhado", 18)
    assert "misaligned" in run(p, tmp_path)[0]


def test_title_missing(tmp_path):
    p = deck()
    s = slide(p, "bullets")
    text(s, 0.6, 1.6, 8.8, 3.3, "Só corpo, sem título.", 20)
    assert "title_missing" in run(p, tmp_path)[0]


def test_forced_line_break_does_not_crash(tmp_path):
    p = deck()
    s = clean_slide(p)
    tb = s.shapes[-1]
    tb.text_frame.paragraphs[0].add_line_break()
    tb.text_frame.paragraphs[0].add_run().text = "segunda linha"
    run(p, tmp_path)
