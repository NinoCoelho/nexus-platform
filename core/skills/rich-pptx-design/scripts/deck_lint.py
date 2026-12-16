#!/usr/bin/env python3
"""deck_lint.py — linter de .pptx (geometria + semântica). Mede o texto com a fonte real da marca.

  python deck_lint.py deck.pptx [--brand NOME] [--json] [--strict]

Saída: achados por slide com regra, severidade (error|warn), forma, detalhe e correção sugerida.
Exit 0 = sem erros; 2 = há erros (ou avisos com --strict). Corrija o OUTLINE e refaça o build;
não remende o .pptx. Formas cujo nome começa com "decor:" são decoração: nunca geram achados.

Convenção de papéis (nome da forma, definido pelo build_deck.mjs): title, body, caption, footer,
kpi-value, kpi-label, kpi-delta, card-title, claim, takeaway, takeaway-title, subtitle, kicker.
Formas sem papel (decks editados à mão) são tratadas como corpo de texto.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.oxml.ns import qn
from pptx.util import Emu

EMU = 914400.0
CT, CB = 1.6, 4.95  # área de conteúdo (igual ao build_deck.mjs)
FILLER = re.compile(
    r"lorem|ipsum|key readout|table index|click to add|clique para|\bTBD\b|\bXXX\b|\bTODO\b|texto aqui|título aqui|"
    r"\bDetail \d\b|\[\s*(inserir|insert)[^\]]*\]|\b\d+ rows?\b", re.I)
MIN_PT = {"title": 24, "claim": 18, "kpi-value": 22, "kpi-label": 12, "kpi-delta": 11, "caption": 9, "footer": 7.5,
          "card-title": 14, "takeaway-title": 16, "takeaway": 12, "subtitle": 14, "kicker": 14, "body": 11}
LARGE_ROLES = {"title", "claim", "kpi-value", "card-title", "takeaway-title", "kicker"}
TEXT_BUDGET = 700  # caracteres por slide (fora tabelas/gráficos)

# ---------------------------------------------------------------- fontes
_ALIASES = {"calibri": ["carlito"], "arial": ["arimo", "liberationsans", "arial"], "georgia": ["gelasio", "georgia"],
            "consolas": ["inconsolata", "consolas"], "cambria": ["caladea"], "timesnewroman": ["liberationserif", "tinos"],
            "helvetica": ["arimo", "liberationsans"], "couriernew": ["cousine", "liberationmono"]}
_DIRS = [Path.home() / ".nexus-platform/fonts", Path("/System/Library/Fonts"), Path("/System/Library/Fonts/Supplemental"),
         Path("/Library/Fonts"), Path.home() / "Library/Fonts", Path("/usr/share/fonts"), Path("/usr/local/share/fonts"),
         Path("/Applications/LibreOffice.app/Contents/Resources/fonts/truetype"), Path("C:/Windows/Fonts")]
_font_files: list[Path] | None = None
_font_cache: dict = {}
_approx: set[str] = set()


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _index() -> list[Path]:
    global _font_files
    if _font_files is None:
        _font_files = []
        for d in _DIRS:
            if d.is_dir():
                for f in d.rglob("*"):
                    if f.suffix.lower() in (".ttf", ".otf", ".ttc"):
                        _font_files.append(f)
    return _font_files


def find_font(family: str, bold: bool):
    from PIL import ImageFont
    key = (family, bold)
    if key in _font_cache:
        return _font_cache[key]
    found = None
    for name in [_norm(family)] + _ALIASES.get(_norm(family), []):
        cands = [f for f in _index() if _norm(f.stem).startswith(name)]
        if not cands:
            continue
        want = (lambda f: "bold" in f.stem.lower() and "italic" not in f.stem.lower() and "oblique" not in f.stem.lower()) if bold \
            else (lambda f: not re.search(r"bold|italic|oblique|black|light|semi|medium|thin", f.stem.lower()))
        pick = [f for f in cands if want(f)] or cands
        found = pick[0]
        break
    font = None
    if found:
        try:
            font = ImageFont.truetype(str(found), 200)
        except Exception:
            font = None
    if font is None:
        _approx.add(family)
    _font_cache[key] = font
    return font


def text_width_in(text: str, family: str, bold: bool, pt: float) -> float:
    font = find_font(family, bold)
    if font is not None:
        try:
            return font.getlength(text) / 200.0 * pt / 72
        except Exception:  # glifo/char de controle que a fonte não resolve
            pass
    return len(text) * 0.52 * pt / 72  # aproximação (marcada em summary.approx_fonts)


def wrap_lines(text: str, family: str, bold: bool, pt: float, width: float) -> int:
    if not text:
        return 1
    lines, cur = 1, ""
    for word in text.split(" "):
        trial = (cur + " " + word).strip()
        if cur and text_width_in(trial, family, bold, pt) > width:
            lines += 1
            cur = word
        else:
            cur = trial
    return lines


# ---------------------------------------------------------------- modelo de forma
def _role(sh) -> str:
    n = sh.name or ""
    if n.startswith("decor"):
        return "decor"
    m = re.match(r"[a-z\-]+", n)
    return m.group(0) if m and m.group(0) in MIN_PT | {"chart": 1, "table": 1, "image": 1} else "other"


def _box(sh):
    return (sh.left / EMU, sh.top / EMU, (sh.left + sh.width) / EMU, (sh.top + sh.height) / EMU)


def _is_bulleted(p) -> bool:
    pPr = p._p.pPr
    return pPr is not None and any(pPr.find(qn(t)) is not None for t in ("a:buChar", "a:buAutoNum"))


def _runs_font(p, default_family):
    for r in p.runs:
        sz = r.font.size.pt if r.font.size else None
        return (r.font.name or default_family, bool(r.font.bold), sz)
    return (default_family, False, None)


def measure(sh, default_family="Calibri"):
    """Altura necessária (pol), largura da linha mais larga e nº de linhas do texto da forma."""
    tf = sh.text_frame
    ml, mr = (tf.margin_left or 0) / EMU, (tf.margin_right or 0) / EMU
    mt, mb = (tf.margin_top or 0) / EMU, (tf.margin_bottom or 0) / EMU
    width = sh.width / EMU - ml - mr
    need, widest, nlines = mt + mb, 0.0, 0
    for p in tf.paragraphs:
        fam, bold, pt = _runs_font(p, default_family)
        pt = pt or 18.0
        txt = p.text  # quebras de linha forçadas (<a:br>) aparecem como \v
        w = width - (0.22 if _is_bulleted(p) else 0)
        segs = txt.split("\v")
        n = sum(wrap_lines(sg, fam, bold, pt, max(w, 0.1)) for sg in segs) if tf.word_wrap is not False else len(segs)
        widest = max([widest] + [text_width_in(sg, fam, bold, pt) for sg in segs])
        after = (p.space_after.pt if p.space_after is not None else 0) / 72
        need += n * pt * 1.2 / 72 + after
        nlines += n
    return need, widest, nlines


def eff_box(sh, default_family="Calibri"):
    """Caixa efetiva do texto: largura da forma, altura = texto medido ancorado como no PowerPoint."""
    x0, y0, x1, y1 = _box(sh)
    if not (sh.has_text_frame and sh.text_frame.text.strip()):
        return x0, y0, x1, y1
    need, _, _ = measure(sh, default_family)
    ext = min(need, y1 - y0)
    anchor = sh.text_frame.vertical_anchor
    if anchor == 3:      # MSO_ANCHOR.MIDDLE
        y0 = y0 + (y1 - y0 - ext) / 2
    elif anchor == 4:    # MSO_ANCHOR.BOTTOM
        y0 = y1 - ext
    return x0, y0, x1, y0 + ext


def _rgb(font_or_fill):
    try:
        if font_or_fill.type is not None and font_or_fill.rgb is not None:
            return str(font_or_fill.rgb)
    except Exception:
        pass
    return None


def _lum(hexv: str) -> float:
    def f(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (int(hexv[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def contrast(a: str, b: str) -> float:
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _bg_color(slide):
    for obj in (slide, slide.slide_layout, slide.slide_layout.slide_master):
        try:
            f = obj.background.fill
            if f.type == 1:  # solid
                return str(f.fore_color.rgb)
        except Exception:
            continue
    return "FFFFFF"


def _fill_under(slide, idx, shapes, cx, cy):
    """Cor de preenchimento sólido da forma mais alta (z-order) sob o ponto, anterior a idx."""
    for j in range(idx - 1, -1, -1):
        o = shapes[j]
        x0, y0, x1, y1 = _box(o)
        if x0 <= cx <= x1 and y0 <= cy <= y1:
            try:
                if o.fill.type == 1:
                    return str(o.fill.fore_color.rgb)
            except Exception:
                pass
    return None


# ---------------------------------------------------------------- lint
def lint(path: str, brand: dict | None = None) -> dict:
    prs = Presentation(path)
    SW, SH = prs.slide_width / EMU, prs.slide_height / EMU
    default_family = (brand or {}).get("fonts", {}).get("body", "Calibri")
    out, prev_layouts = [], []
    has_master_pic = any(sh.shape_type == MSO_SHAPE_TYPE.PICTURE
                         for lay in prs.slide_layouts for sh in lay.shapes) or \
        any(sh.shape_type == MSO_SHAPE_TYPE.PICTURE for sh in prs.slide_master.shapes)
    brand_logo = bool(brand and (brand.get("logo", {}).get("light_bg") or brand.get("logo", {}).get("dark_bg")))

    for si, slide in enumerate(prs.slides, 1):
        F: list[dict] = []

        def add(rule, sev, sh, detail, fix):
            F.append({"rule": rule, "severity": sev, "shape": getattr(sh, "name", None), "detail": detail, "fix": fix})

        shapes = list(slide.shapes)
        notes = slide.notes_slide.notes_text_frame.text if slide.has_notes_slide else ""
        m = re.match(r"layout:(\w+)", notes)
        layout = m.group(1) if m else None
        dark = layout in ("cover", "section", "closing")
        texts = []  # (shape, role, box)
        chars = 0

        for idx, sh in enumerate(shapes):
            role = _role(sh)
            if role == "decor":
                continue
            x0, y0, x1, y1 = _box(sh)
            tol = 0.02
            if x0 < -tol or y0 < -tol or x1 > SW + tol or y1 > SH + tol:
                visible = (sh.has_text_frame and sh.text_frame.text.strip()) or sh.shape_type in (MSO_SHAPE_TYPE.PICTURE,) \
                    or getattr(sh, "has_chart", False) or getattr(sh, "has_table", False)
                add("off_slide" if visible else "bleed", "error" if visible else "warn", sh,
                    f"caixa ({x0:.2f},{y0:.2f})-({x1:.2f},{y1:.2f}) sai do slide {SW:.2f}x{SH:.2f} pol" + ("" if visible else " (forma sem texto: sangria?)"),
                    "Reposicione/redimensione no outline ou troque o layout." if visible else "Se a sangria é proposital, nomeie a forma 'decor:...'.")
            if sh.shape_type == MSO_SHAPE_TYPE.PICTURE:
                descr = sh._element.xpath(".//p:cNvPr")[0].get("descr") or ""
                if not descr.strip() or re.search(r"\.(png|jpe?g|gif|svg|webp|bmp)$", descr.strip(), re.I):
                    add("image_alt_missing", "error", sh, "imagem sem texto alternativo útil" + (f" (alt = nome de arquivo '{descr}')" if descr.strip() else ""),
                        'Adicione "alt" descrevendo a imagem no outline.')
            if not sh.has_text_frame or not sh.text_frame.text.strip() or sh.is_placeholder \
                    or not any(r.text for p in sh.text_frame.paragraphs for r in p.runs):
                continue
            txt = sh.text_frame.text
            chars += len(txt) if role not in ("footer",) else 0
            texts.append((sh, role, eff_box(sh, default_family)))
            hit = FILLER.search(txt)
            if hit:
                add("placeholder_text", "error", sh, f'texto de enchimento: "{hit.group(0)}"', "Escreva o conteúdo real ou remova o elemento.")
            need, widest, nlines = measure(sh, default_family)
            h = sh.height / EMU
            nowrap = sh.text_frame.word_wrap is False
            if nowrap:
                if widest > sh.width / EMU + 0.02:
                    add("text_wider_than_box", "error", sh, f'"{txt[:30]}" mede {widest:.2f} pol; caixa tem {sh.width / EMU:.2f}',
                        "Encurte o valor (unidade vai no rótulo) ou use menos itens por linha.")
            elif need > h * 1.03 + 0.03:
                add("text_overflow", "error", sh, f"texto precisa de {need:.2f} pol; caixa tem {h:.2f} ({nlines} linhas)",
                    "Encurte o texto ou divida o slide; não reduza a fonte abaixo do mínimo.")
            if role == "kpi-value" and nlines > 1:
                add("number_wrap", "error", sh, f'valor "{txt}" quebra em {nlines} linhas', "Encurte o valor: unidade/escala vai no rótulo.")
            # fonte mínima
            sizes = [r.font.size.pt for p in sh.text_frame.paragraphs for r in p.runs if r.font.size]
            floor = MIN_PT["footer"] if (role == "other" and y0 > 5.1) else MIN_PT.get(role, 11)
            if sizes and min(sizes) < floor:
                add("min_font", "error", sh, f"fonte {min(sizes):g} pt abaixo do mínimo {floor:g} pt para '{role}'",
                    "Corte texto em vez de reduzir a fonte.")
            # contraste
            col = None
            for p in sh.text_frame.paragraphs:
                for r in p.runs:
                    col = _rgb(r.font.color) or col
            if col:
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                bg = _fill_under(slide, idx, shapes, cx, cy) or _bg_color(slide)
                ratio = contrast(col, bg)
                big = role in LARGE_ROLES or (sizes and min(sizes) >= 24)
                need_r = 3.0 if big else 4.5
                if ratio < need_r:
                    add("contrast", "error", sh, f"contraste {ratio:.1f}:1 ({col} sobre {bg}); mínimo {need_r}:1",
                        "Troque a cor do texto ou do fundo (brand-kit validate).")

        # texto × texto e texto sob imagem
        pics = [(sh, _box(sh)) for sh in shapes if sh.shape_type == MSO_SHAPE_TYPE.PICTURE]
        for i in range(len(texts)):
            for j in range(i + 1, len(texts)):
                a, b = texts[i][2], texts[j][2]
                ow, oh = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
                if ow > 0.05 and oh > 0.05:
                    add("text_overlap", "error", texts[i][0], f"sobrepõe '{texts[j][0].name}' ({ow:.2f}x{oh:.2f} pol)",
                        "Separe as caixas ou mude o layout.")
        for sh, role, bx in texts:
            for pic, pb in pics:
                ow, oh = min(bx[2], pb[2]) - max(bx[0], pb[0]), min(bx[3], pb[3]) - max(bx[1], pb[1])
                if ow > 0.05 and oh > 0.05:
                    add("text_under_picture", "error", sh, f"texto cobre/é coberto pela imagem '{pic.name}'", "Mova o texto para fora da imagem.")

        # quase-alinhamento (borda esquerda)
        lefts = [(round(b[0], 3), sh) for sh, role, b in texts if role not in ("footer",)]
        lefts += [(round(_box(sh)[0], 3), sh) for sh in shapes if _role(sh) in ("chart", "table", "image")]
        for x, sh in lefts:
            for cx in {round(v, 2) for v, _ in lefts}:
                members = sum(1 for v, _ in lefts if abs(v - cx) <= 0.01)
                d = abs(x - cx)
                if members >= 3 and 0.01 < d <= 0.15:
                    add("misaligned", "warn", sh, f"borda esquerda a {d:.2f} pol de um alinhamento compartilhado por {members} formas",
                        f"Alinhe a borda esquerda em x={cx:.2f}.")
                    break

        # densidade e área vazia
        if not dark and (layout or si > 1):
            if chars > TEXT_BUDGET:
                add("too_dense", "warn", None, f"{chars} caracteres de texto (orçamento {TEXT_BUDGET})", "Divida em dois slides; um slide, uma mensagem.")
            tops, bottoms = [], []
            for idx, sh in enumerate(shapes):
                role = _role(sh)
                n = sh.name or ""
                counts = role in ("chart", "table", "image") or n.startswith(("decor:card", "decor:kpi", "decor:claim", "decor:takeaway", "decor:chart", "decor:line"))
                if role in ("title", "footer", "caption") or not (counts or (sh.has_text_frame and sh.text_frame.text.strip())):
                    continue
                x0, y0, x1, y1 = eff_box(sh, default_family) if (sh.has_text_frame and not counts) else _box(sh)
                tops.append(y0)
                bottoms.append(y1)
            if bottoms:
                top, bot = max(min(tops), CT - 0.2), min(max(bottoms), CB + 0.3)
                cov = (bot - CT) / (CB - CT)
                if cov < 0.62:
                    add("empty_area", "warn", None, f"conteúdo ocupa {cov * 100:.0f}% da altura útil; parte inferior vazia",
                        "Use um layout que preencha (cards/kpis com takeaway) ou aumente a escala do conteúdo.")
        # repetição de layout
        prev_layouts.append(layout)
        if layout and layout not in ("cover", "section", "closing") and len(prev_layouts) >= 3 and len(set(prev_layouts[-3:])) == 1:
            add("repeated_layout", "warn", None, f"layout '{layout}' 3 vezes seguidas", "Varie o layout entre slides vizinhos.")
        if not dark and not any(role == "title" for _, role, _ in texts) and layout:
            add("title_missing", "error", None, "slide sem título", "Todo slide de conteúdo precisa de título-conclusão.")
        out.append({"slide": si, "layout": layout, "findings": F})

    summary = {"slides": len(out), "error": 0, "warn": 0}
    for s in out:
        for f in s["findings"]:
            summary[f["severity"]] += 1
    if brand_logo and not has_master_pic:
        summary["logo_missing"] = True
        out[0]["findings"].append({"rule": "logo_missing", "severity": "warn", "shape": None,
                                   "detail": "a marca tem logo, mas o deck não tem imagem no mestre", "fix": "Refaça o build com a marca (build_deck.mjs --brand)."})
        summary["warn"] += 1
    if _approx:
        summary["approx_fonts"] = sorted(_approx)
    return {"file": path, "summary": summary, "slides": out}


def _brand_tokens(name):
    script = Path(__file__).resolve().parents[2] / "brand-kit/scripts/brand.py"
    cmd = [sys.executable, "-I", str(script), "tokens"] + (["--brand", name] if name else [])
    try:
        return json.loads(subprocess.run(cmd, capture_output=True, text=True, check=True).stdout)
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--brand")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--strict", action="store_true", help="avisos também falham (exit 2)")
    a = ap.parse_args()
    res = lint(a.file, _brand_tokens(a.brand))
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        s = res["summary"]
        for sl in res["slides"]:
            for f in sl["findings"]:
                print(f"slide {sl['slide']:>2} [{f['severity']:<5}] {f['rule']:<20} {f['shape'] or '-':<18} {f['detail']}\n          -> {f['fix']}")
        print(f"\n{s['slides']} slides: {s['error']} erro(s), {s['warn']} aviso(s)" +
              (f" · fontes aproximadas (não achadas): {', '.join(s['approx_fonts'])}" if s.get("approx_fonts") else ""))
    sys.exit(2 if res["summary"]["error"] or (a.strict and res["summary"]["warn"]) else 0)


if __name__ == "__main__":
    main()
