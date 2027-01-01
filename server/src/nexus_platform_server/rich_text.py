"""Markdown -> HTML for what the connectors send as the user (``format="markdown"``).

The text may come from a model or from a workflow variable (an e-mail subject, say), so the
converter is closed: raw HTML is shown as text, only http/https/mailto links are clickable
and images are never embedded (a remote image is a tracking beacon).
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as etree
from typing import Any

import markdown
from markdown.extensions import Extension
from markdown.inlinepatterns import InlineProcessor, SimpleTagInlineProcessor
from markdown.preprocessors import Preprocessor
from markdown.treeprocessors import Treeprocessor
from markdown.util import AtomicString

FORMATS = ("text", "markdown")
_SAFE_HREF = re.compile(r"(?:https?://|mailto:)", re.IGNORECASE)
_LIST_ITEM = re.compile(r"(?:[-*+]|\d{1,9}\.)\s+\S")
_URL = r"(?<![\w/])https?://[^\s<>\"'\x02\x03]+"


def is_markdown(a: dict[str, Any], error: type[Exception]) -> bool:
    """Reads ``format`` from an operation's arguments; ``error`` is the connector's own."""
    fmt = a.get("format")
    if fmt in (None, "", "text"):
        return False
    if fmt != "markdown":
        raise error(f"format must be one of {', '.join(FORMATS)}")
    if a.get("html"):
        raise error("use either html=true or format=markdown, not both")
    return True


class _ListSpacing(Preprocessor):
    """A list right after a paragraph line is a list (as chat users write it)."""

    def run(self, lines: list[str]) -> list[str]:
        out: list[str] = []
        previous = ""
        for line in lines:
            if (_LIST_ITEM.match(line) and previous.strip() and not previous[0].isspace()
                    and not _LIST_ITEM.match(previous)):
                out.append("")
            out.append(line)
            previous = line
        return out


class _BareUrl(InlineProcessor):
    ANCESTOR_EXCLUDES = ("a",)

    def handleMatch(self, m: re.Match[str], data: str):  # type: ignore[override]
        url = m.group(0)
        while url and (url[-1] in ".,;:!?]*_~" or (url[-1] == ")" and url.count(")") > url.count("("))):
            url = url[:-1]
        el = etree.Element("a", {"href": url})
        el.text = AtomicString(url)
        return el, m.start(0), m.start(0) + len(url)


class _SafeLinks(Treeprocessor):
    def run(self, root: etree.Element) -> None:
        for el in root.iter():
            if el.tag == "img":
                src, alt = el.get("src") or "", el.get("alt") or ""
                el.attrib.clear()
                el.tag = "a"
                el.set("href", src)
                el.text = AtomicString(alt or src)
            if el.tag != "a":
                continue
            href = (el.get("href") or "").strip()
            if _SAFE_HREF.match(href):
                # the serializer keeps entities: escape so the link opens exactly the text shown
                el.set("href", href.replace("&", "&amp;"))
                continue
            el.tag = "span"
            el.attrib.clear()
            if href:  # not clickable, but never silently dropped
                note = etree.SubElement(el, "span")
                note.text = AtomicString(f" ({href})")


class _Closed(Extension):
    def extendMarkdown(self, md: markdown.Markdown) -> None:
        md.preprocessors.deregister("html_block")
        md.inlinePatterns.deregister("html")
        md.inlinePatterns.deregister("automail")  # builds an entity-obfuscated href
        md.preprocessors.register(_ListSpacing(md), "list_spacing", 15)  # after fenced code (25)
        md.inlinePatterns.register(SimpleTagInlineProcessor(r"(~~)(.+?)~~", "s"), "strike", 65)
        md.inlinePatterns.register(_BareUrl(_URL, md), "bare_url", 75)
        md.treeprocessors.register(_SafeLinks(md), "safe_links", 5)  # after "inline"


def to_html(text: str) -> str:
    return markdown.markdown(
        text, extensions=["nl2br", "sane_lists", "tables", "fenced_code", _Closed()], output_format="html")
