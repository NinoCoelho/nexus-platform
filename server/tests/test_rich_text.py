"""Markdown -> HTML for the connectors' ``format="markdown"``."""
from __future__ import annotations

import pytest

from nexus_platform_server.rich_text import is_markdown, to_html


def test_formatting_title_link_and_list() -> None:
    out = to_html("# Aviso\n**negrito** _itálico_ ~~fora~~ [site](https://x.com/a)\nItens:\n- um\n- dois")
    for part in ("<h1>Aviso</h1>", "<strong>negrito</strong>", "<em>itálico</em>", "<s>fora</s>",
                 '<a href="https://x.com/a">site</a>', "<ul>\n<li>um</li>\n<li>dois</li>\n</ul>"):
        assert part in out


def test_bare_urls_are_linked_once_and_never_inside_code() -> None:
    assert to_html("veja https://x.com/a_(b), ok") == (
        '<p>veja <a href="https://x.com/a_(b)">https://x.com/a_(b)</a>, ok</p>')
    assert to_html("[https://y.com](https://z.com)") == '<p><a href="https://z.com">https://y.com</a></p>'
    assert "<a " not in to_html("`https://c.com`\n\n```\nhttps://d.com\n```")


@pytest.mark.parametrize("text", [
    "<script>alert(1)</script>", '<img src=x onerror=alert(1)>', '<a href="javascript:x">y</a>',
    "[y](javascript:alert(1))", "[y](data:text/html,x)", "![p](https://track.example/x.png)", "<a@b.com>",
])
def test_nothing_active_gets_through(text: str) -> None:
    out = to_html(text)
    assert "<script" not in out and "<img" not in out and "onerror=alert(1)>" not in out
    assert '<a href="javascript' not in out and '<a href="data' not in out  # escaped text is inert


def test_an_entity_cannot_change_where_a_link_goes() -> None:
    assert 'href="https://a.com&amp;#64;evil.com"' in to_html("[e](https://a.com&#64;evil.com)")


def test_format_values() -> None:
    assert not is_markdown({}, ValueError) and not is_markdown({"format": "text"}, ValueError)
    assert is_markdown({"format": "markdown"}, ValueError)
    for bad in ({"format": "html"}, {"format": "markdown", "html": True}):
        with pytest.raises(ValueError):
            is_markdown(bad, ValueError)
