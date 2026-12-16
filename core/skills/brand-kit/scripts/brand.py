#!/usr/bin/env python3
"""Brand resolver for document skills (docx/pptx/xlsx/pdf). Stdlib only.

Resolution order: --brand NAME > $NEXUS_BRAND > <home>/brands/active > built-in default.
Client profiles live in <home>/brands/<slug>/brand.json (+ assets/).
<home> = $NEXUS_BRAND_HOME or ~/.nexus-platform.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import shutil
import sys
from pathlib import Path

DEFAULT = Path(__file__).resolve().parent.parent / "default" / "brand.json"
HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")
REQUIRED_COLORS = ["primary", "secondary", "accent", "background", "surface", "text", "muted"]
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")


def home() -> Path:
    return Path(os.environ.get("NEXUS_BRAND_HOME") or Path.home() / ".nexus-platform") / "brands"


def load_default() -> dict:
    return json.loads(DEFAULT.read_text("utf-8"))


def active_name(explicit: str | None) -> str | None:
    if explicit:
        return None if explicit == "default" else explicit
    env = os.environ.get("NEXUS_BRAND")
    if env:
        return None if env == "default" else env
    f = home() / "active"
    if f.is_file():
        v = f.read_text("utf-8").strip()
        return v or None
    return None


def profile_path(name: str) -> Path:
    if not SLUG.match(name):
        sys.exit(f"invalid profile name '{name}' (use a-z, 0-9, hyphen)")
    return home() / name / "brand.json"


def merge(base: dict, prof: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in prof.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        else:
            out[k] = v
    return out


def resolve(explicit: str | None = None) -> tuple[dict, str]:
    """Return (brand, source). Profile values override the default key by key."""
    base = load_default()
    name = active_name(explicit)
    if not name:
        return base, "built-in default"
    p = profile_path(name)
    if not p.is_file():
        sys.exit(f"brand profile '{name}' not found at {p} (see: brand.py list)")
    prof = json.loads(p.read_text("utf-8"))
    merged = merge(base, prof)
    # logos are stored relative to the profile dir; make them absolute
    for side in ("light_bg", "dark_bg"):
        lp = merged.get("logo", {}).get(side)
        if lp and not Path(lp).is_absolute():
            merged["logo"][side] = str((p.parent / lp).resolve())
    return merged, f"profile '{name}' ({p})"


def lum(h: str) -> float:
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def contrast(a: str, b: str) -> float:
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def validate(b: dict) -> tuple[list[str], list[str]]:
    errors, warns = [], []
    colors = b.get("colors", {})
    for k in REQUIRED_COLORS:
        v = colors.get(k)
        if not v or not HEX.match(v):
            errors.append(f"colors.{k} must be #RRGGBB (got {v!r})")
    for i, v in enumerate(b.get("chart_palette", [])):
        if not HEX.match(str(v)):
            errors.append(f"chart_palette[{i}] must be #RRGGBB (got {v!r})")
    for k in ("heading", "body"):
        if not b.get("fonts", {}).get(k):
            errors.append(f"fonts.{k} missing")
    if not errors:
        for fg, bg, minimum in (("text", "background", 7.0), ("muted", "background", 4.5),
                                ("primary", "background", 4.5), ("text", "surface", 4.5)):
            r = contrast(colors[fg], colors[bg])
            if r < minimum:
                warns.append(f"low contrast {fg} on {bg}: {r:.1f}:1 (want >= {minimum})")
        if contrast("#FFFFFF", colors["primary"]) < 4.5:
            warns.append("white text on primary is below 4.5:1 (titles/buttons on primary will be hard to read)")
    for side in ("light_bg", "dark_bg"):
        lp = b.get("logo", {}).get(side)
        if lp and not Path(lp).is_file():
            errors.append(f"logo.{side} file not found: {lp}")
    return errors, warns


def tokens(b: dict, fmt: str) -> str:
    c = b["colors"]
    if fmt == "css":
        lines = [f"  --brand-{k}: {v};" for k, v in c.items()]
        lines += [f"  --chart-{i + 1}: {v};" for i, v in enumerate(b.get("chart_palette", []))]
        lines += [f"  --font-{k}: '{v}', sans-serif;" for k, v in b["fonts"].items()]
        return ":root {\n" + "\n".join(lines) + "\n}"
    # pptxgenjs / python-docx / openpyxl all want hex without '#'
    out = {"colors": {k: v.lstrip("#") for k, v in c.items()},
           "chart_palette": [v.lstrip("#") for v in b.get("chart_palette", [])],
           "fonts": b["fonts"], "type_scale_pt": b.get("type_scale_pt", {}), "logo": b.get("logo", {})}
    return json.dumps(out, indent=2)


def set_path(b: dict, dotted: str, value: str) -> None:
    parts = dotted.split(".")
    cur = b
    for p in parts[:-1]:
        cur = cur.setdefault(p, {})
    if value.startswith("[") or value.startswith("{"):
        value = json.loads(value)
    cur[parts[-1]] = value


def cmd_show(a):
    b, src = resolve(a.brand)
    print(json.dumps({"source": src, "brand": b}, indent=2, ensure_ascii=False))


def cmd_tokens(a):
    b, _ = resolve(a.brand)
    print(tokens(b, a.format))


def cmd_validate(a):
    if a.file:
        b = merge(load_default(), json.loads(Path(a.file).read_text("utf-8")))
    else:
        b, _ = resolve(a.brand)
    errors, warns = validate(b)
    for e in errors:
        print("ERROR:", e)
    for w in warns:
        print("WARN: ", w)
    print("OK" if not errors else "INVALID")
    sys.exit(1 if errors else 0)


def cmd_list(a):
    cur = active_name(None) or "default"
    print(f"{'*' if cur == 'default' else ' '} default  (built-in)")
    root = home()
    if root.is_dir():
        for d in sorted(root.iterdir()):
            if (d / "brand.json").is_file():
                name = json.loads((d / "brand.json").read_text("utf-8")).get("name", d.name)
                print(f"{'*' if d.name == cur else ' '} {d.name}  ({name})")


def cmd_init(a):
    p = profile_path(a.name)
    if p.exists():
        sys.exit(f"profile '{a.name}' already exists: {p}")
    p.parent.mkdir(parents=True, exist_ok=True)
    (p.parent / "assets").mkdir(exist_ok=True)
    b = load_default()
    b["name"] = a.display or a.name
    p.write_text(json.dumps(b, indent=2, ensure_ascii=False) + "\n", "utf-8")
    print(f"created {p}  (edit with: brand.py set --brand {a.name} <key> <value>)")


def cmd_set(a):
    name = active_name(a.brand)
    if not name:
        sys.exit("no profile selected: the built-in default is read-only. Run `init <name>` first, then use --brand <name>.")
    p = profile_path(name)
    if not p.is_file():
        sys.exit(f"profile '{name}' not found; run `init {name}`")
    b = json.loads(p.read_text("utf-8"))
    for pair in a.pairs:
        if "=" not in pair:
            sys.exit(f"expected key=value, got '{pair}'")
        k, v = pair.split("=", 1)
        set_path(b, k, v)
    resolved = merge(load_default(), b)
    for side in ("light_bg", "dark_bg"):  # logo paths are profile-relative
        lp = resolved["logo"].get(side)
        if lp and not Path(lp).is_absolute():
            resolved["logo"][side] = str(p.parent / lp)
    errors, warns = validate(resolved)
    if errors:
        for e in errors:
            print("ERROR:", e)
        sys.exit("not saved: fix the errors above")
    p.write_text(json.dumps(b, indent=2, ensure_ascii=False) + "\n", "utf-8")
    for w in warns:
        print("WARN: ", w)
    print(f"saved {p}")


def cmd_set_logo(a):
    name = active_name(a.brand)
    if not name:
        sys.exit("no profile selected; run `init <name>` first and pass --brand <name>")
    p = profile_path(name)
    src = Path(a.file)
    if not src.is_file() or src.suffix.lower() not in (".png", ".jpg", ".jpeg", ".svg"):
        sys.exit("logo must be an existing .png/.jpg/.svg file (PNG with transparency preferred; docx/pptx do not embed SVG reliably)")
    assets = p.parent / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    dest = assets / f"logo-{a.on}{src.suffix.lower()}"
    shutil.copyfile(src, dest)
    b = json.loads(p.read_text("utf-8"))
    b.setdefault("logo", {})["light_bg" if a.on == "light" else "dark_bg"] = f"assets/{dest.name}"
    p.write_text(json.dumps(b, indent=2, ensure_ascii=False) + "\n", "utf-8")
    print(f"logo ({a.on} background) -> {dest}")


def cmd_use(a):
    root = home()
    root.mkdir(parents=True, exist_ok=True)
    if a.name != "default":
        if not profile_path(a.name).is_file():
            sys.exit(f"profile '{a.name}' not found")
    (root / "active").write_text(a.name + "\n", "utf-8")
    print(f"active brand: {a.name}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--brand", default=argparse.SUPPRESS,
                        help="profile name (overrides active); 'default' for built-in")
    ap.add_argument("--brand", default=None, help=argparse.SUPPRESS)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show", parents=[common]).set_defaults(fn=cmd_show)
    t = sub.add_parser("tokens", parents=[common])
    t.add_argument("--format", choices=["json", "css"], default="json")
    t.set_defaults(fn=cmd_tokens)
    v = sub.add_parser("validate", parents=[common])
    v.add_argument("file", nargs="?")
    v.set_defaults(fn=cmd_validate)
    sub.add_parser("list", parents=[common]).set_defaults(fn=cmd_list)
    i = sub.add_parser("init", parents=[common])
    i.add_argument("name")
    i.add_argument("--display")
    i.set_defaults(fn=cmd_init)
    s = sub.add_parser("set", parents=[common])
    s.add_argument("pairs", nargs="+", help="dotted.key=value, e.g. colors.primary=#0A2540")
    s.set_defaults(fn=cmd_set)
    lg = sub.add_parser("set-logo", parents=[common])
    lg.add_argument("file")
    lg.add_argument("--on", choices=["light", "dark"], default="light")
    lg.set_defaults(fn=cmd_set_logo)
    u = sub.add_parser("use", parents=[common])
    u.add_argument("name")
    u.set_defaults(fn=cmd_use)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
