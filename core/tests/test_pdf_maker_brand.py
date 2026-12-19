# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""pdf-maker brand themes: palette derivation, font resolution/aliasing, no state leak into legacy themes."""
import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("PIL")
pytest.importorskip("fpdf")

ROOT = Path(__file__).resolve().parent.parent / "skills"
_spec = importlib.util.spec_from_file_location("pdf_maker", ROOT / "pdf-maker" / "scripts" / "pdf-maker.py")
pm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pm)
bm = pm._brand_module()


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUS_BRAND_HOME", str(tmp_path))
    monkeypatch.delenv("NEXUS_BRAND", raising=False)
    yield
    pm.clear_brand()


def _c(t):
    return "#%02X%02X%02X" % tuple(t)


def test_light_palette_maps_brand_and_is_readable():
    b = bm.load_default()
    p = pm.palette_from_brand(b, dark=False)
    assert _c(p["accent"]) == b["colors"]["primary"] and _c(p["highlight"]) == b["colors"]["accent"]
    assert bm.contrast(_c(p["text"]), _c(p["bg"])) >= 7
    assert bm.contrast(_c(p["text_secondary"]), _c(p["bg"])) >= 4.5


@pytest.mark.parametrize("primary", ["#1F3A5F", "#CCCCCC", "#FFEE00"])
def test_dark_palette_is_readable_even_with_light_primary(primary):
    b = bm.load_default()
    b["colors"]["primary"] = primary
    p = pm.palette_from_brand(b, dark=True)
    for key in ("text", "text_secondary", "accent", "highlight", "danger"):
        assert bm.contrast(_c(p[key]), _c(p["bg"])) >= 4.5, key


def test_font_alias_and_bold_lookup(monkeypatch):
    monkeypatch.setattr(pm, "_FONT_INDEX", {"carlito": "/f/carlito.ttf", "carlitobold": "/f/carlito-bold.ttf",
                                            "georgia": "/f/georgia.ttf"})
    assert pm.find_family_file("Calibri", False) == "/f/carlito.ttf"      # metric-compatible stand-in
    assert pm.find_family_file("Calibri", True) == "/f/carlito-bold.ttf"
    assert pm.find_family_file("Georgia", True) is None                   # missing bold -> caller falls back


def test_report_defaults_to_brand_and_carries_profile():
    bp = pm.blueprint_report("T", "S", [{"title": "A", "items": []}], brand="acme")
    assert bp["theme"] == "brand" and bp["brand"] == "acme"
    assert pm.blueprint_carousel([{"title": "x"}])["theme"] == "midnight"  # social carousels unchanged


def test_builds_brand_pages_then_legacy_theme_does_not_leak_brand():
    bp = pm.blueprint_report("Título", "Sub", [{"title": "Seção", "items": [
        {"role": "body_regular", "text": "item", "color": "text", "align": "left"}]}], page_size=[540, 675])
    pages = pm.build_from_blueprint(bp)
    assert len(pages) >= 2 and pm._BRAND is not None
    pm.build_from_blueprint({**bp, "theme": "midnight"})
    assert pm._BRAND is None
