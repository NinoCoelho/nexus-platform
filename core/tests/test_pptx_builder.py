# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""rich-pptx-design/build_deck: outline -> pptx with branding, teaching validation and deterministic build."""
import hashlib
import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

pytest.importorskip("pptx")
from pptx import Presentation  # noqa: E402

SK = Path(__file__).resolve().parent.parent / "skills"
BUILD = SK / "rich-pptx-design" / "scripts" / "build_deck.mjs"
LINT = SK / "rich-pptx-design" / "scripts" / "deck_lint.py"
EXAMPLE = SK / "rich-pptx-design" / "references" / "example-outline.json"
BRAND = SK / "brand-kit" / "scripts" / "brand.py"


def _have_pptxgenjs():
    if not shutil.which("node"):
        return False
    r = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True)
    return r.returncode == 0 and (Path(r.stdout.strip()) / "pptxgenjs").is_dir()


pytestmark = pytest.mark.skipif(not _have_pptxgenjs(), reason="node + pptxgenjs (global) required")


@pytest.fixture()
def env(tmp_path):
    e = dict(os.environ, NEXUS_BRAND_HOME=str(tmp_path / "brands"))
    e.pop("NEXUS_BRAND", None)
    return e


def build(outline, out, env, *extra):
    return subprocess.run(["node", str(BUILD), str(outline), "-o", str(out), *extra], capture_output=True, text=True, env=env)


def slide_xml_hash(path):
    with zipfile.ZipFile(path) as z:
        names = sorted(n for n in z.namelist() if n.startswith("ppt/slides/slide") and n.endswith(".xml"))
        return hashlib.sha256(b"".join(z.read(n) for n in names)).hexdigest()


def test_example_builds_with_native_chart_table_and_lints_clean(tmp_path, env):
    out = tmp_path / "d.pptx"
    r = build(EXAMPLE, out, env)
    assert r.returncode == 0, r.stderr
    prs = Presentation(out)
    assert len(prs.slides) == 9
    shapes = [sh for s in prs.slides for sh in s.shapes]
    assert sum(getattr(sh, "has_chart", False) for sh in shapes) == 1
    assert sum(getattr(sh, "has_table", False) for sh in shapes) == 1
    assert not any("lorem" in sh.text_frame.text.lower() for sh in shapes if sh.has_text_frame)
    lint = subprocess.run(["uv", "run", "--no-project", "--with", "python-pptx", "--with", "Pillow", "python", "-I", str(LINT), str(out), "--json"],
                          capture_output=True, text=True, env=env)
    res = json.loads(lint.stdout)
    assert res["summary"]["error"] == 0, [f for s in res["slides"] for f in s["findings"] if f["severity"] == "error"]


def test_build_is_deterministic(tmp_path, env):
    a, b = tmp_path / "a.pptx", tmp_path / "b.pptx"
    assert build(EXAMPLE, a, env).returncode == 0 and build(EXAMPLE, b, env).returncode == 0
    assert slide_xml_hash(a) == slide_xml_hash(b)


def test_brand_changes_colors_and_fonts(tmp_path, env):
    subprocess.run(["python3", "-I", str(BRAND), "init", "cliente"], check=True, env=env, capture_output=True)
    subprocess.run(["python3", "-I", str(BRAND), "set", "--brand", "cliente", "colors.primary=#7A1F3D", "fonts.heading=Cambria"],
                   check=True, env=env, capture_output=True)
    default, branded = tmp_path / "d.pptx", tmp_path / "b.pptx"
    assert build(EXAMPLE, default, env).returncode == 0
    r = build(EXAMPLE, branded, env, "--brand", "cliente")
    assert r.returncode == 0, r.stderr
    def xml(p):
        with zipfile.ZipFile(p) as z:
            return "".join(z.read(n).decode("utf8", "ignore") for n in z.namelist() if n.endswith(".xml") and "ppt/" in n)
    xb, xd = xml(branded), xml(default)
    assert "7A1F3D" in xb and "7A1F3D" not in xd
    assert "Cambria" in xb and "Cambria" not in xd


def test_invalid_outline_errors_teach(tmp_path, env):
    bad = {"title": "x", "slides": [
        {"layout": "mosaico", "title": "a"},
        {"layout": "kpis", "title": "b", "items": [{"value": "1", "label": "a"}]},
        {"layout": "bullets", "title": "c", "bullets": ["Key readout"]},
        {"layout": "table", "title": "d", "columns": ["a", "b"], "rows": [["1"]]},
    ]}
    f = tmp_path / "bad.json"
    f.write_text(json.dumps(bad), encoding="utf8")
    r = build(f, tmp_path / "x.pptx", env)
    assert r.returncode == 1
    err = r.stderr
    assert "Válidos:" in err and "cover" in err          # unknown layout lists the valid ones
    assert "2–4 itens" in err                             # faixa de itens
    assert "enchimento" in err                            # placeholder
    assert "1 células" in err                             # irregular table
    assert not (tmp_path / "x.pptx").exists()             # nothing is generated with an invalid outline


def test_wide_diagram_keeps_aspect_ratio_and_alt(tmp_path, env):
    from PIL import Image
    Image.new("RGB", (1300, 250), "navy").save(tmp_path / "wide.png")
    outline = {"title": "t", "slides": [{"layout": "bullets", "title": "Fluxo em quatro estágios",
                                         "bullets": ["um", "dois"], "image": {"path": "wide.png", "alt": "Fluxo largo"}}]}
    f = tmp_path / "o.json"
    f.write_text(json.dumps(outline), encoding="utf8")
    out = tmp_path / "o.pptx"
    assert build(f, out, env).returncode == 0
    pic = [sh for sh in Presentation(out).slides[0].shapes if sh.shape_type == 13][0]
    assert abs(pic.width / pic.height - 1300 / 250) < 0.05      # sem deformar
    assert pic._element.xpath(".//p:cNvPr")[0].get("descr") == "Fluxo largo"


def test_unsupported_image_format_is_rejected(tmp_path, env):
    (tmp_path / "d.svg").write_text("<svg/>", encoding="utf8")
    outline = {"title": "t", "slides": [{"layout": "bullets", "title": "x", "bullets": ["a"], "image": {"path": "d.svg", "alt": "d"}}]}
    f = tmp_path / "o.json"
    f.write_text(json.dumps(outline), encoding="utf8")
    r = build(f, tmp_path / "o.pptx", env)
    assert r.returncode == 1 and "PNG ou JPEG" in r.stderr


PITCH = SK / "rich-pptx-design" / "references" / "example-outline-pitch.json"


def test_pitch_example_uses_new_layouts_and_lints_clean(tmp_path, env):
    out = tmp_path / "p.pptx"
    r = build(PITCH, out, env)
    assert r.returncode == 0, r.stderr
    prs = Presentation(out)
    layouts = [s.notes_slide.notes_text_frame.text.split("\n")[0] for s in prs.slides]
    assert layouts == ["layout:cover", "layout:agenda", "layout:big_stat", "layout:process", "layout:split", "layout:quote", "layout:closing"]
    W, H = prs.slide_width, prs.slide_height
    pic = [sh for sh in prs.slides[4].shapes if sh.shape_type == 13][0]
    assert pic.left >= 0 and pic.top >= 0 and pic.left + pic.width <= W and pic.top + pic.height <= H   # cover crops, does not overflow
    assert pic._element.xpath(".//p:cNvPr")[0].get("descr")
    lint = subprocess.run(["uv", "run", "--no-project", "--with", "python-pptx", "--with", "Pillow", "python", "-I", str(LINT), str(out), "--json"],
                          capture_output=True, text=True, env=env)
    res = json.loads(lint.stdout)
    assert res["summary"]["error"] == 0, [f for s in res["slides"] for f in s["findings"] if f["severity"] == "error"]


def test_new_layout_validation_errors(tmp_path, env):
    bad = {"title": "x", "slides": [
        {"layout": "agenda", "title": "a", "items": [{"heading": "um"}, {"heading": "dois"}]},
        {"layout": "big_stat", "title": "b", "value": "62%"},
        {"layout": "quote", "title": "c", "quote": "texto"},
    ]}
    f = tmp_path / "bad.json"
    f.write_text(json.dumps(bad), encoding="utf8")
    r = build(f, tmp_path / "x.pptx", env)
    assert r.returncode == 1
    assert "3–6 itens" in r.stderr and 'obrigatório "label"' in r.stderr and 'obrigatório "author"' in r.stderr
