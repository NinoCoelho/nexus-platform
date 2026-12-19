# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""rich-pptx-design/deck_edit: edit, re-brand, swap image, diff and deterministic fix."""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("pptx")
pytest.importorskip("PIL")
from PIL import Image  # noqa: E402
from pptx import Presentation  # noqa: E402
from pptx.dml.color import RGBColor  # noqa: E402
from pptx.util import Inches, Pt  # noqa: E402

SK = Path(__file__).resolve().parent.parent / "skills"
SCRIPT = SK / "rich-pptx-design" / "scripts" / "deck_edit.py"
BRAND = SK / "brand-kit" / "scripts" / "brand.py"
_spec = importlib.util.spec_from_file_location("deck_edit", SCRIPT)
de = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(de)


@pytest.fixture(autouse=True)
def _brand_home(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUS_BRAND_HOME", str(tmp_path / "brands"))
    monkeypatch.delenv("NEXUS_BRAND", raising=False)


def new_deck():
    p = Presentation()
    p.slide_width, p.slide_height = Inches(10), Inches(5.625)
    return p


def add_text(s, x, y, w, h, txt, pt=18, color="1B2430", name="body", font="Calibri"):
    tb = s.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tb.name = name
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    r = tf.paragraphs[0].add_run()
    r.text, r.font.size, r.font.name = txt, Pt(pt), font
    r.font.color.rgb = RGBColor.from_string(color)
    return tb


def sample(tmp_path):
    p = new_deck()
    s = p.slides.add_slide(p.slide_layouts[6])
    add_text(s, 0.6, 0.4, 7.8, 0.9, "Título original", 28, "0A2540", "title", "Georgia").text_frame.paragraphs[0].runs[0].font.bold = True
    add_text(s, 0.6, 1.6, 8.8, 1.0, "Primeiro texto", 18, name="body")
    add_text(s, 0.6, 2.8, 8.8, 1.0, "Segundo texto", 18, name="body")
    box = s.shapes.add_shape(1, Inches(0.6), Inches(4.0), Inches(2), Inches(0.5))
    box.name = "decor:chip"
    box.fill.solid()
    box.fill.fore_color.rgb = RGBColor.from_string("0A2540")
    f = tmp_path / "in.pptx"
    p.save(f)
    return f


def run(*args):
    return subprocess.run([sys.executable, "-I", str(SCRIPT), *map(str, args)], capture_output=True, text=True)


def test_set_text_keeps_formatting_and_ambiguity_errors_teach(tmp_path):
    f = sample(tmp_path)
    out = tmp_path / "o.pptx"
    r = run("set-text", f, "-o", out, "--slide", 1, "--shape", "title", "--text", "Título novo")
    assert r.returncode == 0, r.stderr
    run_ = Presentation(out).slides[0].shapes[0].text_frame.paragraphs[0].runs[0]
    assert run_.text == "Título novo" and run_.font.size.pt == 28 and run_.font.bold and run_.font.name == "Georgia"
    bad = run("set-text", f, "-o", tmp_path / "x.pptx", "--slide", 1, "--shape", "body", "--text", "x")
    assert bad.returncode != 0 and "ambíguo" in bad.stderr and "body#1" in bad.stderr
    ok = run("set-text", f, "-o", out, "--slide", 1, "--shape", "body#2", "--text", "A", "--text", "B")
    assert ok.returncode == 0
    paras = Presentation(out).slides[0].shapes[2].text_frame.paragraphs
    assert [p.text for p in paras] == ["A", "B"] and paras[1].runs[0].font.size.pt == 18


def test_unknown_shape_lists_real_ones(tmp_path):
    r = run("set-text", sample(tmp_path), "-o", tmp_path / "x.pptx", "--slide", 1, "--shape", "nada", "--text", "x")
    assert r.returncode != 0 and "id:nome" in r.stderr and "title" in r.stderr


def test_replace_color_and_colors_listing(tmp_path):
    f = sample(tmp_path)
    out = tmp_path / "o.pptx"
    assert run("replace-color", f, "-o", out, "--map", "0A2540=7A1F3D").returncode == 0
    colors = json.loads(run("colors", out).stdout)
    assert "7A1F3D" in colors and "0A2540" not in colors
    assert run("replace-color", f, "-o", out, "--map", "zzz=000000").returncode != 0


def test_apply_is_all_or_nothing(tmp_path):
    f = sample(tmp_path)
    patch = tmp_path / "p.json"
    patch.write_text(json.dumps({"ops": [{"op": "set-text", "slide": 1, "shape": "title", "text": "ok"},
                                         {"op": "set-text", "slide": 9, "shape": "title", "text": "falha"}]}), encoding="utf8")
    out = tmp_path / "o.pptx"
    r = run("apply", f, "-o", out, patch)
    assert r.returncode != 0 and "op[1]" in r.stderr and not out.exists()


def test_swap_image_keeps_box_name_and_alt(tmp_path):
    Image.new("RGB", (400, 200), "red").save(tmp_path / "a.png")
    Image.new("RGB", (300, 300), "blue").save(tmp_path / "b.png")
    p = new_deck()
    s = p.slides.add_slide(p.slide_layouts[6])
    pic = s.shapes.add_picture(str(tmp_path / "a.png"), Inches(1), Inches(1), Inches(4), Inches(2))
    pic.name = "image"
    pic._element.xpath(".//p:cNvPr")[0].set("descr", "Imagem vermelha")
    f = tmp_path / "in.pptx"
    p.save(f)
    out = tmp_path / "o.pptx"
    r = run("swap-image", f, "-o", out, "--slide", 1, "--shape", "image", "--image", tmp_path / "b.png")
    assert r.returncode == 0, r.stderr
    new = Presentation(out).slides[0].shapes[0]
    assert new.name == "image" and new._element.xpath(".//p:cNvPr")[0].get("descr") == "Imagem vermelha"
    assert abs(new.width / new.height - 1.0) < 0.02                      # new aspect ratio respected
    assert new.left >= Inches(1) and new.left + new.width <= Inches(5)   # dentro da caixa antiga
    nopic = run("swap-image", f, "-o", out, "--slide", 1, "--shape", "image", "--image", tmp_path / "nao.png")
    assert nopic.returncode != 0


def _brand(*args):
    subprocess.run([sys.executable, "-I", str(BRAND), *map(str, args)], check=True, capture_output=True)


def _deck_with_logo(tmp_path, logo):
    f = sample(tmp_path)
    p = Presentation(f)
    pic = p.slides[0].shapes.add_picture(str(logo), Inches(8.5), Inches(0.3), Inches(0.9), Inches(0.3))
    pic.name = "logo"
    out = tmp_path / "withlogo.pptx"
    p.save(out)
    return out


def test_rebrand_changes_colors_and_fonts(tmp_path):
    _brand("init", "a")
    _brand("set", "--brand", "a", "colors.primary=#0A2540", "fonts.heading=Georgia")
    _brand("init", "b")
    _brand("set", "--brand", "b", "colors.primary=#7A1F3D", "fonts.heading=Cambria")
    out = tmp_path / "o.pptx"
    r = run("rebrand", sample(tmp_path), "-o", out, "--from-brand", "a", "--to-brand", "b")
    assert r.returncode == 0, r.stderr
    assert "deck_lint" in r.stdout                                   # reminds to re-measure after changing the font
    colors = json.loads(run("colors", out).stdout)
    assert "7A1F3D" in colors and "0A2540" not in colors
    fonts = {r_.font.name for sh in Presentation(out).slides[0].shapes if sh.has_text_frame for p_ in sh.text_frame.paragraphs for r_ in p_.runs}
    assert "Cambria" in fonts and "Georgia" not in fonts


def test_rebrand_swaps_logo_when_target_has_one_and_warns_when_not(tmp_path):
    Image.new("RGB", (60, 20), "black").save(tmp_path / "logo-a.png")
    Image.new("RGB", (60, 20), "red").save(tmp_path / "logo-b.png")
    _brand("init", "a")
    _brand("set-logo", "--brand", "a", tmp_path / "logo-a.png")
    _brand("init", "b")
    _brand("init", "c")
    _brand("set-logo", "--brand", "c", tmp_path / "logo-b.png")
    deck = _deck_with_logo(tmp_path, tmp_path / "logo-a.png")
    # destination WITHOUT logo: the old logo stays and the warning is explicit (never silent)
    r = run("rebrand", deck, "-o", tmp_path / "b.pptx", "--from-brand", "a", "--to-brand", "b")
    assert r.returncode == 0 and "ATENÇÃO" in r.stdout and "logo da marca 'a'" in r.stdout
    # destino COM logo: trocado, sem aviso
    r2 = run("rebrand", deck, "-o", tmp_path / "c.pptx", "--from-brand", "a", "--to-brand", "c")
    assert "1 imagem(ns) trocada(s)" in r2.stdout and "ATENÇÃO" not in r2.stdout
    pic = [sh for sh in Presentation(tmp_path / "c.pptx").slides[0].shapes if sh.shape_type == 13][0]
    assert pic.image.blob == (tmp_path / "logo-b.png").read_bytes()


def test_diff_reports_text_color_and_shape_changes(tmp_path):
    f = sample(tmp_path)
    out = tmp_path / "o.pptx"
    run("set-text", f, "-o", out, "--slide", 1, "--shape", "title", "--text", "Novo título")
    run("replace-color", out, "--in-place", "--map", "0A2540=7A1F3D")
    d = run("diff", f, out).stdout
    assert "Título original" in d and "Novo título" in d and "0A2540" in d and "7A1F3D" in d


def test_fix_grows_box_when_room_shrinks_font_otherwise_and_reports_residual(tmp_path):
    p = new_deck()
    s = p.slides.add_slide(p.slide_layouts[6])
    add_text(s, 0.6, 0.4, 7.8, 0.9, "Título de conclusão claro aqui", 28, "0A2540", "title")
    add_text(s, 0.6, 1.6, 4.0, 0.3, "Este texto precisa de mais altura do que a caixa tem, mas há espaço livre embaixo dele. " * 2, 16, name="body")
    s2 = p.slides.add_slide(p.slide_layouts[6])
    add_text(s2, 0.6, 0.4, 7.8, 0.9, "Título de conclusão claro aqui", 28, "0A2540", "title")
    add_text(s2, 0.6, 1.6, 4.0, 1.0, "Texto apertado que cabe só com fonte menor porque a próxima caixa está logo abaixo dele. " * 2, 16, name="body")
    add_text(s2, 0.6, 2.65, 4.0, 1.0, "Vizinha logo abaixo.", 16, name="caption")
    add_text(s2, 9.4, 3.0, 2.0, 0.4, "fora do slide", 16, name="caption")
    f = tmp_path / "in.pptx"
    p.save(f)
    out = tmp_path / "o.pptx"
    r = run("fix", f, "-o", out)
    assert "caixa" in r.stdout and "fonte" in r.stdout and "movido para dentro" in r.stdout
    DL = de._lint_module()
    res = DL.lint(str(out), None)
    rules = {x["rule"] for sl in res["slides"] for x in sl["findings"] if x["severity"] == "error"}
    assert "off_slide" not in rules and "text_overflow" not in rules, rules
    # text that cannot fit: residue remains, exit 2, never declared resolved
    p2 = new_deck()
    s3 = p2.slides.add_slide(p2.slide_layouts[6])
    add_text(s3, 0.6, 0.4, 7.8, 0.9, "Título de conclusão claro aqui", 28, "0A2540", "title")
    add_text(s3, 0.6, 1.6, 1.0, 0.3, "palavra " * 200, 16, name="body")
    g = tmp_path / "hard.pptx"
    p2.save(g)
    r2 = run("fix", g, "-o", tmp_path / "hard-out.pptx")
    assert r2.returncode == 2 and "RESÍDUO" in r2.stdout
