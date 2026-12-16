#!/usr/bin/env python3
"""deck_render.py — renderiza o .pptx em PNG para o agente OLHAR (reusa doc-verify/render_check.py).

  python deck_render.py deck.pptx [-o pasta]                       # páginas + contact-sheet.png
  python deck_render.py deck.pptx --slide 3 --crop 0,0.4,0.6,1     # zoom: recorte (frações x0,y0,x1,y1) a 200 dpi

Precisa de soffice e pdftoppm (ver core/system-deps.toml). O recorte serve para conferir detalhe
(quebra de linha, alinhamento, rótulo de gráfico) que a miniatura esconde.
"""
import argparse
import subprocess
import sys
from pathlib import Path

RENDER = Path(__file__).resolve().parents[2] / "doc-verify" / "scripts" / "render_check.py"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("-o", "--outdir", default=None)
    ap.add_argument("--slide", type=int, help="nº do slide (1-based) para recortar")
    ap.add_argument("--crop", default="0,0,1,1", help="x0,y0,x1,y1 em frações do slide")
    a = ap.parse_args()
    out = Path(a.outdir or (Path(a.file).with_suffix("").name + "-render"))
    dpi = "200" if a.slide else "80"
    r = subprocess.run([sys.executable, "-I", str(RENDER), a.file, "-o", str(out), "--dpi", dpi], text=True, capture_output=True)
    sys.stdout.write(r.stdout)
    sys.stderr.write(r.stderr)
    if r.returncode:
        sys.exit(r.returncode)
    if a.slide:
        from PIL import Image
        pages = sorted(out.glob("page-*.png"), key=lambda p: int(p.stem.split("-")[1]))
        if not 1 <= a.slide <= len(pages):
            sys.exit(f"slide {a.slide} fora do intervalo 1..{len(pages)}")
        im = Image.open(pages[a.slide - 1])
        x0, y0, x1, y1 = (float(v) for v in a.crop.split(","))
        W, H = im.size
        crop = im.crop((int(x0 * W), int(y0 * H), int(x1 * W), int(y1 * H)))
        dest = out / f"zoom-slide-{a.slide}.png"
        crop.save(dest)
        print(f"zoom: {dest} ({crop.size[0]}x{crop.size[1]})")


if __name__ == "__main__":
    main()
