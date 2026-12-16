---
name: diagram-maker
description: Create professional, branded diagrams as PNG/SVG/PDF — flowcharts, sequence diagrams, architecture/network graphs, org charts, ER diagrams, state machines, Gantt and timelines — to embed in Word, PowerPoint, PDF or the chat. Use whenever the user asks for a diagram, fluxograma, organograma, arquitetura, "desenhe o fluxo". Applies the active brand automatically.
type: procedure
role: design
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

# diagram-maker

You write the diagram as text; the script renders it with brand colors and fonts. Two engines:

| Use | Engine | Source file |
|---|---|---|
| Flowcharts, sequence, state, ER, Gantt, timeline, mindmap, pie, git graph | **Mermaid** | `.mmd` |
| Architecture, networks, dependency graphs, org charts, anything needing precise layout control (clusters, ranks, record shapes) | **Graphviz** | `.dot` |

Default to Mermaid for process/time diagrams and Graphviz for structure/topology.

## Prerequisites (run first)

```bash
command -v dot >/dev/null || { echo "missing: graphviz -- install with: brew install graphviz (macOS) | apt-get install graphviz (Debian/Ubuntu)"; exit 1; }
command -v mmdc >/dev/null || { echo "missing: mmdc -- install with: PUPPETEER_SKIP_DOWNLOAD=true npm install -g @mermaid-js/mermaid-cli (needs Google Chrome/Chromium)"; exit 1; }
```
Only the engine you use is needed. `diagram.py check` reports all three (dot, mmdc, Chrome).

## Procedure

1. **Brand**: `brand-kit` skill (`brand.py show`); client named but no profile → ask first.
2. **Write the source** to a scratch file under `/workspace`. Keep it readable: ≤ ~15 nodes per diagram (split otherwise), labels short (≤ 4 words per line), one idea per diagram.
3. **Render** (stdlib script, run with `python3 -I`):
   ```bash
   python3 -I ~/.nexus-platform/skills/diagram-maker/scripts/diagram.py render /workspace/flow.mmd -o /workspace/flow.png
   python3 -I ~/.nexus-platform/skills/diagram-maker/scripts/diagram.py render /workspace/arch.dot -o /workspace/arch.svg --brand acme
   ```
   Format by extension: `.png` for docx/pptx/xlsx (SVG is not embedded reliably), `.svg` for web/HTML, `.pdf` for print. `--transparent` for slides with colored backgrounds. `--scale 3` (Mermaid) / `--dpi 200` (Graphviz) control PNG resolution; the script warns when the image is small.
4. **Look at the PNG** (for SVG/PDF render a PNG copy to check): check clipped labels, overlapping edges, unreadable density. Fix the source and re-render. A diagram you did not look at is not done.
5. Deliver (see below) when the diagram is the deliverable; for diagrams embedded in a docx/pptx the document skill carries them.
6. Embed: in `docx-design` Markdown as `![legenda](flow.png)`; in `rich-pptx-design` as `image{path,alt}` on a `bullets` slide (wide diagrams go below the text) or a `split` slide; in `xlsx-design` skip (use native charts).

## Delivering the file

The `terminal` usually runs in the server sandbox, which cannot see the vault. Build the diagram file under `/workspace`, then deliver it with `workspace_transfer` (`direction: "to_vault"`, `workspace_path: "/workspace/<file>"`, `vault_path: "<folder>/<file>"`) and cite the returned `link` to the user. Check `executed_on` in the `terminal` result: if it shows the user's own computer (satellite), the file is already on their disk and no transfer is needed. Never build bridges with `http_call` or poll for files that no tool will create.

## Mermaid tips
- Direction: `flowchart LR` for processes that read left→right (fits slides/pages better), `TD` for hierarchies.
- Quote labels with special characters: `A["Pedido (novo)"]`.
- Do **not** add `style`/`classDef` colors by hand — the brand theme handles it. Use `classDef` only to highlight one or two key nodes.
- Sequence: `participant X as Nome longo`; Gantt: always set `dateFormat YYYY-MM-DD`.

## Graphviz tips
- Brand defaults (rounded filled boxes, fonts, edge style) are injected at the top; anything you set later overrides them.
- Brand color tokens work anywhere a color goes: `@primary @secondary @accent @surface @text @muted @success @warning @danger @chart1..@chartN`, e.g. `node [fillcolor=@primary, fontcolor=white]` or `color="@accent"`.
- Use `rankdir=LR` for wide pages; `subgraph cluster_x { label="..."; style=rounded; }` for groups; `shape=cylinder` for databases; `splines=ortho` only if no edge labels.
- Highlight with at most 1–2 accent nodes; the rest stays neutral.

## Constraints
- Mermaid renders through headless Chrome (system Chrome is auto-detected; no extra Chromium download). First render may take several seconds.
- Fonts missing on this machine are substituted in the PNG; SVG/PDF keep the font name.
- Do not put secrets or client-confidential data in labels of diagrams that will be shared.
