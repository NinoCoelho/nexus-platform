"""What the approval card adds when a write is sent with ``format="markdown"``."""
from __future__ import annotations

import re
from typing import Any

_LINK = re.compile(r"(?:https?://|mailto:)[^\s<>\"'|]+", re.IGNORECASE)
_TEXT_FIELDS = ("body", "message", "external_message", "text")
_MAX_LINKS = 40


def format_note(a: dict[str, Any]) -> str:
    """Says the text goes formatted and lists every link in it: the card clips long text, and
    the words of a Markdown link are not its destination."""
    if a.get("format") != "markdown":
        return ""
    text = "\n".join(str(a.get(k) or "") for k in _TEXT_FIELDS)
    links = list(dict.fromkeys(m.rstrip(".,;:!?)]") for m in _LINK.findall(text)))
    lines = "".join(f"\n• {url[:300]}" for url in links[:_MAX_LINKS])
    if len(links) > _MAX_LINKS:
        lines += f"\n… e mais {len(links) - _MAX_LINKS} links"
    return "\n\nFormato: Markdown (enviado formatado)" + (f"\nLinks no texto:{lines}" if links else "")
