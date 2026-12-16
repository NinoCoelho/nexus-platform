---
name: pdf-maker
description: Generate designed PDFs (image-based pages) from Markdown or a JSON blueprint — one-pagers, covers, slides-as-PDF, short reports; use when the user says "make a PDF of this" or "export this as a PDF" and does not need selectable text. Skip when the PDF must be searchable/editable text (use docx-design) or for LinkedIn carousels (carousel-pdf-builder).
type: procedure
role: design
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

## When to use

- Generating a PDF report from a vault markdown file (tech daily, research, analysis)
- Converting any structured content into a visually designed PDF document
- When another skill (carousel-pdf-builder, etc.) needs a PDF engine under the hood
- When the user says "make a PDF of this" or "export this as a PDF"

## Architecture

```
pdf-maker.py (generic engine)
    ├── blueprint_report()    → multi-page reports with sections
    ├── blueprint_carousel()  → carousel slides (used by carousel-pdf-builder)
    ├── build_from_blueprint()→ renders pages from JSON spec
    └── save_pdf()            → assembles pages into final PDF
```

## Requirements

This skill has an isolated Python environment managed by Nexus (provides `Pillow` + `fpdf2`). After calling `skill_view(name="pdf-maker")`, use the `python.path` from the response (referred to as `$SKILL_PYTHON` below).
- Inter + Montserrat fonts at `~/.nexus-platform/fonts/` (optional — falls back to Arial)
- Script (bundled with this skill): `~/.nexus-platform/skills/pdf-maker/scripts/pdf-maker.py`
- The filename has a hyphen, so it cannot be `import`ed by name; from Python load it with `importlib.util.spec_from_file_location("pdf_maker", <path>)`.

## Brand (default)

Documents use the active brand by default: the `brand` theme (light) or `brand-dark` (the brand's primary color as the page),
with brand heading/body fonts, brand colors and the logo (large on the cover, discreet at the foot of other pages; skipped on
colored accent pages and when no logo suits the page color — `brand-dark` needs `logo.dark_bg`).
Call the `brand-kit` skill first (`brand.py show`); a client named but no profile → ask before using the default.
The legacy themes (midnight, slate, coral, noir, clean, warm) are still available when the user wants that look, and
the carousel flow keeps `midnight` unless told otherwise.

- Blueprint: `"theme": "brand"` (or `"brand-dark"`) and optionally `"brand": "<profile>"`.
- **Fonts**: pages are drawn with Pillow, which needs `.ttf/.otf` files. The brand font is looked up in the profile's
  `assets/fonts/`, `~/.nexus-platform/fonts/`, then system font folders (Office stand-ins: Calibri→Carlito, Arial→Arimo/Liberation, Georgia→Gelasio).
  If it is missing the script warns on stderr and falls back to Inter/Montserrat — tell the user and ask for the font file
  (`~/.nexus-platform/brands/<client>/assets/fonts/`).
- **Limit**: output pages are images — text is **not selectable or searchable**. For reports people will read, search, quote or edit, use `docx-design`; use this engine for designed one-pagers, covers, slides-as-PDF and carousels.
- Verify with the `doc-verify` skill (it renders PDFs too).

## Steps

### 1. From Markdown (quick)

```bash
"$SKILL_PYTHON" ~/.nexus-platform/skills/pdf-maker/scripts/pdf-maker.py from-md <input.md> -o output.pdf [options]
```

Options:
- `--theme brand|brand-dark|midnight|slate|coral|noir|clean|warm` — color palette (**default: `brand`**, see Brand below)
- `--brand NAME` — brand-kit profile for the brand themes (default: the active brand)
- `--page-size portrait|landscape|square` — default: portrait
- `--bg-image photo.jpg` — stock photo background
- `--type report|article|slides` — layout mode (default: report)

Markdown parsing: extracts `# Title`, `> subtitle`, `## Section` headers, and `- list items`. Bold items get emphasized styling.

### 2. From JSON Blueprint (full control)

```bash
"$SKILL_PYTHON" ~/.nexus-platform/skills/pdf-maker/scripts/pdf-maker.py build blueprint.json -o output.pdf
```

**Blueprint format:**

```json
{
  "page_size": [1080, 1350],
  "margin": [70, 90],
  "theme": "midnight",
  "bg_image": "optional/global/bg.jpg",
  "pages": [
    {
      "type": "cover|body|accent",
      "bg_image": "optional/per-page/bg.jpg",
      "bg_color": [235, 75, 75],
      "label": "optional top-left label",
      "blocks": [
        {
          "role": "title_heavy|title_bold|body_regular|body_semibold|muted|...",
          "text": "Content text",
          "color": "text|accent|highlight|muted|danger|text_secondary",
          "align": "center|left",
          "size": "fill|42",
          "prefix": "→|—|•",
          "spacing": "tight|normal|loose"
        }
      ]
    }
  ]
}
```

### 3. Programmatic (from other Python scripts)

```python
import importlib.util, os
_p = os.path.expanduser("~/.nexus-platform/skills/pdf-maker/scripts/pdf-maker.py")
_spec = importlib.util.spec_from_file_location("pdf_maker", _p)
pm = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(pm)

bp = pm.blueprint_report(
    title="My Report",
    subtitle="April 2026 Summary",
    sections=[
        {"title": "Section 1", "items": [
            {"role": "body_regular", "text": "Content here", "color": "text_secondary", "align": "left"}
        ]}
    ],
    theme="midnight"
)
pages = pm.build_from_blueprint(bp)
pm.save_pdf(pages, "output.pdf", bp["page_size"])
```

## Delivering the file

The `terminal` usually runs in the server sandbox, which cannot see the vault. Build the PDF under `/workspace` (`-o /workspace/<file>.pdf`; if the input is a vault markdown, bring it first with `workspace_transfer` `direction: "to_workspace"`), then deliver it with `workspace_transfer` (`direction: "to_vault"`, `workspace_path: "/workspace/<file>.pdf"`, `vault_path: "<folder>/<file>.pdf"`) and cite the returned `link` to the user. Check `executed_on` in the `terminal` result: if it shows the user's own computer (satellite), the file is already on their disk and no transfer is needed. Never build bridges with `http_call` or poll for files that no tool will create.

## Font Roles

| Role | Font | Used For |
|---|---|---|
| `title_heavy` | Inter ExtraBold | Main titles, hero text |
| `title_bold` | Inter Bold | Section headers |
| `title_semibold` | Inter SemiBold | Sub-sections |
| `body_extrabold` | Montserrat ExtraBold | Emphasis body |
| `body_bold` | Montserrat Bold | Strong body text |
| `body_semibold` | Montserrat SemiBold | Data points |
| `body_medium` | Montserrat Medium | Subtitles |
| `body_regular` | Montserrat Regular | Standard body |
| `muted` | Montserrat Medium | Source attribution |
| `label` | Inter SemiBold | Small labels |

## Palettes

| Theme | Style | Best For |
|---|---|---|
| `midnight` | Deep navy + electric blue | Tech, data, reports |
| `slate` | Charcoal + ice blue | SaaS, engineering docs |
| `coral` | Deep rose + coral | Bold, marketing |
| `noir` | Black + gold | Premium, editorials |
| `clean` | White + blue | Professional, print-friendly |
| `warm` | Cream + terracotta | Lifestyle, human interest |

## Text-Fit Engine

When block size is `"fill"`, the engine binary-searches for the largest font size that fills ~85% of available vertical space. Short content gets big text; dense content scales down.

## Gotchas

- **Blueprint validation is minimal** — malformed blueprints will crash. Validate JSON before passing.
- **Long sections** in `from-md` mode may need manual splitting. The parser auto-paginates by `##` headers.
- **Font fallback** — if Inter/Montserrat missing, falls back to Arial. Always verify fonts exist.
- **Stock photos are NOT fetched by this skill** — use `--bg-image` with a photo downloaded via the `stock-media` skill.
