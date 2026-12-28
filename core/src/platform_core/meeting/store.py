# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The meetings already filed in the vault (``meetings/<id>/``): list, read, rename, tag, delete, export, import.

The folder is the only store; nothing here keeps an index of its own. The layout and the ``.zip`` bundle are the ones
of Nexus Meeting Notes, so a meeting can move between the two.
"""

from __future__ import annotations

import datetime as _dt
import io
import json
import re
import stat
import zipfile
from pathlib import Path, PurePosixPath

from .. import vault

ROOT = "meetings"
BUNDLE_FORMAT = "nexus-meeting-notes/1"
BUNDLE_MANIFEST = "nmn-export.json"
NOTE_BACKUP = "note.md.bak"
_ID_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z_-]{0,63}$")
_FM_RE = re.compile(r"\A---\n(.*?)\n---\n?", re.S)
_LINE_AT = re.compile(r"^\[(\d\d):(\d\d):(\d\d)\]", re.M)
_TOP_FILES = ("transcript.md", "note.md", "actions.md")
_TOP_DIRS = ("artifacts", "captures", "context")
_EXTS = ("md", "jpg", "jpeg", "png", "txt", "json")
MAX_UPLOAD = 100 * 1024 * 1024
MAX_FILE = 25 * 1024 * 1024
MAX_TOTAL = 200 * 1024 * 1024
MAX_ENTRIES = 2000


class MeetingError(ValueError):
    """A request that cannot be honoured; the message is safe to show."""


class MeetingNotFound(MeetingError):
    pass


def valid_id(meeting_id: str) -> bool:
    return bool(_ID_RE.match(meeting_id or ""))


def _folder(meeting_id: str) -> Path:
    if not valid_id(meeting_id):
        raise MeetingNotFound("meeting not found")
    d = vault.resolve_path(f"{ROOT}/{meeting_id}")
    if not (d / "transcript.md").is_file():
        raise MeetingNotFound("meeting not found")
    return d


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace") if path.is_file() and not path.is_symlink() else ""
    except OSError:
        return ""


def front(content: str) -> dict[str, str]:
    """``key: value`` lines of the front matter. Line based on purpose: titles are written unquoted and may hold ``:``."""
    m = _FM_RE.match(content)
    out: dict[str, str] = {}
    for line in (m[1].split("\n") if m else []):
        key, sep, value = line.partition(":")
        if sep and key and not key[0].isspace():
            value = value.strip()
            if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            out[key.strip()] = value
    return out


def body(content: str) -> str:
    return _FM_RE.sub("", content, count=1).strip()


def _tags(value: str) -> list[str]:
    return [t.strip().strip("\"'") for t in value.strip("[]").split(",") if t.strip()]


def set_front(content: str, key: str, value: str) -> str:
    """Sets (or with an empty value removes) one front matter line, keeping everything else byte for byte."""
    m = _FM_RE.match(content)
    lines = m[1].split("\n") if m else []
    rest = content[m.end():] if m else "\n" + content
    at = next((i for i, ln in enumerate(lines) if ln.partition(":")[0] == key), None)
    if value:
        line = f"{key}: {value}"
        if at is None:
            lines.append(line)
        else:
            lines[at] = line
    elif at is not None:
        del lines[at]
    return "---\n" + "\n".join(lines) + "\n---\n" + rest


def seconds(transcript: str) -> int:
    """Length of the meeting as far as the transcript tells: the latest timestamp."""
    return max((int(h) * 3600 + int(m) * 60 + int(s) for h, m, s in _LINE_AT.findall(transcript)), default=0)


def spoken_lines(transcript: str) -> int:
    return len(_LINE_AT.findall(transcript))


def _summary(d: Path, transcript: str, note: str) -> dict:
    head, note_head = front(transcript), front(note)
    return {
        "id": d.name,
        "title": head.get("title") or "Reunião",
        "started": head.get("started", ""),
        "topic": note_head.get("topic", ""),
        "profile": note_head.get("profile", ""),
        "duration_s": seconds(transcript),
        "tags": _tags(head.get("tags", "")),
        "has_note": bool(note),
    }


def _snippet(text: str, needle: str) -> str:
    at = text.lower().find(needle)
    if at < 0:
        return ""
    start = max(0, at - 60)
    return re.sub(r"\s+", " ", text[start : at + len(needle) + 90]).strip()


def list_meetings(query: str = "", tag: str = "") -> dict:
    """Newest first. ``query`` is a case-insensitive text search over title, note and transcript."""
    needle = query.strip().lower()
    wanted = tag.strip().lower()
    root = vault.resolve_path(ROOT)
    out: list[dict] = []
    all_tags: dict[str, str] = {}
    for d in root.iterdir() if root.is_dir() else []:
        if d.is_symlink() or not d.is_dir() or not valid_id(d.name) or not (d / "transcript.md").is_file():
            continue
        transcript, note = _text(d / "transcript.md"), _text(d / "note.md")
        item = _summary(d, transcript, note)
        for t in item["tags"]:
            all_tags.setdefault(t.lower(), t)
        if wanted and wanted not in (t.lower() for t in item["tags"]):
            continue
        if needle:
            hit = _snippet(body(note), needle) or _snippet(body(transcript), needle)
            if not hit and needle not in item["title"].lower():
                continue
            item["snippet"] = hit
        out.append(item)
    out.sort(key=lambda m: (m["started"] or m["id"], m["id"]), reverse=True)
    return {"meetings": out, "tags": sorted(all_tags.values(), key=str.lower)}


def read_meeting(meeting_id: str) -> dict:
    d = _folder(meeting_id)
    transcript, note = _text(d / "transcript.md"), _text(d / "note.md")
    rel = f"{ROOT}/{meeting_id}"
    artifacts = []
    for f in sorted((d / "artifacts").glob("*.md")) if (d / "artifacts").is_dir() else []:
        head = front(_text(f))
        artifacts.append({"label": head.get("title") or f.stem, "path": f"{rel}/artifacts/{f.name}"})
    captures = [
        f"{rel}/captures/{f.name}" for f in sorted((d / "captures").iterdir()) if f.is_file() and not f.is_symlink()
    ] if (d / "captures").is_dir() else []
    return {
        **_summary(d, transcript, note),
        "folder": rel,
        "transcript": body(transcript).removeprefix("# Transcrição").strip(),
        "note": body(note),
        "actions": body(_text(d / "actions.md")),
        "artifacts": artifacts,
        "captures": captures,
        "can_undo_note": (d / NOTE_BACKUP).is_file(),
    }


def _one_line(value: str, limit: int) -> str:
    return re.sub(r"\s+", " ", value).strip()[:limit]


def _yaml_value(value: str) -> str:
    return json.dumps(value, ensure_ascii=False) if re.search(r":\s|\s#|^[\[\]{}&*!|>'\"%@`#-]", value) else value


def clean_tags(tags: list[str]) -> list[str]:
    out: dict[str, str] = {}
    for raw in tags:
        t = _one_line(re.sub(r"[\[\],:\"'#{}]", " ", str(raw)), 40)
        if t:
            out.setdefault(t.lower(), t)
    return list(out.values())[:10]


def _documents(d: Path) -> list[Path]:
    files = [d / n for n in _TOP_FILES] + sorted((d / "artifacts").glob("*.md"))
    return [f for f in files if f.is_file() and not f.is_symlink()]


def update_meeting(meeting_id: str, *, title: str | None = None, tags: list[str] | None = None) -> dict:
    d = _folder(meeting_id)
    name = None if title is None else _one_line(title, 120)
    if name is not None and not name:
        raise MeetingError("the title cannot be empty")
    for f in _documents(d):
        content = _text(f)
        new = content
        if name is not None and f.name in ("transcript.md", "note.md") and f.parent == d:
            new = set_front(new, "title", _yaml_value(name))
        if tags is not None:
            clean = clean_tags(tags)
            new = set_front(new, "tags", f"[{', '.join(clean)}]" if clean else "")
        if new != content:
            vault.write_file(f"{ROOT}/{meeting_id}/{f.relative_to(d).as_posix()}", new)
    return read_meeting(meeting_id)


def delete_meeting(meeting_id: str) -> None:
    _folder(meeting_id)
    vault.delete(f"{ROOT}/{meeting_id}", recursive=True)


def undo_note(meeting_id: str) -> dict:
    """Swaps the report with the previous version, so a second undo brings the new one back."""
    d = _folder(meeting_id)
    backup = d / NOTE_BACKUP
    if not backup.is_file():
        raise MeetingError("there is no previous version of the report")
    current, previous = _text(d / "note.md"), _text(backup)
    vault.write_file(f"{ROOT}/{meeting_id}/note.md", previous)
    if current:
        vault.write_file_bytes(f"{ROOT}/{meeting_id}/{NOTE_BACKUP}", current.encode("utf-8"))
    return read_meeting(meeting_id)


# ── bundle ────────────────────────────────────────────────────────────────


def _entry_allowed(name: str) -> bool:
    if "\\" in name or "\x00" in name or name.startswith("/"):
        return False
    parts = name.split("/")
    if any(not p or p.startswith(".") for p in parts):
        return False
    if len(parts) == 1:
        return parts[0] in _TOP_FILES
    ext = PurePosixPath(parts[-1]).suffix.lstrip(".").lower()
    return len(parts) == 2 and parts[0] in _TOP_DIRS and ext in _EXTS


def export_bundle(meeting_id: str) -> bytes:
    d = _folder(meeting_id)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        manifest = {
            "format": BUNDLE_FORMAT, "app": "nexus-platform", "id": meeting_id,
            "title": front(_text(d / "transcript.md")).get("title") or "Reunião",
            "exported": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "includes": {"captures": True, "context": True},
        }
        z.writestr(BUNDLE_MANIFEST, json.dumps(manifest, ensure_ascii=False))
        total = 0
        for f in sorted(d.rglob("*")):
            rel = f.relative_to(d).as_posix()
            if f.is_symlink() or not f.is_file() or not _entry_allowed(rel) or f.stat().st_size > MAX_FILE:
                continue
            total += f.stat().st_size
            if total > MAX_TOTAL:
                raise MeetingError("the meeting is too large to export")
            z.write(f, rel)
    return buf.getvalue()


def _free_id(base: str) -> str:
    root = vault.resolve_path(ROOT)
    for n in range(1000):
        candidate = base if n == 0 else f"{base[:56]}-imp{n if n > 1 else ''}"
        if not (root / candidate).exists():
            return candidate
    raise MeetingError("too many meetings with this id")


def _read_bundle(data: bytes) -> tuple[str, list[tuple[str, bytes]]]:
    """Validates the whole zip before anything is written: known layout and extensions only, no links, bounded size."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        infos = z.infolist()
        if len(infos) > MAX_ENTRIES:
            raise MeetingError("the bundle has too many files")
        with z.open(BUNDLE_MANIFEST) as f:
            manifest = json.loads(f.read(64 * 1024))
        fmt = str(manifest.get("format", ""))
        if not fmt.startswith("nexus-meeting-notes/"):
            raise KeyError
        if fmt != BUNDLE_FORMAT:
            raise MeetingError("this bundle was made by a newer version; update to import it")
        files: list[tuple[str, bytes]] = []
        total = 0
        seen: set[str] = set()
        for info in infos:
            name = info.filename
            if info.is_dir() or stat.S_ISLNK(info.external_attr >> 16) or not _entry_allowed(name) or name in seen:
                continue
            seen.add(name)
            with z.open(info) as f:
                content = f.read(MAX_FILE + 1)
            total += len(content)
            if len(content) > MAX_FILE or total > MAX_TOTAL:
                raise MeetingError("the bundle is larger than the allowed size")
            files.append((name, content))
    except MeetingError:
        raise
    except Exception as exc:  # noqa: BLE001 — not a zip, no manifest, bad JSON, encrypted entry…
        raise MeetingError("this file is not a meeting export") from exc
    if "transcript.md" not in seen:
        raise MeetingError("the bundle has no transcript")
    orig = manifest.get("id")
    return (orig if isinstance(orig, str) and valid_id(orig) else "imported-meeting"), files


def import_bundle(data: bytes) -> dict:
    """Always into a NEW meeting folder; nothing is ever overwritten."""
    if len(data) > MAX_UPLOAD:
        raise MeetingError("the file is too large")
    orig, files = _read_bundle(data)
    meeting_id = _free_id(orig)
    try:
        for name, content in files:
            rel = f"{ROOT}/{meeting_id}/{name}"
            if PurePosixPath(name).suffix.lower() in (".jpg", ".jpeg", ".png"):
                vault.write_file_bytes(rel, content)
            else:
                vault.write_file(rel, content.decode("utf-8", errors="replace"))
    except Exception:
        try:
            vault.delete(f"{ROOT}/{meeting_id}", recursive=True)
        except Exception:  # noqa: BLE001 — the first error is the one to report
            pass
        raise
    return read_meeting(meeting_id)
