#!/usr/bin/env python3
"""Render .docx/.pptx/.xlsx/.pdf to PNG pages (+ contact sheet) so the agent can LOOK at the result.

Pipeline: soffice --headless -> PDF -> pdftoppm -> PNG. For .xlsx also recalculates in LibreOffice
and reports formula errors (#REF!, #DIV/0!, ...). Needs: soffice, pdftoppm. Pillow/openpyxl optional.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ERRORS = ("#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NULL!", "#NUM!")


def need(tool: str, hint: str, probe: str = "--version") -> str:
    p = shutil.which(tool)
    # a broken Homebrew shim passes `which` but fails to run: probe it for real
    ok = bool(p)
    if p:
        try:
            ok = subprocess.run([p, probe], capture_output=True, timeout=60).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
    if not ok:
        sys.exit(f"missing or broken: {tool} -- install with: {hint}")
    return p


def to_pdf(src: Path, out: Path) -> Path:
    if src.suffix.lower() == ".pdf":
        return src
    soffice = need("soffice", "brew install --cask libreoffice (macOS) | apt-get install libreoffice")
    with tempfile.TemporaryDirectory() as prof:  # private profile: no lock clash with a running LibreOffice
        r = subprocess.run(
            [soffice, f"-env:UserInstallation=file://{prof}", "--headless", "--convert-to", "pdf",
             "--outdir", str(out), str(src)],
            capture_output=True, text=True, timeout=180)
    pdf = out / (src.stem + ".pdf")
    if r.returncode != 0 or not pdf.is_file():
        sys.exit(f"soffice conversion failed: {r.stderr.strip() or r.stdout.strip()}")
    return pdf


def to_png(pdf: Path, out: Path, dpi: int) -> list[Path]:
    ppm = need("pdftoppm", "brew install poppler (macOS) | apt-get install poppler-utils", "-v")
    subprocess.run([ppm, "-r", str(dpi), "-png", str(pdf), str(out / "page")], check=True, timeout=180)
    return sorted(out.glob("page-*.png"))


def contact_sheet(pages: list[Path], out: Path, cols: int) -> Path | None:
    try:
        from PIL import Image
    except ImportError:
        return None
    thumbs = []
    for p in pages:
        im = Image.open(p).convert("RGB")
        im.thumbnail((420, 420))
        thumbs.append(im)
    w = max(t.width for t in thumbs)
    h = max(t.height for t in thumbs)
    rows = (len(thumbs) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (w + 12) + 12, rows * (h + 12) + 12), (225, 228, 232))
    for i, t in enumerate(thumbs):
        sheet.paste(t, (12 + (i % cols) * (w + 12), 12 + (i // cols) * (h + 12)))
    dest = out / "contact-sheet.png"
    sheet.save(dest)
    return dest


def xlsx_errors(src: Path, tmp: Path) -> list[str]:
    """Recalculate through LibreOffice, then scan every cell for error values."""
    try:
        import openpyxl
    except ImportError:
        return ["(openpyxl not installed: formula error scan skipped)"]
    soffice = need("soffice", "brew install --cask libreoffice")
    with tempfile.TemporaryDirectory() as prof:
        subprocess.run([soffice, f"-env:UserInstallation=file://{prof}", "--headless", "--convert-to", "xlsx",
                        "--outdir", str(tmp), str(src)], capture_output=True, timeout=180)
    recalced = tmp / src.name
    if not recalced.is_file():
        return ["(recalculation failed: could not scan for formula errors)"]
    found = []
    wb = openpyxl.load_workbook(recalced, data_only=True)
    for ws in wb:
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.strip() in ERRORS:
                    found.append(f"{ws.title}!{c.coordinate}: {c.value}")
    return found


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("-o", "--outdir", help="default: <file>.render/ next to the file")
    ap.add_argument("--dpi", type=int, default=80, help="80 is enough to judge layout; use 150 to read small text")
    ap.add_argument("--cols", type=int, default=4)
    a = ap.parse_args()

    src = Path(a.file).resolve()
    if not src.is_file():
        sys.exit(f"not found: {src}")
    out = Path(a.outdir) if a.outdir else src.with_name(src.name + ".render")
    out.mkdir(parents=True, exist_ok=True)
    for old in [*out.glob("page-*.png"), out / "contact-sheet.png"]:  # stale renders only
        old.unlink(missing_ok=True)

    pdf = to_pdf(src, out)
    pages = to_png(pdf, out, a.dpi)
    print(f"source : {src}")
    print(f"pdf    : {pdf}")
    print(f"pages  : {len(pages)}")
    for p in pages:
        print(f"  {p}")
    if len(pages) > 1:
        sheet = contact_sheet(pages, out, a.cols)
        if sheet:
            print(f"overview (look at this first): {sheet}")
    if src.suffix.lower() in (".xlsx", ".xlsm"):
        errs = xlsx_errors(src, out)
        print("formula errors:", "none" if not errs else "")
        for e in errs:
            print("  ", e)
        if errs and not errs[0].startswith("("):
            sys.exit(2)


if __name__ == "__main__":
    main()
