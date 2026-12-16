#!/usr/bin/env python3
"""
PDF Maker — Generic PDF generator from Markdown/structured content.
Pillow for page rendering + fpdf2 for PDF assembly.
Supports multiple document types, dual fonts, stock photo backgrounds.

Usage:
  # From a JSON blueprint (programmatic)
  python3 pdf-maker.py build blueprint.json -o output.pdf

  # From markdown (auto-detected type)
  python3 pdf-maker.py from-md input.md -o output.pdf --type report
"""

import argparse
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance
from fpdf import FPDF

# ─── CONFIG ────────────────────────────────────────────────────

FONT_DIR = os.path.expanduser("~/.nexus-platform/fonts")
DPI = 150

# ─── FONTS ─────────────────────────────────────────────────────

FONT_ROLES = {
    "title_heavy":    "Inter-ExtraBold.ttf",
    "title_bold":     "Inter-Bold.ttf",
    "title_semibold": "Inter-SemiBold.ttf",
    "title_medium":   "Inter-Medium.ttf",
    "body_regular":   "Montserrat-Regular.ttf",
    "body_medium":    "Montserrat-Medium.ttf",
    "body_semibold":  "Montserrat-SemiBold.ttf",
    "body_bold":      "Montserrat-Bold.ttf",
    "body_extrabold": "Montserrat-ExtraBold.ttf",
    "label":          "Inter-SemiBold.ttf",
    "muted":          "Montserrat-Medium.ttf",
    "mono":           "Inter-Regular.ttf",
}

_font_cache = {}

# ─── BRAND (brand-kit skill) ───────────────────────────────────

_BRAND = None          # resolved brand dict while a brand theme is active
_BRAND_PROFILE_DIR = None
_FONT_INDEX = None
_warned = set()

# metric-compatible stand-ins for Office fonts that are not installed on macOS/Linux
_FONT_ALIASES = {
    "calibri": ["carlito"], "arial": ["arimo", "liberationsans"], "georgia": ["gelasio"],
    "timesnewroman": ["liberationserif", "tinos"], "consolas": ["inconsolata"], "cambria": ["caladea"],
}
_FONT_SEARCH_DIRS = [
    "/System/Library/Fonts/Supplemental", "/System/Library/Fonts", "/Library/Fonts",
    "~/Library/Fonts", "/usr/share/fonts", "/usr/local/share/fonts", "~/.fonts", "~/.local/share/fonts",
]


def _brand_module():
    here = Path(__file__).resolve()
    for cand in (here.parents[2] / "brand-kit" / "scripts" / "brand.py",
                 Path.home() / ".nexus-platform" / "skills" / "brand-kit" / "scripts" / "brand.py"):
        if cand.is_file():
            spec = importlib.util.spec_from_file_location("nexus_brand", cand)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    return None


def _warn_once(msg):
    if msg not in _warned:
        _warned.add(msg)
        print(f"warning: {msg}", file=sys.stderr)


def use_brand(name=None):
    """Activate the brand (profile NAME, or the active one / built-in default)."""
    global _BRAND, _BRAND_PROFILE_DIR
    bm = _brand_module()
    if bm is None:
        sys.exit("brand-kit skill not found (needed for the brand themes): install it or pick another --theme")
    _BRAND, _ = bm.resolve(name)
    prof = bm.active_name(name)
    _BRAND_PROFILE_DIR = (bm.home() / prof) if prof else None
    _font_cache.clear()


def clear_brand():
    global _BRAND, _BRAND_PROFILE_DIR, _FONT_INDEX
    if _BRAND is not None:
        _BRAND, _BRAND_PROFILE_DIR, _FONT_INDEX = None, None, None
        _font_cache.clear()


def _norm(stem):
    return re.sub(r"[\s_\-]+", "", stem.lower())


def _font_index():
    global _FONT_INDEX
    if _FONT_INDEX is None:
        idx = {}
        dirs = [FONT_DIR] + _FONT_SEARCH_DIRS
        if _BRAND_PROFILE_DIR:
            dirs.insert(0, str(_BRAND_PROFILE_DIR / "assets" / "fonts"))
        for d in dirs:  # earlier directories win (profile fonts, then ~/.nexus-platform/fonts, then system)
            root = Path(os.path.expanduser(d))
            if not root.is_dir():
                continue
            for f in root.rglob("*"):
                if f.suffix.lower() in (".ttf", ".otf"):
                    idx.setdefault(_norm(f.stem), str(f))
        _FONT_INDEX = idx
    return _FONT_INDEX


def find_family_file(family, bold):
    idx = _font_index()
    fam = _norm(family)
    for f in [fam] + _FONT_ALIASES.get(fam, []):
        names = [f + "bold", f + "b", f + "bd"] if bold else [f, f + "regular", f + "roman", f + "book"]
        for n in names:
            if n in idx:
                return idx[n]
    return None


def _brand_font_path(role):
    fonts = _BRAND["fonts"]
    if role.startswith("title"):
        family, bold = fonts["heading"], role in ("title_heavy", "title_bold", "title_semibold")
    elif role == "mono":
        family, bold = fonts.get("mono") or fonts["body"], False
    else:
        family, bold = fonts["body"], role in ("body_semibold", "body_bold", "body_extrabold", "label")
    path = find_family_file(family, bold)
    if path is None:
        _warn_once(f"brand font '{family}' ({'bold' if bold else 'regular'}) not found; using the built-in "
                   f"fallback. Put the .ttf in ~/.nexus-platform/fonts/ or the profile's assets/fonts/ to fix.")
    return path


def get_font(role, size):
    key = (role, size)
    if key not in _font_cache:
        path = _brand_font_path(role) if _BRAND else None
        if path:
            _font_cache[key] = ImageFont.truetype(path, size)
            return _font_cache[key]
        fname = FONT_ROLES.get(role, "Montserrat-Regular.ttf")
        fpath = os.path.join(FONT_DIR, fname)
        if os.path.exists(fpath):
            _font_cache[key] = ImageFont.truetype(fpath, size)
        else:
            fb = "/System/Library/Fonts/Supplemental/Arial.ttf"
            _font_cache[key] = ImageFont.truetype(fb, size) if os.path.exists(fb) else ImageFont.load_default()
    return _font_cache[key]


# ─── PALETTES ──────────────────────────────────────────────────

PALETTES = {
    "midnight": {
        "bg": (26, 26, 46), "surface": (15, 52, 96),
        "text": (240, 240, 245), "text_secondary": (195, 205, 225),
        "accent": (78, 154, 241), "highlight": (255, 200, 60),
        "danger": (235, 75, 75), "muted": (100, 110, 135),
        "gradient_top": (30, 30, 55), "gradient_bot": (12, 12, 28),
    },
    "slate": {
        "bg": (30, 42, 58), "surface": (40, 56, 76),
        "text": (238, 241, 245), "text_secondary": (180, 195, 220),
        "accent": (142, 172, 205), "highlight": (255, 210, 70),
        "danger": (220, 80, 70), "muted": (90, 105, 130),
        "gradient_top": (35, 50, 68), "gradient_bot": (18, 28, 42),
    },
    "coral": {
        "bg": (61, 12, 17), "surface": (80, 20, 28),
        "text": (255, 255, 255), "text_secondary": (255, 210, 210),
        "accent": (233, 69, 96), "highlight": (255, 220, 100),
        "danger": (255, 100, 100), "muted": (160, 100, 110),
        "gradient_top": (70, 18, 24), "gradient_bot": (40, 8, 12),
    },
    "noir": {
        "bg": (18, 18, 22), "surface": (30, 30, 38),
        "text": (245, 245, 250), "text_secondary": (190, 190, 210),
        "accent": (212, 175, 55), "highlight": (255, 215, 0),
        "danger": (200, 50, 50), "muted": (100, 100, 120),
        "gradient_top": (25, 25, 32), "gradient_bot": (8, 8, 14),
    },
    "clean": {
        "bg": (255, 255, 255), "surface": (245, 245, 250),
        "text": (20, 20, 30), "text_secondary": (80, 80, 100),
        "accent": (30, 100, 200), "highlight": (20, 60, 160),
        "danger": (200, 40, 40), "muted": (150, 150, 165),
        "gradient_top": (255, 255, 255), "gradient_bot": (240, 242, 248),
    },
    "warm": {
        "bg": (245, 236, 215), "surface": (235, 222, 195),
        "text": (50, 35, 20), "text_secondary": (100, 80, 60),
        "accent": (180, 100, 40), "highlight": (140, 70, 20),
        "danger": (180, 50, 30), "muted": (140, 120, 100),
        "gradient_top": (250, 242, 225), "gradient_bot": (235, 220, 195),
    },
}


# ─── BRAND PALETTES ────────────────────────────────────────────

def _rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _hex(t):
    return "#%02X%02X%02X" % tuple(int(x) for x in t)


def _mix(a, b, t):
    """a * (1-t) + b * t on RGB tuples."""
    return tuple(int(round(a[i] * (1 - t) + b[i] * t)) for i in range(3))


def palette_from_brand(b, dark=False):
    """Map brand tokens onto pdf-maker palette keys. Light: brand background + primary accents.
    Dark: primary as the page color, with accents picked for readable contrast."""
    bm = _brand_module()
    c = {k: _rgb(v) for k, v in b["colors"].items()}
    white, black = (255, 255, 255), (0, 0, 0)
    if not dark:
        return {
            "bg": c["background"], "surface": c["surface"],
            "text": c["text"], "text_secondary": c["muted"],
            "accent": c["primary"], "highlight": c["accent"], "danger": c["danger"],
            "muted": _mix(c["muted"], c["background"], 0.25),
            "gradient_top": c["background"], "gradient_bot": c["surface"],
            "page_accent": c["accent"],
        }
    bg = c["primary"]
    for _ in range(8):  # a light primary would make white text unreadable: darken until it carries white
        if bm.contrast("#FFFFFF", _hex(bg)) >= 7:
            break
        bg = _mix(bg, black, 0.15)

    def readable(*cands):  # first candidate with >= 4.5:1 against the page color, else white
        for cand in cands:
            if bm.contrast(_hex(cand), _hex(bg)) >= 4.5:
                return cand
        return white

    return {
        "bg": bg, "surface": _mix(bg, black, 0.25),
        "text": white, "text_secondary": _mix(white, bg, 0.2),
        "accent": readable(c["secondary"], _mix(c["secondary"], white, 0.45), c["accent"]),
        "highlight": readable(c["accent"], _mix(c["accent"], white, 0.4)),
        "danger": readable(c["danger"], _mix(c["danger"], white, 0.5)),
        "muted": _mix(white, bg, 0.45),
        "gradient_top": _mix(bg, white, 0.06), "gradient_bot": _mix(bg, black, 0.3),
        "page_accent": c["accent"],
    }


def get_palette(theme):
    if theme in ("brand", "brand-dark"):
        if _BRAND is None:
            use_brand(None)
        return palette_from_brand(_BRAND, dark=(theme == "brand-dark"))
    return PALETTES.get(theme, PALETTES["midnight"])


def paste_logo(img, page_type, theme, mx, my):
    """Brand logo: larger on the cover, discreet at the bottom of other pages. Skipped on colored accent pages
    and when no logo variant suits the page color (never a dark logo on a dark page)."""
    if _BRAND is None or page_type == "accent":
        return
    dark = theme == "brand-dark"
    lg = _BRAND.get("logo", {})
    path = lg.get("dark_bg") if dark else lg.get("light_bg")
    if not path or not os.path.exists(path) or path.lower().endswith(".svg"):
        return
    logo = Image.open(path).convert("RGBA")
    w, h = img.size
    target_h = int(h * (0.06 if page_type == "cover" else 0.032))
    logo = logo.resize((max(1, int(logo.width * target_h / logo.height)), target_h), Image.LANCZOS)
    y = max(20, my // 2 - target_h // 2) if page_type == "cover" else h - my // 2 - target_h // 2
    img.paste(logo, (mx, y), logo)


# ─── BLUEPRINT SPEC ────────────────────────────────────────────
#
# A blueprint is a JSON document describing the PDF to generate:
#
# {
#   "page_size": [1080, 1350],      // width, height in px
#   "margin": [70, 90],             // [x_margin, y_margin_top/bot]
#   "theme": "brand",               // palette name: brand | brand-dark | midnight | slate | coral | noir | clean | warm
#   "brand": "acme",                // optional brand-kit profile for the brand themes (default: active brand)
#   "bg_image": "path/to/photo.jpg",  // optional global bg
#   "pages": [
#     {
#       "type": "cover",            // page type determines layout
#       "bg_image": "path.jpg",     // optional per-page bg
#       "blocks": [
#         {
#           "role": "title_heavy",
#           "text": "Main Title Here",
#           "color": "highlight",
#           "align": "center",
#           "size": "fill",         // "fill" = auto-scale, or number = fixed px
#         },
#         {
#           "role": "body_medium",
#           "text": "Subtitle text",
#           "color": "text_secondary",
#           "align": "center",
#           "size": 28,
#         }
#       ]
#     },
#     {
#       "type": "body",
#       "blocks": [
#         {"role": "title_bold", "text": "Section Title", "color": "accent", "align": "left", "size": "fill"},
#         {"role": "body_regular", "text": "Body paragraph text here...", "color": "text_secondary", "align": "left", "size": "fill"},
#         {"role": "body_semibold", "text": "Key data point", "color": "accent", "align": "left", "size": "fill", "prefix": "→"},
#         {"role": "muted", "text": "Source: Reuters", "color": "muted", "align": "left", "size": "fill", "prefix": "—"},
#       ]
#     }
#   ]
# }
#
# Block fields:
#   role:     font role (title_heavy, body_regular, etc.)
#   text:     content string
#   color:    palette key (text, accent, highlight, muted, danger, etc.)
#   align:    "center" or "left"
#   size:     "fill" (auto-scale to fill page) or integer (fixed px)
#   prefix:   optional prefix character (→, —, etc.) rendered in same style
#   spacing:  "tight" (1.2), "normal" (1.35), "loose" (1.5) — default "normal"


# ─── TEXT HELPERS ──────────────────────────────────────────────

def wrap_text(text, font, max_width, draw):
    words = text.split()
    lines, current = [], ""
    for word in words:
        test = f"{current} {word}".strip()
        if draw.textbbox((0, 0), test, font=font)[2] <= max_width:
            current = test
        else:
            if current: lines.append(current)
            current = word
    if current: lines.append(current)
    return lines or [""]


INTER_BLOCK_GAP = 0.55  # fraction of line height between distinct blocks


def measure_blocks(blocks, max_w, draw, font_scale=1.0, spacing_mult=1.35):
    """Measure total height of rendered blocks. Returns (items, total_h)."""
    BASE_SIZES = {
        "title_heavy": 58, "title_bold": 46, "title_semibold": 38, "title_medium": 34,
        "body_extrabold": 48, "body_bold": 38, "body_semibold": 34,
        "body_medium": 30, "body_regular": 28, "body_light": 24,
        "label": 16, "muted": 20, "mono": 22,
    }
    SPACING = {"tight": 1.2, "normal": 1.35, "loose": 1.5}

    rendered = []
    for block_idx, block in enumerate(blocks):
        sp = SPACING.get(block.get("spacing", "normal"), 1.35)
        role = block.get("role", "body_regular")
        text = block.get("text", "")
        fixed_size = block.get("size")

        if fixed_size and fixed_size != "fill":
            size = int(fixed_size)
        else:
            base = BASE_SIZES.get(role, 28)
            size = max(14, int(base * font_scale))

        font = get_font(role, size)
        prefix = block.get("prefix", "")
        full_text = f"{prefix} {text}".strip() if prefix else text

        wrapped = wrap_text(full_text, font, max_w, draw)
        for i, wl in enumerate(wrapped):
            bbox = draw.textbbox((0, 0), wl, font=font)
            h = bbox[3] - bbox[1]
            is_block_end = (i == len(wrapped) - 1) and (block_idx < len(blocks) - 1)
            rendered.append({"text": wl, "font": font, "block": block, "height": h, "spacing": sp, "is_block_end": is_block_end})

    total_h = 0
    for r in rendered:
        total_h += int(r["height"] * r["spacing"])
        if r.get("is_block_end"):
            total_h += int(r["height"] * INTER_BLOCK_GAP)
    return rendered, total_h


def find_fill_scale(blocks, max_w, max_h, draw):
    """Binary search for largest font_scale that fills ~85%."""
    lo, hi = 0.4, 2.8
    best = 1.0
    for _ in range(25):
        mid = (lo + hi) / 2
        _, total_h = measure_blocks(blocks, max_w, draw, font_scale=mid)
        fill = total_h / max_h if max_h > 0 else 0
        if fill < 0.80: lo = mid; best = mid
        elif fill > 0.92: hi = mid
        else: best = mid; break
    return best


def draw_blocks(draw, blocks, palette, page_w, page_h, margin_x, margin_top, margin_bot):
    """Render blocks onto a page. Handles fill-scale and alignment."""
    max_w = page_w - (margin_x * 2) - 40
    max_h = page_h - margin_top - margin_bot

    # Check if any block uses "fill" sizing
    needs_fill = any(b.get("size") == "fill" or not b.get("size") for b in blocks)
    scale = find_fill_scale(blocks, max_w, max_h, draw) if needs_fill else 1.0

    rendered, total_h = measure_blocks(blocks, max_w, draw, font_scale=scale)
    y = margin_top + (max_h - total_h) // 2

    for r in rendered:
        text, font = r["text"], r["font"]
        block = r["block"]
        color_key = block.get("color", "text")
        color = palette.get(color_key, palette["text"])
        align = block.get("align", "center")

        bbox = draw.textbbox((0, 0), text, font=font)
        w = bbox[2] - bbox[0]

        if align == "center":
            x = (page_w - w) // 2
        else:
            x = margin_x

        draw.text((x, y), text, fill=color, font=font)
        y += int(r["height"] * r["spacing"])
        if r.get("is_block_end"):
            y += int(r["height"] * INTER_BLOCK_GAP)


# ─── BACKGROUNDS ───────────────────────────────────────────────

def make_gradient(palette, w, h):
    img = Image.new("RGB", (w, h), palette["bg"])
    draw = ImageDraw.Draw(img)
    top = palette.get("gradient_top", palette["bg"])
    bot = palette.get("gradient_bot", palette["bg"])
    for y in range(h):
        r = y / h
        c = tuple(int(top[i] + (bot[i] - top[i]) * r) for i in range(3))
        draw.line([(0, y), (w, y)], fill=c)
    return img


def make_photo_bg(path, palette, w, h, darkness=0.45, blur=4, tint=0.45):
    photo = Image.open(path).convert("RGB").resize((w, h), Image.LANCZOS)
    photo = photo.filter(ImageFilter.GaussianBlur(radius=blur))
    photo = ImageEnhance.Brightness(photo).enhance(1.0 - darkness)
    overlay = Image.new("RGB", (w, h), palette["bg"])
    return Image.blend(photo, overlay, tint)


def make_solid(color, w, h):
    return Image.new("RGB", (w, h), color)


# ─── BLUEPRINT BUILDER ─────────────────────────────────────────

def build_from_blueprint(bp):
    """Build a PDF from a blueprint dict. Returns list of PIL Images."""
    page_w, page_h = bp.get("page_size", [1080, 1350])
    margins = bp.get("margin", [70, 90])
    mx, my = margins[0], margins[1]
    theme = bp.get("theme", "brand")
    if theme in ("brand", "brand-dark"):
        use_brand(bp.get("brand"))
    else:
        clear_brand()  # legacy themes keep their own fonts, even after a brand render in the same process
    palette = get_palette(theme)
    global_bg = bp.get("bg_image")

    pages = []
    for page in bp.get("pages", []):
        # Background
        page_bg = page.get("bg_image") or global_bg
        page_type = page.get("type", "body")

        if page_bg and os.path.exists(str(page_bg)):
            img = make_photo_bg(str(page_bg), palette, page_w, page_h)
        elif page_type == "cover":
            img = make_gradient(palette, page_w, page_h)
        elif page_type == "accent":
            color = page.get("bg_color")
            if color:
                img = make_solid(tuple(color), page_w, page_h)
            else:
                img = make_solid(palette.get("page_accent") or palette.get("danger", palette["bg"]), page_w, page_h)
        else:
            img = make_gradient(palette, page_w, page_h)

        draw = ImageDraw.Draw(img)
        blocks = page.get("blocks", [])

        # Optional label
        if page.get("label"):
            draw.text((mx, my - 10), page["label"],
                      fill=palette["muted"], font=get_font("label", 14))

        draw_blocks(draw, blocks, palette, page_w, page_h, mx, my, my)
        if theme in ("brand", "brand-dark"):
            paste_logo(img, page_type, theme, mx, my)
        pages.append(img)

    return pages


# ─── PDF ASSEMBLY ──────────────────────────────────────────────

def save_pdf(pages, output_path, page_size):
    pdf = FPDF(unit="pt", format=page_size)
    tmps = []
    for i, img in enumerate(pages):
        tmp = f"/tmp/_pdfmaker_{i}.png"
        img.save(tmp, "PNG", dpi=(DPI, DPI))
        tmps.append(tmp)
        pdf.add_page()
        pdf.image(tmp, x=0, y=0, w=page_size[0], h=page_size[1])
    pdf.output(output_path)
    for f in tmps: os.unlink(f)
    mb = os.path.getsize(output_path) / (1024*1024)
    print(f"✅ {output_path} ({len(pages)} pages, {mb:.1f} MB)")


# ─── BLUEPRINT BUILDERS ────────────────────────────────────────
# Helper functions to create blueprints for common document types.

def blueprint_report(title, subtitle, sections, theme="brand", page_size=None, brand=None):
    """Create a multi-page report blueprint.
    sections: [{"title": "...", "items": [{"role": "...", "text": "...", ...}]}]
    """
    ps = page_size or [1080, 1350]
    mx, my = 70, 90

    pages = []
    # Cover page
    cover_blocks = [
        {"role": "title_heavy", "text": title, "color": "text", "align": "center", "size": "fill"},
        {"role": "body_medium", "text": subtitle, "color": "text_secondary", "align": "center", "size": "fill"},
    ]
    pages.append({"type": "cover", "blocks": cover_blocks})

    # Section pages
    for section in sections:
        blocks = []
        if section.get("title"):
            blocks.append({"role": "title_bold", "text": section["title"], "color": "accent", "align": "left", "size": "fill"})
        for item in section.get("items", []):
            blocks.append({**item, "size": item.get("size", "fill")})
        if blocks:
            pages.append({"type": "body", "blocks": blocks})

    bp = {"page_size": ps, "margin": [mx, my], "theme": theme, "pages": pages}
    if brand:
        bp["brand"] = brand
    return bp


def blueprint_carousel(slides_data, theme="midnight"):
    """Create a carousel blueprint from slide data.
    slides_data: [{"type": "HOOK", "lines": ["text", ...]}, ...]
    """
    ps = [1080, 1350]
    mx, my = 70, 90

    pages = []
    for slide in slides_data:
        stype = slide.get("type", "CORE")
        lines = slide.get("lines", [])
        blocks = []

        for line in lines:
            line = line.strip()
            if not line: continue

            # Classify
            if line.startswith("**") and line.endswith("**"):
                blocks.append({"role": "title_heavy", "text": line.strip("*"), "color": "highlight", "align": "center" if stype in ("HOOK", "CUT", "QUESTION") else "left"})
            elif line.startswith("**"):
                blocks.append({"role": "title_bold", "text": line.replace("**", ""), "color": "text", "align": "center" if stype in ("HOOK", "CUT", "QUESTION") else "left"})
            elif line.startswith("→"):
                arrow_align = "center" if stype in ("HOOK", "CUT", "QUESTION") else "left"
                blocks.append({"role": "body_semibold", "text": line.lstrip("→ "), "color": "accent", "align": arrow_align, "prefix": "→"})
            elif line.startswith("—"):
                dash_align = "center" if stype in ("HOOK", "CUT", "QUESTION") else "left"
                blocks.append({"role": "muted", "text": line.lstrip("— "), "color": "muted", "align": dash_align, "prefix": "—"})
            else:
                align = "center" if stype in ("HOOK", "CUT", "QUESTION") else "left"
                blocks.append({"role": "body_regular", "text": line, "color": "text_secondary", "align": align})

        # Special page types
        page = {"type": "body", "blocks": blocks}
        if stype == "HOOK":
            page["type"] = "cover"
        elif stype == "CUT":
            # Check if thesis line → red bg
            full = " ".join(lines).lower()
            if any(kw in full for kw in ["chose the employee", "chose itself"]):
                page["type"] = "accent"
                for b in page["blocks"]:
                    if b.get("color") in ("highlight", "text"):
                        b["color"] = "text"
                    else:
                        b["color"] = "text_secondary"
        elif stype == "COUNTER":
            page["label"] = "THE OTHER SIDE"

        pages.append(page)

    return {"page_size": ps, "margin": [mx, my], "theme": theme, "pages": pages}


# ─── CLI ───────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="PDF Maker — generate PDFs from blueprints or markdown")
    sub = parser.add_subparsers(dest="command")

    # build from JSON blueprint
    p_build = sub.add_parser("build", help="Build PDF from JSON blueprint")
    p_build.add_argument("blueprint", help="JSON blueprint file")
    p_build.add_argument("--output", "-o", required=True, help="Output PDF path")
    p_build.add_argument("--bg-image", help="Global background image")
    p_build.add_argument("--brand", help="brand-kit profile for the brand themes (default: active brand)")

    # from markdown (simple)
    p_md = sub.add_parser("from-md", help="Build PDF from markdown file")
    p_md.add_argument("input", help="Markdown file")
    p_md.add_argument("--output", "-o", help="Output PDF path")
    p_md.add_argument("--theme", "-t", choices=["brand", "brand-dark", *PALETTES.keys()], default="brand",
                      help="brand = light, from the active brand; brand-dark = brand primary as page color")
    p_md.add_argument("--brand", help="brand-kit profile for the brand themes (default: active brand)")
    p_md.add_argument("--type", choices=["report", "article", "slides"], default="report")
    p_md.add_argument("--bg-image", help="Background image")
    p_md.add_argument("--page-size", choices=["portrait", "landscape", "square"], default="portrait")

    args = parser.parse_args()

    if args.command == "build":
        with open(args.blueprint) as f:
            bp = json.load(f)
        if args.bg_image:
            bp["bg_image"] = args.bg_image
        if args.brand:
            bp["brand"] = args.brand
        pages = build_from_blueprint(bp)
        save_pdf(pages, args.output, bp.get("page_size", [1080, 1350]))

    elif args.command == "from-md":
        sizes = {"portrait": [1080, 1350], "landscape": [1350, 1080], "square": [1080, 1080]}
        ps = sizes[args.page_size]
        out = args.output or os.path.join(
            os.path.expanduser("~/.nexus-platform/vault"),
            Path(args.input).stem + ".pdf"
        )

        with open(args.input) as f:
            content = f.read()

        # Extract title and sections from markdown
        lines = content.split("\n")
        title = ""
        subtitle = ""
        sections = []
        current_section = None

        for line in lines:
            if line.startswith("# ") and not title:
                title = line.lstrip("# ").strip()
            elif line.startswith("## ") and title:
                if current_section:
                    sections.append(current_section)
                current_section = {"title": line.lstrip("## ").strip(), "items": []}
            elif line.startswith("> ") and not subtitle:
                subtitle = line.lstrip("> ").strip()
            elif current_section and line.strip():
                text = line.strip().lstrip("- ").strip()
                if text:
                    is_bold = text.startswith("**")
                    current_section["items"].append({
                        "role": "body_bold" if is_bold else "body_regular",
                        "text": text.replace("**", ""),
                        "color": "text" if is_bold else "text_secondary",
                        "align": "left"
                    })

        if current_section:
            sections.append(current_section)

        bp = blueprint_report(title, subtitle, sections, theme=args.theme, page_size=ps, brand=args.brand)
        if args.bg_image:
            bp["bg_image"] = args.bg_image
        pages = build_from_blueprint(bp)
        save_pdf(pages, out, ps)

    else:
        parser.print_help()


if __name__ == "__main__":
    main()
