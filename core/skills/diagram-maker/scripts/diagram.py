#!/usr/bin/env python3
"""Render Graphviz (.dot/.gv) and Mermaid (.mmd) diagrams to PNG/SVG/PDF with the active brand. Stdlib only.

  diagram.py render flow.mmd -o flow.png            # engine from extension (.mmd -> mermaid, .dot/.gv -> graphviz)
  diagram.py render arch.dot -o arch.svg --brand acme
  diagram.py check                                  # which engines/browser are usable

Graphviz: brand defaults (fonts, node/edge style) are injected at the top of the graph; your own
`node [...]` / attributes later in the file override them. Color tokens @primary @secondary @accent
@surface @text @muted @success @warning @danger @chart1..@chartN are replaced with brand hex values.
Mermaid: the brand is applied through theme variables (base theme); no styling needed in the source.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path


def _brand_module():
    here = Path(__file__).resolve()
    for cand in (here.parents[2] / "brand-kit" / "scripts" / "brand.py",
                 Path.home() / ".nexus-platform" / "skills" / "brand-kit" / "scripts" / "brand.py"):
        if cand.is_file():
            spec = importlib.util.spec_from_file_location("nexus_brand", cand)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    sys.exit("brand-kit skill not found (expected next to diagram-maker or in ~/.nexus-platform/skills)")


PATHS = ["/opt/homebrew/bin", "/usr/local/bin"]


def which(tool: str) -> str | None:
    return shutil.which(tool, path=os.pathsep.join([*PATHS, os.environ.get("PATH", "")]))


def find_chrome() -> str | None:
    for c in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              "/Applications/Chromium.app/Contents/MacOS/Chromium",
              "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"):
        if Path(c).is_file():
            return c
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        p = which(name)
        if p:
            return p
    return None


def on_color(brand_mod, bg: str, text: str) -> str:
    """Readable text color on a filled background: white if it contrasts, else the brand text color."""
    return "#FFFFFF" if brand_mod.contrast("#FFFFFF", bg) >= 4.5 else text


def png_size(p: Path) -> tuple[int, int] | None:
    with p.open("rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", head[16:24])

# ───────────────────────────── graphviz ─────────────────────────────

def tokens_for(b: dict) -> dict[str, str]:
    t = dict(b["colors"])
    for i, c in enumerate(b.get("chart_palette", []), 1):
        t[f"chart{i}"] = c
    return t


def dot_prepare(src: str, b: dict, bg: str) -> str:
    c, f = b["colors"], b["fonts"]
    font = f["body"]
    toks = tokens_for(b)
    # replace "@name" (quoted) and bare @name with a quoted hex
    def sub(m):
        name = m.group(1)
        return f'"{toks[name]}"' if name in toks else m.group(0)
    src = re.sub(r'"@([a-z0-9]+)"', sub, src)
    src = re.sub(r"(?<![\w\"])@([a-z0-9]+)\b", sub, src)
    if "{" not in src:
        sys.exit("not a DOT graph: no '{' found")
    defaults = f'''
  graph [fontname="{font}", bgcolor="{bg}", pad=0.4, nodesep=0.55, ranksep=0.7, fontcolor="{c['text']}"];
  node  [shape=box, style="rounded,filled", fillcolor="{c['surface']}", color="{c['primary']}", penwidth=1.4,
         fontname="{font}", fontsize=12, fontcolor="{c['text']}", margin="0.28,0.16"];
  edge  [color="{c['muted']}", penwidth=1.2, fontname="{font}", fontsize=10, fontcolor="{c['muted']}", arrowsize=0.8];
'''
    i = src.index("{")
    return src[: i + 1] + defaults + src[i + 1:]


def render_graphviz(src_path: Path, out: Path, b: dict, transparent: bool, dpi: int) -> None:
    dot = which("dot") or sys.exit("missing: dot -- install with: brew install graphviz | apt-get install graphviz")
    bg = "transparent" if transparent else b["colors"]["background"]
    text = dot_prepare(src_path.read_text("utf-8"), b, bg)
    fmt = out.suffix.lstrip(".").lower()
    args = [dot, f"-T{fmt}"] + ([f"-Gdpi={dpi}"] if fmt == "png" else []) + ["-o", str(out)]
    r = subprocess.run(args, input=text, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        sys.exit(f"graphviz error:\n{r.stderr.strip()}")

# ───────────────────────────── mermaid ─────────────────────────────

def mermaid_config(b: dict, bm) -> dict:
    c, f = b["colors"], b["fonts"]
    pal = b.get("chart_palette", [c["primary"], c["secondary"], c["accent"]])
    v = {
        "fontFamily": f'"{f["body"]}", Arial, sans-serif',
        "background": c["background"],
        "primaryColor": c["surface"], "primaryTextColor": c["text"], "primaryBorderColor": c["primary"],
        "secondaryColor": c["surface"], "secondaryTextColor": c["text"], "secondaryBorderColor": c["secondary"],
        "tertiaryColor": c["background"], "tertiaryTextColor": c["text"], "tertiaryBorderColor": c["muted"],
        "lineColor": c["muted"], "textColor": c["text"], "edgeLabelBackground": c["background"],
        "noteBkgColor": c["surface"], "noteTextColor": c["text"], "noteBorderColor": c["secondary"],
        "actorBkg": c["primary"], "actorTextColor": on_color(bm, c["primary"], c["text"]), "actorBorder": c["primary"],
        "actorLineColor": c["muted"], "signalColor": c["text"], "signalTextColor": c["text"],
        "labelBoxBkgColor": c["surface"], "labelBoxBorderColor": c["primary"], "labelTextColor": c["text"],
        "loopTextColor": c["text"], "activationBkgColor": c["surface"], "activationBorderColor": c["secondary"],
        "sequenceNumberColor": on_color(bm, c["primary"], c["text"]),
        "taskBkgColor": c["secondary"], "taskTextColor": on_color(bm, c["secondary"], c["text"]),
        "taskBorderColor": c["secondary"], "activeTaskBkgColor": c["accent"], "activeTaskBorderColor": c["accent"],
        "doneTaskBkgColor": c["muted"], "doneTaskBorderColor": c["muted"], "critBkgColor": c["danger"],
        "critBorderColor": c["danger"], "gridColor": "#D0D5DD", "todayLineColor": c["accent"],
        "sectionBkgColor": c["surface"], "altSectionBkgColor": c["background"], "titleColor": c["primary"],
        "pieTitleTextColor": c["primary"], "pieSectionTextColor": "#FFFFFF", "pieStrokeColor": c["background"],
        "pieOuterStrokeColor": c["background"],
    }
    for i, col in enumerate(pal[:12], 1):
        v[f"pie{i}"] = col
    for i, col in enumerate((pal * 3)[:12]):
        v[f"cScale{i}"] = col
        v[f"cScaleLabel{i}"] = on_color(bm, col, c["text"])
    return {"theme": "base", "themeVariables": v, "flowchart": {"curve": "basis", "htmlLabels": True, "padding": 14},
            "sequence": {"mirrorActors": False}}


def render_mermaid(src_path: Path, out: Path, b: dict, bm, transparent: bool, scale: float) -> None:
    mmdc = which("mmdc") or sys.exit("missing: mmdc -- install with: npm install -g @mermaid-js/mermaid-cli (needs Chrome)")
    chrome = find_chrome()
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        (td / "cfg.json").write_text(json.dumps(mermaid_config(b, bm)), "utf-8")
        pup = {"args": ["--no-sandbox"] if hasattr(os, "geteuid") and os.geteuid() == 0 else []}
        if chrome:
            pup["executablePath"] = chrome
        (td / "pup.json").write_text(json.dumps(pup), "utf-8")
        args = [mmdc, "-i", str(src_path), "-o", str(out), "-c", str(td / "cfg.json"), "-p", str(td / "pup.json"),
                "-b", "transparent" if transparent else b["colors"]["background"], "-q"]
        if out.suffix.lower() == ".png":
            args += ["-s", str(scale)]
        env = {**os.environ, "PATH": os.pathsep.join([*PATHS, os.environ.get("PATH", "")]), "PUPPETEER_SKIP_DOWNLOAD": "true"}
        r = subprocess.run(args, capture_output=True, text=True, timeout=180, env=env)
    if r.returncode != 0 or not out.is_file():
        sys.exit(f"mermaid error:\n{(r.stderr or r.stdout).strip()[:2000]}")

# ───────────────────────────── cli ─────────────────────────────

def detect_engine(p: Path, forced: str) -> str:
    if forced != "auto":
        return forced
    ext = p.suffix.lower()
    if ext in (".dot", ".gv"):
        return "graphviz"
    if ext in (".mmd", ".mermaid"):
        return "mermaid"
    head = p.read_text("utf-8")[:400].lstrip()
    return "graphviz" if re.match(r"(strict\s+)?(di)?graph\b", head) else "mermaid"


def cmd_render(a) -> None:
    src = Path(a.source)
    if not src.is_file():
        sys.exit(f"not found: {src}")
    out = Path(a.out)
    if out.suffix.lower() not in (".png", ".svg", ".pdf"):
        sys.exit("output must end in .png, .svg or .pdf")
    out.parent.mkdir(parents=True, exist_ok=True)
    bm = _brand_module()
    b, source = bm.resolve(a.brand)
    engine = detect_engine(src, a.engine)
    if engine == "graphviz":
        render_graphviz(src, out, b, a.transparent, a.dpi)
    else:
        render_mermaid(src, out, b, bm, a.transparent, a.scale)
    print(f"engine : {engine}\nbrand  : {source}\noutput : {out.resolve()}")
    if out.suffix.lower() == ".png":
        wh = png_size(out)
        if wh:
            print(f"size   : {wh[0]}x{wh[1]} px" + ("  (small: raise --scale/--dpi)" if wh[0] < 900 else ""))


def cmd_check(_a) -> None:
    dot, mmdc, chrome = which("dot"), which("mmdc"), find_chrome()
    print(f"graphviz (dot): {dot or 'MISSING  -> brew install graphviz'}")
    print(f"mermaid  (mmdc): {mmdc or 'MISSING  -> PUPPETEER_SKIP_DOWNLOAD=true npm install -g @mermaid-js/mermaid-cli'}")
    print(f"chrome for mermaid: {chrome or 'MISSING  -> brew install --cask google-chrome'}")
    sys.exit(0 if dot and mmdc and chrome else 1)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render")
    r.add_argument("source")
    r.add_argument("-o", "--out", required=True)
    r.add_argument("--engine", choices=["auto", "graphviz", "mermaid"], default="auto")
    r.add_argument("--brand")
    r.add_argument("--transparent", action="store_true", help="transparent background (png/svg)")
    r.add_argument("--scale", type=float, default=3, help="mermaid png scale (default 3)")
    r.add_argument("--dpi", type=int, default=200, help="graphviz png dpi (default 200)")
    r.set_defaults(fn=cmd_render)
    sub.add_parser("check").set_defaults(fn=cmd_check)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
