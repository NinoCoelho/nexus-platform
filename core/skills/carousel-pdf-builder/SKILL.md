---
name: carousel-pdf-builder
description: Render carousel copy (slides typed HOOK/FRAME/CORE/COUNTER/CUT/QUESTION in markdown) into a LinkedIn-ready 1080x1350 PDF using the pdf-maker engine; use after the carousel copy exists ("generate the carousel PDF", "build the slides"). Skip for generic reports or one-pagers (use pdf-maker).
type: procedure
role: design
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

## When to use

- After carousel copy exists (via `iterative-carousel-coordinator`, optionally a design spec from `carousel-designer`), generate the visual PDF
- Any time you have a carousel markdown (vault file or pasted) and need a LinkedIn-ready PDF
- When the user says "generate the carousel PDF" or "build the slides"

## How it works

There is no separate carousel script: this skill drives the `pdf-maker` engine (`blueprint_carousel()` -> `build_from_blueprint()` -> `save_pdf()`), which owns fonts, text-fit, themes and PDF assembly. Output pages are images (text is not selectable), which is fine for carousels.

## Prerequisites

This skill has an isolated Python environment (`Pillow` + `fpdf2`). After `skill_view(name="carousel-pdf-builder")`, use the `python.path` from the response as `$SKILL_PYTHON`.

```bash
test -f ~/.nexus-platform/skills/pdf-maker/scripts/pdf-maker.py || { echo "missing: pdf-maker skill (scripts/pdf-maker.py)"; exit 1; }
ls ~/.nexus-platform/fonts/Inter-ExtraBold.ttf ~/.nexus-platform/fonts/Montserrat-Regular.ttf 2>/dev/null || echo "warning: Inter/Montserrat missing in ~/.nexus-platform/fonts -- pdf-maker falls back to Arial"
```

## Steps

### 1. Get the copy and (optionally) the design spec

Read the carousel markdown. Each slide is a `##`/`###` heading naming its type (`HOOK`, `FRAME`, `CORE`, `COUNTER`, `CUT`, `QUESTION`) followed by its lines; stop at the `Speaker Notes` heading (any level) -- notes are never rendered. If the markdown lives in the vault and the terminal is in the server sandbox, copy it with `workspace_transfer` (`direction: "to_workspace"`). Line conventions understood by the engine: `**bold**` = headline, `→ text` = accent bullet, `— text` = muted source line, anything else = body.

### 2. Build

Write the slides to `/workspace/slides.json` as `[{"type": "HOOK", "lines": ["..."]}, ...]`, then:

```bash
"$SKILL_PYTHON" - <<'PY'
import importlib.util, json, os
p = os.path.expanduser("~/.nexus-platform/skills/pdf-maker/scripts/pdf-maker.py")
spec = importlib.util.spec_from_file_location("pdf_maker", p)
pm = importlib.util.module_from_spec(spec); spec.loader.exec_module(pm)
slides = json.load(open("/workspace/slides.json"))
bp = pm.blueprint_carousel(slides, theme="midnight")   # midnight|slate|coral|noir|clean|warm|brand|brand-dark
# Optional photo backgrounds (downloaded earlier with the stock-media skill):
#   bp["bg_image"] = "/workspace/bg.jpg"            # all slides
#   bp["pages"][0]["bg_image"] = "/workspace/hook.jpg"  # one slide
pm.save_pdf(pm.build_from_blueprint(bp), "/workspace/carousel.pdf", bp["page_size"])
PY
```

For brand-aware output use `theme="brand"`/`"brand-dark"` (see the Brand section of `pdf-maker`; call `brand-kit` first). If a `carousel-designer` spec exists, use it to choose theme, backgrounds and per-slide `bg_color`/`bg_image` edits on `bp["pages"]` before saving; the engine has no `--design-spec` flag.

### 3. Verify

Run the `doc-verify` skill on the PDF (contact sheet, then individual pages); fix the slides and rebuild.

### 4. Deliver

The `terminal` usually runs in the server sandbox, which cannot see the vault. Deliver with `workspace_transfer` (`direction: "to_vault"`, `workspace_path: "/workspace/carousel.pdf"`, `vault_path: "<folder>/carousel.pdf"`) and cite the returned `link` to the user. Check `executed_on` in the `terminal` result: if it shows the user's own computer (satellite), the file is already on their disk and no transfer is needed. Never build bridges with `http_call` or poll for files that no tool will create.

## Gotchas

- **Parser rule**: nothing after `Speaker Notes` is rendered, so visual-direction notes placed there are ignored.
- **Slide types** drive layout: HOOK = cover, CUT = centered (accent page when the thesis phrase matches), COUNTER = "THE OTHER SIDE" label.
- **Stock photos** are not fetched automatically: download with `stock-media` first, then set `bg_image` as above.
- **Fonts**: missing Inter/Montserrat fall back to Arial; tell the user.
