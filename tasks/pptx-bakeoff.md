# PPTX bake-off (phase 0)

Scope: 3 briefings in pt-BR (executive, data, technical), fictional brand "acme".
Candidates: **A** = current skill (hand-written pptxgenjs, executive deck only), **B** = siril9/presentation-skill default,
**C** = siril9 with the acme brand preset, **D** = hands-on-deck (lint) over A, B and C.
SHAs: siril9 `efd899c`, hands-on-deck `a24b996`. Everything ran in the scratchpad; nothing changed in the repo.
Files: `/private/tmp/claude-501/s/291734895852/scratchpad/bakeoff/work/{A,B,C}/`.

## Objective results (executive deck, 7 slides)
| Metric | A (by hand) | B (siril9) | C (siril9+brand) |
|---|---|---|---|
| Native chart / table | 1 / 1 | 1 / 1 | 1 / 1 |
| Filler text boxes ("Key readout", "TABLE INDEX", "Detail 1:") | **0** | 8 | 8 |
| hands-on-deck findings | 3 | 31 | 29 |
| Minimum / median font | 9 / 15 pt | 9 / 16 pt | 9 / 16 pt |
| Identical rebuild (XML hash) | yes | not tested | not tested |
| Brand logo in the deck | no | no | **no** |
| Brand colors and font | yes | no | yes |

Data and tech: only B and C (A was not built). Data: 2 charts + 1 table; tech: 0 charts + 1 table; 8 and 8 lint findings.

## What we saw
1. **The engine is not the differentiator; taste and QA are.** Deck A, written with care in ~100 lines of pptxgenjs,
   looked better than B and C: no invented text, clean cards and table.
   Honest caveat: I wrote it with full attention and with the brand at hand. What the current SKILL produces today, without
   QA tools and with instructions like "bold aesthetic", is a different story. That is what needs fixing.
2. **siril9**: a good token system and slide roles, but (a) it injects filler text into every
   chart/table/decision slide and its own QA does not catch it; (b) it rejects pt-BR numbers ("R$ 14,1 mi", "1,7%") in preflight;
   (c) switching brands requires editing 3 records (`design_tokens`, `preflight`, JS presets) and there is no logo;
   (d) a monolithic 462 KB renderer, a 95 MB repo. Copy the **concepts**, not the code.
3. **hands-on-deck**: the geometry is reliable (it found what is really there) and `fix`/`diff`/`inspect` are worth it, but
   it is noisy: 21 of B's 31 findings are the decorative rail that bleeds off the slide on purpose.
   It has no semantic checks at all.
4. **No tool caught** what is visible to the naked eye: filler text, "R$ 14,1 mi" wrapping onto a second line in A's card,
   and ~45% of the slide empty. Our lint needs those three rules.

## Decision: what to take
| Source | Take |
|---|---|
| Deck A (approach) | Own layouts in pptxgenjs, reading tokens from the `brand-kit`; logo on the master. This is the visual foundation. |
| siril9 | Declarative outline (JSON) with slide **roles**; tokens/type scale; 24/13/11/7.5 pt limits; "fix the source and rebuild". |
| hands-on-deck | Geometry lint + near-alignment; `fix` with a legibility floor; `diff`; errors that teach. **With an exception** for decorative shapes (name prefix). |
| codex-ppt / ppt-master | 12 archetypes, title = conclusion, text budget, narrative before layout. |
| Ours, new | Semantic lint: filler/placeholder text, numbers that wrap, empty area > 40%, missing logo when the brand has one. pt-BR number support. |

## Plan changes
- Phase 1 now starts from deck A: turn that script into `build_deck.mjs` + layouts parameterized by the outline.
- Phase 1 gains the semantic rules above (they were not in the plan).
- Do not install or vendor siril9 or hands-on-deck (confirmed).

## Not verified
- Deck A only on the executive briefing; rebuild of B/C; rendering in real PowerPoint (LibreOffice only).

## Phase 1 — delivered (approved on 2026-12-15)
`core/skills/rich-pptx-design/`: `build_deck.mjs` (outline + brand → pptx, masters with logo/footer/number, 9 layouts,
validation with errors that teach, deterministic build), `deck_lint.py` (geometry + semantics, measures with the brand font),
`deck_render.py` (render + zoom), `schema/outline.schema.json`, `references/example-outline.json`, new SKILL.md (~1.6k tokens),
`THIRD_PARTY_NOTICES.md`. Tests: `core/tests/test_pptx_lint.py` (14), `test_pptx_builder.py` (6).

The 3 bake-off briefings rebuilt with the new builder (acme brand): exec, data and tech, all with 0 errors and 0 warnings
in the lint, no filler text, logo on the master, `diagram-maker` diagram embedded with alt text.
Defects that the lint or visual review found in the builder itself and that were fixed: card title wrapping onto
2 lines, table with a margin in the wrong unit, distorted diagram, KPIs with different sizes, overlapping labels in a line chart.

Known limits: average text width is a heuristic in the builder (the lint checks for real); brands without Georgia/Calibri installed
fall back to approximate measurement (flagged in the lint); PNG/JPEG only; phase 2 (more archetypes, taste.md/narrative.md) and 3 (edit/rebrand) pending.

## Phase 2 — delivered
15 layouts (new: agenda, big_stat, process, quote, split, closing), `references/{layouts,narrative,taste}.md`,
`example-outline-pitch.json` + example image, updated schema. The lint found 4 defects of mine in the new layouts
(`cover` image with swapped dimensions, split title font, covered footer, overlapping quotes), all fixed.

## Phase 3 — delivered
`scripts/deck_edit.py`: inspect, colors, set-text, swap-image, replace-color, rebrand (colors, fonts, logo; warns if the old logo
remains), apply (all or nothing), diff, fix (grows the box, otherwise shrinks the font down to the floor; re-measures; RESIDUE and exit 2 for what cannot be fixed).
Tests: `core/tests/test_pptx_edit.py` (9). Verified visually: rebrand acme -> cliente2 (colors, fonts and chart swapped).

## Phase 4 — integration
System dependencies were already in the manifest (node, pptxgenjs, soffice, pdftoppm); `python-pptx` comes from the skill's requirements.txt.
The SKILL.md prerequisites use `soffice --version` (it runs the binary, catching the broken shim). diagram-maker points to the new flow.
Related suite: 99 tests passing (with python-pptx, Pillow, python-docx, openpyxl).
