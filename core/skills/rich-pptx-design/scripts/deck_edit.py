#!/usr/bin/env python3
"""deck_edit.py — inspecionar, editar, re-marcar e consertar um .pptx existente (python-pptx).

Slides são 1-based. Forma = nome ("body"), nome#N para o N-ésimo homônimo ("body#2") ou id numérico.
Toda escrita exige -o SAÍDA (ou --in-place); nada é gravado se alguma operação falhar (tudo ou nada).

  inspect  deck.pptx [--slide N]                      JSON: formas, papéis, caixas, textos, tamanhos, alt
  colors   deck.pptx                                  cores usadas (hex -> nº de usos), para montar um mapa
  set-text deck.pptx -o out.pptx --slide 3 --shape body --text "linha 1" --text "linha 2"
  swap-image deck.pptx -o out.pptx --slide 5 --shape image --image nova.png [--alt "descrição"]
  replace-color deck.pptx -o out.pptx --map 0A2540=7A1F3D --map E4572E=F2B134
  rebrand  deck.pptx -o out.pptx --from-brand acme --to-brand cliente   cores, fontes e logo da marca A -> B
  apply    deck.pptx -o out.pptx patch.json           {"ops":[{"op":"set-text","slide":3,"shape":"body","text":["a","b"]}, ...]}
  diff     a.pptx b.pptx                              mudanças estruturais entre dois decks
  fix      deck.pptx -o out.pptx                      conserta o que é determinístico (estouro, fora do slide) e re-mede;
                                                      o que não dá para consertar fica no RESÍDUO, nunca declarado resolvido.
Para redesenho completo prefira reconstruir do outline (build_deck.mjs).
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.util import Emu, Inches, Pt

EMU = 914400.0
HERE = Path(__file__).resolve().parent


def _lint_module():
    spec = importlib.util.spec_from_file_location("deck_lint", HERE / "deck_lint.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class EditError(Exception):
    pass


# ---------------------------------------------------------------- localizar formas
def _slide(prs, n):
    if not isinstance(n, int) or not 1 <= n <= len(prs.slides):
        raise EditError(f"slide {n} fora do intervalo 1..{len(prs.slides)}")
    return prs.slides[n - 1]


def _listing(slide):
    return ", ".join(f"{sh.shape_id}:{sh.name}" for sh in slide.shapes)


def find_shape(slide, ref):
    ref = str(ref)
    shapes = list(slide.shapes)
    if ref.isdigit():
        hit = [s for s in shapes if s.shape_id == int(ref)]
    else:
        m = re.match(r"^(.*)#(\d+)$", ref)
        name, nth = (m.group(1), int(m.group(2))) if m else (ref, None)
        same = [s for s in shapes if s.name == name]
        if nth is not None:
            hit = [same[nth - 1]] if 0 < nth <= len(same) else []
        else:
            if len(same) > 1:
                raise EditError(f'"{name}" é ambíguo ({len(same)} formas); use "{name}#1".."{name}#{len(same)}" ou o id. Formas: {_listing(slide)}')
            hit = same
    if not hit:
        raise EditError(f'forma "{ref}" não existe neste slide. Formas (id:nome): {_listing(slide)}')
    return hit[0]


# ---------------------------------------------------------------- operações
def op_set_text(prs, slide, shape, text):
    sh = find_shape(_slide(prs, slide), shape)
    if not sh.has_text_frame:
        raise EditError(f'"{sh.name}" não tem texto (é {sh.shape_type}); escolha outra forma: {_listing(_slide(prs, slide))}')
    lines = [text] if isinstance(text, str) else list(text)
    tf = sh.text_frame
    paras = tf.paragraphs
    model = paras[0]
    # cada novo parágrafo herda a formatação do parágrafo correspondente (extras herdam do último)
    for i, line in enumerate(lines):
        src = paras[min(i, len(paras) - 1)]
        if i < len(paras):
            para = paras[i]
        else:
            para = copy.deepcopy(src._p)
            tf._txBody.append(para)
            para = tf.paragraphs[-1]
            for r in list(para.runs)[1:]:
                r._r.getparent().remove(r._r)
        runs = para.runs
        if runs:
            runs[0].text = line
            for r in runs[1:]:
                r._r.getparent().remove(r._r)
        else:
            para.add_run().text = line
    for extra in tf.paragraphs[len(lines):]:
        extra._p.getparent().remove(extra._p)
    return f"slide {slide} '{sh.name}': {len(lines)} parágrafo(s)"


def op_swap_image(prs, slide, shape, image, alt=None):
    s = _slide(prs, slide)
    old = find_shape(s, shape)
    if old.shape_type != MSO_SHAPE_TYPE.PICTURE:
        raise EditError(f'"{old.name}" não é imagem. Imagens do slide: ' + ", ".join(f"{x.shape_id}:{x.name}" for x in s.shapes if x.shape_type == MSO_SHAPE_TYPE.PICTURE))
    from PIL import Image
    path = Path(image)
    if not path.exists():
        raise EditError(f"imagem não encontrada: {image}")
    iw, ih = Image.open(path).size
    L, T, Wd, Ht = old.left, old.top, old.width, old.height
    descr = alt or old._element.xpath(".//p:cNvPr")[0].get("descr") or ""
    if not descr.strip():
        raise EditError("a imagem antiga não tem alt; informe --alt para a nova")
    ar, box = iw / ih, Wd / Ht
    w, h = (Wd, int(Wd / ar)) if ar > box else (int(Ht * ar), Ht)  # contain, centralizada na caixa antiga
    pic = s.shapes.add_picture(str(path), L + (Wd - w) // 2, T + (Ht - h) // 2, w, h)
    pic.name = old.name
    pic._element.xpath(".//p:cNvPr")[0].set("descr", descr)
    old._element.addprevious(pic._element)       # mantém a ordem de empilhamento
    old._element.getparent().remove(old._element)
    return f"slide {slide} '{pic.name}': imagem trocada ({iw}x{ih})"


def _xml_parts(prs):
    """Todas as partes XML que carregam cor/fonte: slides, layouts, mestres, gráficos, tema."""
    seen, parts = set(), []
    def visit(part):
        if id(part) in seen:
            return
        seen.add(id(part))
        if part.partname.endswith(".xml") and hasattr(part, "_element"):
            parts.append(part)
        for rel in part.rels.values():
            if not rel.is_external and rel.reltype.rsplit("/", 1)[-1] in ("slide", "slideLayout", "slideMaster", "chart", "theme", "notesSlide", "notesMaster"):
                visit(rel.target_part)
    visit(prs.part)
    return parts


def _blob_parts(prs):
    """Partes XML sem `_element` (ex.: gráficos e tema carregados como blob)."""
    out, seen = [], set()
    def visit(part):
        if id(part) in seen:
            return
        seen.add(id(part))
        if str(part.partname).endswith(".xml") and not hasattr(part, "_element") and hasattr(part, "_blob"):
            out.append(part)
        for rel in part.rels.values():
            if not rel.is_external:
                visit(rel.target_part)
    visit(prs.part)
    return out


def _local(el):
    t = el.tag
    return t.rsplit("}", 1)[-1] if isinstance(t, str) else ""


def _walk_attr(prs, tags, attr, fn):
    """Aplica fn(valor)->novo a `attr` das tags dadas, EM MEMÓRIA (árvores vivas) e nos blobs XML. Conta mudanças."""
    n = 0
    for part in _xml_parts(prs):
        for el in part._element.iter():
            if _local(el) in tags and el.get(attr) is not None:
                new = fn(el.get(attr))
                if new != el.get(attr):
                    el.set(attr, new)
                    n += 1
    for part in _blob_parts(prs):
        xml = part._blob.decode("utf8", "ignore")
        def sub(m):
            nonlocal n
            new = fn(m.group(2))
            n += new != m.group(2)
            return f'{m.group(1)}"{new}"'
        out = re.sub(r'((?:%s)\b[^>]*?\b%s=)"([^"]*)"' % ("|".join(f"a:{t}" for t in tags), attr), sub, xml)
        if out != xml:
            part._blob = out.encode("utf8")
    return n


def _count_colors(prs):
    c = Counter()
    _walk_attr(prs, {"srgbClr"}, "val", lambda v: (c.update([v.upper()]), v)[1])
    return c


def op_replace_color(prs, mapping):
    mp = {}
    for a, b in mapping.items():
        a, b = a.lstrip("#").upper(), b.lstrip("#").upper()
        if not re.fullmatch(r"[0-9A-F]{6}", a) or not re.fullmatch(r"[0-9A-F]{6}", b):
            raise EditError(f"cor inválida: {a}={b} (use hex de 6 dígitos)")
        mp[a] = b
    n = _walk_attr(prs, {"srgbClr"}, "val", lambda v: mp.get(v.upper(), v))
    return f"{len(mp)} cor(es) no mapa; {n} ocorrência(s) trocada(s)"


def _brand(name):
    script = HERE.parents[1] / "brand-kit/scripts/brand.py"
    cmd = [sys.executable, "-I", str(script), "tokens"] + (["--brand", name] if name else [])
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise EditError(f"marca '{name}' indisponível: {r.stderr.strip()}")
    return json.loads(r.stdout)


def op_rebrand(prs, from_brand, to_brand):
    A, B = _brand(from_brand), _brand(to_brand)
    cmap = {}
    for k in ("primary", "secondary", "accent", "background", "surface", "text", "muted", "success", "warning", "danger"):
        cmap[A["colors"][k].upper()] = B["colors"][k].upper()
    for a, b in zip(A["chart_palette"], B["chart_palette"]):
        cmap.setdefault(a.upper(), b.upper())
    msgs = [op_replace_color(prs, {a: b for a, b in cmap.items() if a != b})]
    fmap = {}
    for role in ("heading", "body", "mono"):
        if A["fonts"][role] != B["fonts"][role]:
            fmap[A["fonts"][role]] = B["fonts"][role]
    nf = _walk_attr(prs, {"latin", "ea", "cs"}, "typeface", lambda v: fmap.get(v, v)) if fmap else 0
    msgs.append(f"fontes: {fmap or 'iguais'} ({nf} ocorrência(s))")
    if fmap:
        msgs.append(f"fontes novas mudam a largura do texto: rode deck_lint.py --brand {to_brand} e, se houver estouro, deck_edit.py fix")
    # logo: troca (ou avisa sobre) imagens cujo conteúdo é o logo da marca de origem
    swapped, leftover = 0, 0
    containers = [prs.slide_master] + list(prs.slide_layouts) + list(prs.slides)
    for variant in ("light_bg", "dark_bg"):
        old, new = A["logo"].get(variant), B["logo"].get(variant)
        if not (old and Path(old).exists()):
            continue
        h = hashlib.sha256(Path(old).read_bytes()).hexdigest()
        data = Path(new).read_bytes() if new and Path(new).exists() else None
        for cont in containers:
            for sh in cont.shapes:
                if sh.shape_type == MSO_SHAPE_TYPE.PICTURE and hashlib.sha256(sh.image.blob).hexdigest() == h:
                    if data:
                        sh.part.related_part(sh._element.blip_rId)._blob = data
                        swapped += 1
                    else:
                        leftover += 1
    msgs.append(f"logo: {swapped} imagem(ns) trocada(s)")
    if leftover:
        msgs.append(f"ATENÇÃO: {leftover} imagem(ns) com o logo da marca '{from_brand}' continuam no deck, porque a marca '{to_brand}' não tem logo para esse fundo. "
                    "Cadastre o logo (brand.py set-logo) e refaça, ou remova/troque com swap-image.")
    return "; ".join(msgs)


OPS = {"set-text": op_set_text, "swap-image": op_swap_image, "replace-color": op_replace_color, "rebrand": op_rebrand}


def apply_ops(prs, ops):
    log = []
    for i, o in enumerate(ops):
        kind = o.get("op")
        if kind not in OPS:
            raise EditError(f"op[{i}]: '{kind}' desconhecida. Válidas: {', '.join(OPS)}")
        args = {k: v for k, v in o.items() if k != "op"}
        if kind == "replace-color" and "map" not in args:
            args = {"mapping": {k: v for k, v in args.items()}}
        elif kind == "replace-color":
            args = {"mapping": args["map"]}
        try:
            log.append(OPS[kind](prs, **args))
        except TypeError as e:
            raise EditError(f"op[{i}] {kind}: argumentos inválidos ({e})")
        except EditError as e:
            raise EditError(f"op[{i}] {kind}: {e}")
    return log


# ---------------------------------------------------------------- inspect / colors / diff
def inspect(prs, only=None):
    DL = _lint_module()
    out = []
    for si, slide in enumerate(prs.slides, 1):
        if only and si != only:
            continue
        shapes = []
        for sh in slide.shapes:
            d = {"id": sh.shape_id, "name": sh.name, "box_in": [round(v, 2) for v in DL._box(sh)]}
            if sh.shape_type == MSO_SHAPE_TYPE.PICTURE:
                d["picture"] = True
                d["alt"] = sh._element.xpath(".//p:cNvPr")[0].get("descr") or ""
            if getattr(sh, "has_chart", False):
                d["chart"] = str(sh.chart.chart_type).split(".")[-1].split(" ")[0]
            if getattr(sh, "has_table", False):
                d["table"] = [len(sh.table.rows), len(sh.table.columns)]
            if sh.has_text_frame and sh.text_frame.text.strip():
                d["text"] = sh.text_frame.text[:140]
                sizes = sorted({r.font.size.pt for p in sh.text_frame.paragraphs for r in p.runs if r.font.size})
                if sizes:
                    d["font_pt"] = sizes
            shapes.append(d)
        notes = slide.notes_slide.notes_text_frame.text if slide.has_notes_slide else ""
        out.append({"slide": si, "layout": (re.match(r"layout:(\w+)", notes) or [None, None])[1], "shapes": shapes})
    return out


def diff(a, b):
    DL = _lint_module()
    pa, pb = Presentation(a), Presentation(b)
    lines = []
    if len(pa.slides) != len(pb.slides):
        lines.append(f"slides: {len(pa.slides)} -> {len(pb.slides)}")
    for i in range(min(len(pa.slides), len(pb.slides))):
        sa, sb = pa.slides[i], pb.slides[i]
        ma = {(s.name, k): s for k, s in enumerate(sa.shapes)}
        mb = {(s.name, k): s for k, s in enumerate(sb.shapes)}
        for key in ma.keys() - mb.keys():
            lines.append(f"slide {i + 1}: forma removida '{key[0]}'")
        for key in mb.keys() - ma.keys():
            lines.append(f"slide {i + 1}: forma nova '{key[0]}'")
        for key in ma.keys() & mb.keys():
            x, y = ma[key], mb[key]
            if x.has_text_frame and y.has_text_frame and x.text_frame.text != y.text_frame.text:
                lines.append(f"slide {i + 1} '{key[0]}': texto '{x.text_frame.text[:50]}' -> '{y.text_frame.text[:50]}'")
            bx, by = DL._box(x), DL._box(y)
            if any(abs(p - q) > 0.02 for p, q in zip(bx, by)):
                lines.append(f"slide {i + 1} '{key[0]}': caixa {tuple(round(v, 2) for v in bx)} -> {tuple(round(v, 2) for v in by)}")
    ca, cb = _count_colors(pa), _count_colors(pb)
    for col in sorted(set(ca) | set(cb)):
        if ca[col] != cb[col]:
            lines.append(f"cor {col}: {ca[col]} -> {cb[col]} usos")
    return lines or ["sem diferenças estruturais"]


# ---------------------------------------------------------------- fix determinístico
SAFE_BOTTOM = 5.10  # acima da zona do rodapé


def fix(prs, path_for_lint, brand=None):
    """Conserta estouro (cresce a caixa se há espaço livre; senão reduz a fonte até o piso) e caixas fora do slide.
    Devolve (ações, resíduo). O resíduo é re-medido depois, nunca presumido resolvido."""
    DL = _lint_module()
    actions = []
    SW, SH = prs.slide_width / EMU, prs.slide_height / EMU
    for si, slide in enumerate(prs.slides, 1):
        shapes = [sh for sh in slide.shapes if DL._role(sh) != "decor"]
        for sh in shapes:
            x0, y0, x1, y1 = DL._box(sh)
            # fora do slide: empurra para dentro sem mudar o tamanho (ou encolhe se maior que o slide)
            if x0 < 0 or y0 < 0 or x1 > SW or y1 > SH:
                visible = (sh.has_text_frame and sh.text_frame.text.strip()) or sh.shape_type == MSO_SHAPE_TYPE.PICTURE
                if visible:
                    w, h = min(x1 - x0, SW), min(y1 - y0, SH)
                    nx, ny = min(max(x0, 0), SW - w), min(max(y0, 0), SH - h)
                    sh.left, sh.top, sh.width, sh.height = Inches(nx), Inches(ny), Inches(w), Inches(h)
                    actions.append(f"slide {si} '{sh.name}': movido para dentro do slide")
            if not (sh.has_text_frame and sh.text_frame.text.strip()) or sh.is_placeholder or sh.text_frame.word_wrap is False:
                continue
            need, _, _ = DL.measure(sh)
            h = sh.height / EMU
            if need <= h * 1.03 + 0.03:
                continue
            # 1) crescer para baixo se não colide com outra forma e cabe acima do rodapé
            top = sh.top / EMU
            others = [DL._box(o) for o in shapes if o is not sh and DL._role(o) != "decor"]
            limit = SAFE_BOTTOM
            for ox0, oy0, ox1, oy1 in others:
                if oy0 >= top + h - 0.01 and ox0 < x1 and ox1 > x0:
                    limit = min(limit, oy0 - 0.05)
            if top + need <= limit:
                sh.height = Inches(need + 0.02)
                actions.append(f"slide {si} '{sh.name}': caixa {h:.2f} -> {need + 0.02:.2f} pol")
                continue
            # 2) reduzir a fonte em passos até caber, sem passar do piso (60% do original e mínimo do papel)
            role = DL._role(sh)
            runs = [r for p in sh.text_frame.paragraphs for r in p.runs if r.font.size]
            if not runs:
                continue
            orig = [r.font.size.pt for r in runs]
            floor = max(DL.MIN_PT.get(role, 11), 0.6 * max(orig))
            fitted = False
            for scale in (0.92, 0.84, 0.76, 0.68, 0.6):
                for r, o in zip(runs, orig):
                    r.font.size = Pt(max(round(o * scale * 2) / 2, min(floor, o)))
                if DL.measure(sh)[0] <= h * 1.03 + 0.03:
                    fitted = True
                    break
            actions.append(f"slide {si} '{sh.name}': fonte {max(orig):g} -> {max(r.font.size.pt for r in runs):g} pt" + ("" if fitted else " (piso atingido; ainda não cabe)"))
    return actions


# ---------------------------------------------------------------- CLI
def _save(prs, args):
    if not args.out and not args.in_place:
        raise EditError("informe -o SAÍDA (ou --in-place)")
    prs.save(args.in_place and args.file or args.out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    def common(sp, write=True):
        sp.add_argument("file")
        if write:
            sp.add_argument("-o", "--out")
            sp.add_argument("--in-place", action="store_true")
        return sp
    common(sub.add_parser("inspect"), False).add_argument("--slide", type=int)
    common(sub.add_parser("colors"), False)
    s = common(sub.add_parser("set-text")); s.add_argument("--slide", type=int, required=True); s.add_argument("--shape", required=True); s.add_argument("--text", action="append", required=True)
    s = common(sub.add_parser("swap-image")); s.add_argument("--slide", type=int, required=True); s.add_argument("--shape", required=True); s.add_argument("--image", required=True); s.add_argument("--alt")
    s = common(sub.add_parser("replace-color")); s.add_argument("--map", action="append", required=True, help="DE=PARA (hex)")
    s = common(sub.add_parser("rebrand")); s.add_argument("--from-brand", required=True); s.add_argument("--to-brand", required=True)
    s = common(sub.add_parser("apply")); s.add_argument("patch")
    s = sub.add_parser("diff"); s.add_argument("a"); s.add_argument("b")
    common(sub.add_parser("fix"))
    a = ap.parse_args()
    try:
        if a.cmd == "diff":
            print("\n".join(diff(a.a, a.b)))
            return
        prs = Presentation(a.file)
        if a.cmd == "inspect":
            print(json.dumps(inspect(prs, a.slide), ensure_ascii=False, indent=2))
        elif a.cmd == "colors":
            print(json.dumps(dict(_count_colors(prs).most_common()), indent=2))
        elif a.cmd == "fix":
            DL = _lint_module()
            before = DL.lint(a.file, None)
            actions = fix(prs, a.file)
            _save(prs, a)
            after = DL.lint(a.in_place and a.file or a.out, None)
            resid = [f"slide {s['slide']} {f['rule']} '{f['shape']}': {f['detail']}" for s in after["slides"] for f in s["findings"] if f["severity"] == "error"]
            print(f"{len(actions)} ação(ões):\n  " + "\n  ".join(actions or ["nenhuma"]))
            print(f"erros: {before['summary']['error']} -> {after['summary']['error']}")
            if resid:
                print("RESÍDUO (não consertável de forma determinística; edite o texto/layout):\n  " + "\n  ".join(resid))
                sys.exit(2)
        else:
            if a.cmd == "set-text":
                log = apply_ops(prs, [{"op": "set-text", "slide": a.slide, "shape": a.shape, "text": a.text}])
            elif a.cmd == "swap-image":
                log = apply_ops(prs, [{"op": "swap-image", "slide": a.slide, "shape": a.shape, "image": a.image, "alt": a.alt}])
            elif a.cmd == "replace-color":
                log = apply_ops(prs, [{"op": "replace-color", "map": dict(m.split("=", 1) for m in a.map)}])
            elif a.cmd == "rebrand":
                log = apply_ops(prs, [{"op": "rebrand", "from_brand": a.from_brand, "to_brand": a.to_brand}])
            else:  # apply
                log = apply_ops(prs, json.loads(Path(a.patch).read_text(encoding="utf8"))["ops"])
            _save(prs, a)
            print("\n".join(log))
    except EditError as e:
        sys.exit(f"ERRO: {e}")


if __name__ == "__main__":
    main()
