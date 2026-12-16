---
name: docx-design
description: Create professional, branded Word documents (.docx) — reports, proposals, memos, contracts, briefs — with cover page, header/footer, page numbers, styled tables and optional table of contents. Use whenever the deliverable is a .docx or the user says "Word", "documento", "relatório em docx". Applies the active brand automatically.
type: procedure
role: design
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

# docx-design

Markdown in, polished `.docx` out. Pandoc converts the text using a reference document whose styles are
generated from the active brand (`brand-kit`); python-docx then adds the cover, header (logo + title),
footer ("Página X de Y"), table styling and TOC. Output is a normal, fully editable Word file
(real styles — Heading 1/2/3, Block Text, Source Code — not manual formatting).

## Prerequisites (run first)

```bash
command -v pandoc >/dev/null || { echo "missing: pandoc -- install with: brew install pandoc (macOS) | apt-get install pandoc (Debian/Ubuntu)"; exit 1; }
soffice --version >/dev/null 2>&1 || { echo "missing: LibreOffice (soffice) -- install with: brew install --cask libreoffice (macOS; if brew says it is installed, brew reinstall --cask libreoffice) | apt-get install libreoffice"; exit 1; }
```
`soffice` is only needed for the visual check (`doc-verify`). Without it, say the layout was **not** verified.

## Procedure

1. **Brand**: call the `brand-kit` skill (`brand.py show`). If the user named a client with no profile, ask before using the default.
2. **Write the content as Markdown** in a scratch file. Structure for the reader: one `#` title-level section per major part, `##`/`###` below; short paragraphs; tables for comparisons (pipe tables, header row required); `>` blockquote for the key recommendation/callout; images as `![caption](path.png)` with absolute or relative paths (PNG/JPG; diagrams: render to PNG with the `diagram-maker` skill first; charts: matplotlib PNG). Do **not** put the document title as a `#` heading if you pass `--title`.
3. **Build** (`$SKILL_PYTHON` = `python.path` from `skill_view(name="docx-design")`):
   ```bash
   "$SKILL_PYTHON" ~/.nexus-platform/skills/docx-design/scripts/docx_kit.py build content.md -o report.docx \
       --title "Relatório Trimestral" --subtitle "Resultados do Q4" --author "Acme S.A." --cover --toc
   ```
   Flags: `--cover` full cover page (logo, title, accent bar; no header/footer on page 1) — use for reports/proposals over ~3 pages, omit for memos/letters (a title block is placed on top instead); `--toc` table of contents; `--page A4|Letter` (default A4); `--margin-cm`; `--brand NAME`.
4. **Verify**: run the `doc-verify` skill on the output and fix the Markdown, not the docx, until clean.
5. Tell the user where the file is. If `--toc` was used, say: *Word asks to update fields on open; accept to fill the table of contents.* (Pandoc/LibreOffice cannot populate it.)

## Design rules
- Let the brand drive everything; never set fonts/colors by hand in the Markdown pipeline.
- Tables: max ~6 columns in portrait; right-align numbers (`---:`); keep header cells short. Wider data → landscape isn't supported here; split the table or move it to `xlsx-design`.
- One idea per page region: use `##` headings generously so the TOC and navigation pane are useful.
- Code blocks get brand mono font and a tinted background; keep them short.
- Dates/numbers in the user's locale (pt-BR: 15/12/2026, 1.416,50) — write them that way in the Markdown.

## Editing an existing .docx
Do not regenerate from Markdown; use `python-docx` on the file directly (via `$SKILL_PYTHON`) or convert it with `markitdown` to read it. Preserve its styles; brand changes belong in the style definitions, not per-run formatting.

## Constraints
- Brand fonts must be installed on the reader's machine; otherwise Word substitutes. The default brand uses Georgia/Calibri for that reason.
- SVG images are not embedded reliably; convert to PNG.
- Pandoc's syntax highlighting uses its own token colors inside code blocks.

## Delivering the file
The `terminal` usually runs in the server sandbox, which cannot see the vault. Build the file under `/workspace`, then deliver it with `workspace_transfer` (`direction: "to_vault"`, `workspace_path: "/workspace/<file>"`, `vault_path: "<folder>/<file>"`) and cite the returned `link` to the user. Check `executed_on` in the `terminal` result: if it shows the user's own computer (satellite), the file is already on their disk and no transfer is needed. Never build bridges with `http_call` or poll for files that no tool will create.
