# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""diagram-maker: brand injection and token substitution (pure), plus real renders when engines exist."""
import importlib.util
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent / "skills"
_spec = importlib.util.spec_from_file_location("diagram", ROOT / "diagram-maker" / "scripts" / "diagram.py")
diagram = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(diagram)
brand_mod = diagram._brand_module()
BRAND = brand_mod.load_default()


@pytest.fixture(autouse=True)
def _no_profiles(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUS_BRAND_HOME", str(tmp_path))
    monkeypatch.delenv("NEXUS_BRAND", raising=False)


def test_dot_injects_defaults_after_brace_and_user_attrs_come_later():
    out = diagram.dot_prepare('digraph G { a -> b [color=red]; }', BRAND, "#FFFFFF")
    assert out.index("fontname") < out.index("a -> b")
    assert BRAND["colors"]["primary"] in out and BRAND["fonts"]["body"] in out


def test_dot_color_tokens_quoted_and_bare():
    out = diagram.dot_prepare('digraph { a [fillcolor=@primary, color="@accent", x="@nope"]; }', BRAND, "#FFFFFF")
    assert f'fillcolor="{BRAND["colors"]["primary"]}"' in out
    assert f'color="{BRAND["colors"]["accent"]}"' in out
    assert '"@nope"' in out  # unknown tokens are left alone


def test_dot_without_graph_exits():
    with pytest.raises(SystemExit):
        diagram.dot_prepare("not a graph", BRAND, "#FFFFFF")


def test_engine_detection(tmp_path):
    f = tmp_path / "x.txt"
    f.write_text("digraph G { a -> b }")
    assert diagram.detect_engine(f, "auto") == "graphviz"
    f.write_text("flowchart LR\n A-->B")
    assert diagram.detect_engine(f, "auto") == "mermaid"
    assert diagram.detect_engine(tmp_path / "a.dot", "auto") == "graphviz"
    assert diagram.detect_engine(tmp_path / "a.mmd", "auto") == "mermaid"


def test_mermaid_config_uses_brand_and_readable_text_on_primary():
    cfg = diagram.mermaid_config(BRAND, brand_mod)
    v = cfg["themeVariables"]
    assert cfg["theme"] == "base" and v["primaryBorderColor"] == BRAND["colors"]["primary"]
    assert v["pie1"] == BRAND["chart_palette"][0]
    assert v["actorTextColor"] == "#FFFFFF"  # dark primary -> white text


@pytest.mark.skipif(shutil.which("dot") is None, reason="graphviz not installed")
def test_graphviz_renders_png(tmp_path):
    src = tmp_path / "g.dot"
    src.write_text("digraph { a -> b }")
    out = tmp_path / "g.png"
    diagram.render_graphviz(src, out, BRAND, False, 100)
    assert diagram.png_size(out)[0] > 50
