#!/usr/bin/env python3
"""Mask Brazilian PII (CPF, CNPJ, e-mail, phone, RG, CEP) in a text file. Stdlib only."""
import argparse
import json
import re
import sys


def _cpf_ok(d: str) -> bool:
    if len(d) != 11 or d == d[0] * 11:
        return False
    for n in (9, 10):
        s = sum(int(d[i]) * (n + 1 - i) for i in range(n))
        if (s * 10 % 11) % 10 != int(d[n]):
            return False
    return True


def _cnpj_ok(d: str) -> bool:
    if len(d) != 14 or d == d[0] * 14:
        return False
    for n in (12, 13):
        w = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2][-n:] if n == 12 else [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
        s = sum(int(d[i]) * w[i] for i in range(n))
        if (s % 11 < 2 and int(d[n]) != 0) or (s % 11 >= 2 and int(d[n]) != 11 - s % 11):
            return False
    return True


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


# (label, regex, validator). Order matters: CNPJ before CPF before phone.
RULES = [
    ("CNPJ", re.compile(r"(?<!\d)\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}(?!\d)"), lambda s: _cnpj_ok(_digits(s))),
    ("CPF", re.compile(r"(?<!\d)\d{3}\.?\d{3}\.?\d{3}-?\d{2}(?!\d)"), lambda s: _cpf_ok(_digits(s))),
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), None),
    ("RG", re.compile(r"(?i)\b(?:RG|identidade)\s*(?:n[ºo°.]*)?\s*:?\s*\d{1,2}\.?\d{3}\.?\d{3}-?[\dXx]\b"), None),
    ("TELEFONE", re.compile(r"(?<!\d)(?:\+?55\s?)?(?:\(?\d{2}\)?\s?)?9?\d{4}-?\d{4}(?!\d)"), lambda s: len(_digits(s)) >= 10),
    ("CEP", re.compile(r"(?<!\d)\d{5}-\d{3}(?!\d)"), None),
]


def redact(text: str, partial: bool):
    counts: dict[str, int] = {}
    for label, rx, ok in RULES:
        def sub(m, label=label, ok=ok):
            if ok and not ok(m.group(0)):
                return m.group(0)
            counts[label] = counts.get(label, 0) + 1
            tail = _digits(m.group(0))[-2:] if partial and label in ("CPF", "CNPJ", "TELEFONE") else ""
            return f"[{label}{'..' + tail if tail else ''}]"
        text = rx.sub(sub, text)
    return text, counts


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("-o", "--output", required=True)
    ap.add_argument("--report")
    ap.add_argument("--partial", action="store_true", help="keep last 2 digits")
    a = ap.parse_args()
    with open(a.input, encoding="utf-8") as f:
        src = f.read()
    out, counts = redact(src, a.partial)
    with open(a.output, "w", encoding="utf-8") as f:
        f.write(out)
    rep = {"counts": counts, "total": sum(counts.values())}
    if a.report:
        with open(a.report, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
    print(json.dumps(rep, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
