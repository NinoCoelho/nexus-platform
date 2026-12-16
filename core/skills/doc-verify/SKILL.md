---
name: doc-verify
description: Render a generated .docx, .pptx, .xlsx or .pdf to PNG pages and look at them, plus recalculate spreadsheets and scan for #REF!/#DIV/0! errors. Use as the mandatory final step after creating or editing any document, before telling the user it is done ("check how it looks", "verify the layout").
type: procedure
role: qa
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

# doc-verify

Generated office files fail silently: overflowing text, empty slides, broken tables, wrong
fonts, `#REF!`. The only reliable check is to render and look.

## Prerequisites (run first)

```bash
soffice --version >/dev/null 2>&1 || { echo "missing: LibreOffice (soffice) -- install with: brew install --cask libreoffice (macOS) | apt-get install libreoffice"; exit 1; }
command -v pdftoppm >/dev/null || { echo "missing: pdftoppm -- install with: brew install poppler (macOS) | apt-get install poppler-utils"; exit 1; }
```

Use `soffice --version`, not `command -v soffice`: a leftover Homebrew shim can exist without LibreOffice behind it.
If a prerequisite is missing, tell the user what to install; do not claim the document was verified.

## Procedure

After `skill_view(name="doc-verify")`, use its `python.path` as `$SKILL_PYTHON` (Pillow enables the contact sheet, openpyxl the spreadsheet scan).

```bash
"$SKILL_PYTHON" ~/.nexus-platform/skills/doc-verify/scripts/render_check.py <file> [-o outdir] [--dpi 80|150]
```

1. Open `contact-sheet.png` first (multi-page files): check rhythm, consistency, empty or crowded pages.
2. Open individual `page-N.png` for anything suspicious; use `--dpi 150` to read small text.
3. Checklist per page: text clipped or overflowing; overlapping elements; logo present and not distorted;
   brand colors and fonts actually applied (not default Calibri/black); contrast readable; margins even;
   tables not split awkwardly; no leftover placeholder text.
4. Fix the source (not the PNG) and re-run. Repeat until clean; at least one fix-and-recheck pass for new decks.
5. xlsx: the script recalculates in LibreOffice and lists formula errors; exit code 2 means errors were found, fix them.

## Where it runs
The `terminal` usually runs in the server sandbox, which cannot see the vault. Verify the file where you built it (`/workspace/<file>`); if it exists only in the vault, bring it with `workspace_transfer` (`direction: "to_workspace"`) first. The renders are working files: look at them, do not deliver them unless asked. Never build bridges with `http_call`.

## Constraints
- Rendering is by LibreOffice, so fonts missing on this machine are substituted; judge fonts by the file's declared fonts, layout by the render.
- Output goes next to the source in `<file>.render/` unless `-o` is given; only old `page-*.png` / `contact-sheet.png` there are replaced.
