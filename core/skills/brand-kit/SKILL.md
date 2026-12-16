---
name: brand-kit
description: Resolve and manage the brand (colors, fonts, logo, chart palette) used by every document skill (docx, pptx, xlsx, pdf, diagrams). Use BEFORE generating any branded document, and when the user wants to set up or change a client's branding ("use the client's colors", "add the logo", "create a brand for Acme", "switch brand"). A built-in default brand is always available.
type: procedure
role: design
platform: nexus
platform_version: "0.1"
nexus_status: stable
nexus_authored_by: builtin
---

# brand-kit

One source of truth for visual identity. Document skills read the brand from here; none of them
hardcode colors or fonts. A **built-in default brand** always exists, so documents look
professional with zero setup. Each client can have a **profile** that overrides the default key by key.

Script (stdlib only, no venv): `~/.nexus-platform/skills/brand-kit/scripts/brand.py`
(called `brand.py` below; run with `python3 -I`).

## Resolution order
`--brand NAME` > `$NEXUS_BRAND` > active profile (`brands/active`) > built-in default.
Profiles live in `~/.nexus-platform/brands/<slug>/brand.json` with logos in `assets/`.

## When generating a document (every document skill)

1. Run `brand.py show` — note the `source`. If it says "built-in default" and the user mentioned a
   client or company, ask once whether to use/create that client's profile instead of guessing.
2. Run `brand.py tokens` (JSON, hex **without** `#` — ready for pptxgenjs, python-docx, openpyxl)
   or `brand.py tokens --format css` (HTML/PDF/diagrams).
3. Use only these tokens: `colors.*`, `chart_palette` (in order, for series), `fonts.heading/body/mono`,
   `type_scale_pt`, `logo.light_bg` / `logo.dark_bg` (pick by the background it sits on; may be null — then omit the logo, never invent one).
4. Fonts must exist on the reader's machine: if a brand font is unusual, keep a safe fallback and tell the user it needs to be installed.
5. After building, verify visually with the `doc-verify` skill.

## When the user wants to customize branding

Gather from the user (ask only for what is missing): client name, primary color, secondary/accent
(or let the default fill them), fonts, logo file (PNG with transparent background preferred; SVG is not embedded reliably in docx/pptx), tone of voice.
If they only have a brand PDF/site/deck, extract the colors/fonts from it (`markitdown`, `ocr`, or view the image) and **confirm the values with the user before saving**.

```bash
brand.py init acme --display "Acme S.A."                 # new profile, starts from the default
brand.py set --brand acme colors.primary=#0A2540 colors.accent=#E4572E fonts.heading=Montserrat
brand.py set --brand acme 'chart_palette=["#0A2540","#2A7F8E","#E4572E","#8A9BB0"]' voice="Formal e técnico."
brand.py set-logo ./logo.png --on light --brand acme      # --on dark for a version used over dark backgrounds
brand.py validate --brand acme                            # hex format + WCAG contrast warnings
brand.py use acme                                         # make it the active brand
brand.py list                                             # profiles; * marks the active one
```

`set` refuses invalid values (nothing is saved) and prints WARN lines for low contrast. Treat a WARN
as a design problem: tell the user and propose an adjusted color instead of silently saving.

## Constraints
- The built-in default is read-only. To change it for one client, `init` a profile.
- Never overwrite or delete another client's profile; `init` fails if the name exists.
- Do not put secrets or client confidential data in `brand.json`; it is plain text.
