---
name: rich-pptx-design
description: Create professional, on-brand PowerPoint decks (.pptx, editable, native charts and tables) from an outline, with automatic layout, brand colors/fonts/logo, a linter and a visual check. Use whenever the deliverable is a .pptx, slide deck, pitch or presentation, or an existing deck must be redesigned.
type: procedure
role: design
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---
# Rich PowerPoint Design

You do **not** hand-write slide geometry. You write an **outline** (JSON: one entry per slide, each with a
layout), the builder lays it out with the brand, a linter measures it, and you LOOK at the render.
If something is wrong, fix the **outline** and rebuild. Never patch the generated `.pptx`.

## Prerequisites
```bash
command -v node >/dev/null || { echo "missing: node -- brew install node | apt-get install nodejs"; exit 1; }
npm ls -g pptxgenjs >/dev/null 2>&1 || { echo "missing: pptxgenjs -- npm install -g pptxgenjs"; exit 1; }
soffice --version >/dev/null 2>&1 || { echo "missing/broken: LibreOffice -- brew install --cask libreoffice (broken Homebrew shim: brew reinstall --cask libreoffice)"; exit 1; }
pdftoppm -v >/dev/null 2>&1 || { echo "missing: pdftoppm -- brew install poppler | apt-get install poppler-utils"; exit 1; }
```
Python deps (`python-pptx`, `Pillow`) come from this skill's `requirements.txt` venv. All scripts are in `scripts/`.

## Workflow
1. **Brief.** Who is in the room, what decision or understanding must they leave with, how many slides (default 6–10), source data. Ask only what you cannot infer.
2. **Story before layout.** Write the slide titles first, as a chain of conclusions someone could read alone
   ("A receita acelerou a cada trimestre", not "Receita"). One message per slide. Pick a shape: *decision* (situation → options → recommendation → next steps), *update* (headline KPIs → drivers → risks → asks), *explain* (problem → how it works → example → implications).
3. **Brand.** The `brand-kit` skill owns it. For a client: `python3 -I ../brand-kit/scripts/brand.py show` (or `--brand NOME`).
   Never invent a palette; the builder reads colors, chart palette, fonts and logo from the active brand. Pass `--brand NOME` when the user names a client.
4. **Outline.** Write `outline.json` (schema: `schema/outline.schema.json`; full example: `references/example-outline.json`). Pick the layout by the slide's **job**, not by taste:

| Layout | Use for |
|---|---|
| `cover`, `closing` | open / close (dark); closing carries the decision or contact |
| `agenda`, `section` | map of the talk / chapter break (long decks only) |
| `kpis`, `big_stat` | 2–4 headline numbers / ONE number that carries the argument |
| `chart`, `table` | native chart with a takeaway / options on ≤4 attributes, ≤8 rows |
| `cards` (`two_col`), `process`, `timeline` | parallel points / ordered steps / dated milestones |
| `callout`, `quote`, `split` | the recommendation / third-party proof / image + short argument |
| `bullets` | ≤5 short points, optional image or diagram (the fallback, never 3 in a row) |

Fields, limits and when NOT to use each: `references/layouts.md`. Story shapes and title formulas: `references/narrative.md`. Taste rules: `references/taste.md` (read it once per deck).

5. **Build.** `node scripts/build_deck.mjs outline.json -o deck.pptx [--brand NOME]`. Validation errors name the slide and the fix; correct the outline and rerun.
6. **Lint.** `python scripts/deck_lint.py deck.pptx [--brand NOME]` — exit 2 means errors. It measures text with the brand font and reports overflow, off-slide, overlaps, text under images, minimum fonts, contrast, near-misaligned edges, filler/placeholder text, wrapped KPI numbers, empty areas, repeated layouts, missing alt text, missing logo. Fix at the **outline** (shorten text, split the slide, change layout) until it reports 0 errors. Do not shrink fonts to make things fit.
7. **Look.** `python scripts/deck_render.py deck.pptx -o render` and read `render/contact-sheet.png`; zoom a suspect slide with `--slide N --crop x0,y0,x1,y1`. The linter cannot judge taste: check hierarchy, balance, empty space, and that every title states a conclusion. Fix and repeat from step 5.
8. **Deliver.** Save the `.pptx` and `outline.json` next to each other (the outline is the editable source). Tell the user the file path, the brand used, and anything the lint could only warn about. Mention that fonts missing on their machine (e.g. brand fonts) make PowerPoint substitute them.

## Content rules the linter cannot fully enforce
- Title = conclusion, ≤ 2 lines. Body text is sentences or fragments a person would say; no "Key takeaways:" labels.
- KPI `value` is short ("R$ 14,1 mi" is the limit); put scale or unit in the label. Never invent numbers: use the user's data, or mark the deck clearly as illustrative (put it in `footer`).
- A chart needs a takeaway that says what to see in it. Pie/doughnut only for ≤5 parts that sum to a whole; otherwise bar.
- Vary layouts: never 3 of the same in a row. Not every slide needs a visual, but every slide needs a job.
- Diagrams (flows, architecture, org charts): use the `diagram-maker` skill, render a PNG (`--transparent` if needed) and place it with `bullets` + `image` (always with `alt`).
- Photos/illustrations: `image-generator` / `stock-media`; give each an `alt`.
- Don't: bullets under every title, centered body text, underline rules under titles, dark-with-neon or blue-bar-plus-bullets defaults, more than ~700 characters on a slide.

## Reading or changing an existing deck
- A deck built by this skill has its `outline.json`: edit that and rebuild (always the best path).
- Any other deck: `python scripts/deck_edit.py` (slides are 1-based; shapes by name, `name#2` or id; writes need `-o OUT` and are all-or-nothing):
  - `inspect deck.pptx [--slide N]` shapes, text, fonts, boxes; `colors deck.pptx` colors in use.
  - `set-text`, `swap-image` (keeps box, name and alt), `replace-color --map OLD=NEW`, `apply patch.json` (several ops at once).
  - `rebrand deck.pptx -o out.pptx --from-brand A --to-brand B`: colors, fonts and logo of one brand to another. It warns loudly if the old logo stays; new fonts change text widths, so lint afterwards.
  - `diff a.pptx b.pptx` structural changes; `fix deck.pptx -o out.pptx` repairs overflow (grow the box, else shrink the font down to a floor) and off-slide boxes, re-measures, and prints a RESIDUAL list (exit 2) for what only a text/layout change can solve.
- After any edit: `deck_lint.py` and `deck_render.py`, as in the workflow.
- A full redesign of a foreign deck: extract its content (`python -m markitdown deck.pptx`), write an outline, rebuild with the brand.

## Delivering the file

The `terminal` usually runs in the server sandbox, which cannot see the vault. Build the deck under `/workspace` (`-o /workspace/deck.pptx`; copy any vault images/logos first with `workspace_transfer` `direction: "to_workspace"`), then deliver it with `workspace_transfer` (`direction: "to_vault"`, `workspace_path: "/workspace/deck.pptx"`, `vault_path: "<folder>/deck.pptx"`) and cite the returned `link` to the user. Check `executed_on` in the `terminal` result: if it shows the user's own computer (satellite), the file is already on their disk and no transfer is needed. Never build bridges with `http_call` or poll for files that no tool will create.

## Troubleshooting
- `brand-kit indisponível`: the sibling skill `brand-kit` is missing; reinstall bundled skills.
- Lint says "fontes aproximadas": the brand font is not installed here, so measurements are estimates; keep extra margin and tell the user.
- `soffice` hangs or fails: `soffice --version` must print a version; if the Homebrew shim is dangling, `brew reinstall --cask libreoffice`.
- Render differs from PowerPoint: LibreOffice wraps text slightly differently; the lint already leaves a margin, but never rely on exact fit.

Third-party notices: `THIRD_PARTY_NOTICES.md`.
