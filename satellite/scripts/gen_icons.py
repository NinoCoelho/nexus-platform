#!/usr/bin/env python3
"""Gera os ícones do satélite (PNG puro, sem dependências).

Bandeja (template monocromático, só alfa): connected / disconnected / pending / paused.
App: quadrado arredondado papel + órbita em tinta (#0f5c57), mais .icns via `iconutil` (macOS).
Uso: python3 scripts/gen_icons.py
"""
import math, os, struct, subprocess, sys, zlib

OUT = os.path.join(os.path.dirname(__file__), "..", "src-tauri", "icons")
SS = 4  # supersampling


def png(path, w, h, px):  # px: bytearray RGBA
    raw = b"".join(b"\x00" + bytes(px[y * w * 4:(y + 1) * w * 4]) for y in range(h))
    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
    data += chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    open(path, "wb").write(data)


def render(n, cover, color, bg=None):
    """cover(x, y) -> 0..1 em coordenadas normalizadas [0,1]; color=(r,g,b)."""
    px = bytearray(n * n * 4)
    for y in range(n):
        for x in range(n):
            a = 0.0
            for sy in range(SS):
                for sx in range(SS):
                    a += cover((x + (sx + .5) / SS) / n, (y + (sy + .5) / SS) / n)
            a /= SS * SS
            i = (y * n + x) * 4
            px[i:i + 4] = bytes((*color, int(round(255 * a))))
    return px


def ring(x, y, cx, cy, r, t):
    return 1.0 if abs(math.hypot(x - cx, y - cy) - r) <= t / 2 else 0.0


def disc(x, y, cx, cy, r):
    return 1.0 if math.hypot(x - cx, y - cy) <= r else 0.0


def seg(x, y, ax, ay, bx, by, t):
    dx, dy = bx - ax, by - ay
    u = max(0, min(1, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)))
    return 1.0 if math.hypot(x - ax - u * dx, y - ay - u * dy) <= t / 2 else 0.0


def tray(kind):
    def f(x, y):
        a = ring(x, y, .5, .5, .36, .09)
        if kind == "connected":
            a = max(a, disc(x, y, .5, .5, .14))
        elif kind == "pending":
            if math.hypot(x - .8, y - .2) <= .25:  # recorte ao redor da insígnia
                a = 0.0
            a = max(a, disc(x, y, .5, .5, .14), disc(x, y, .8, .2, .15))
        elif kind == "paused":
            a = max(a, 1.0 if (.40 <= x <= .47 or .53 <= x <= .60) and .35 <= y <= .65 else 0.0)
        elif kind == "disconnected":
            cut = seg(x, y, .17, .83, .83, .17, .2)
            if cut:
                a = 0.0
            a = max(a, seg(x, y, .2, .8, .8, .2, .08))
        return a
    return f


def appicon(x, y):
    # quadrado arredondado (estilo macOS ~ 22%), papel quente + órbita em tinta
    r = .22
    px, py = min(x, 1 - x), min(y, 1 - y)
    inside = 1.0
    if px < r and py < r:
        inside = 1.0 if math.hypot(r - px, r - py) <= r else 0.0
    if not inside:
        return (0, 0, 0, 0)
    ink = (15, 92, 87)
    paper = (245, 242, 236)
    c = paper
    if ring(x, y, .5, .5, .27, .06) or disc(x, y, .5, .5, .085) or disc(x, y, .5 + .27 * math.cos(-.9), .5 + .27 * math.sin(-.9), .05):
        c = ink
    return (*c, 255)


def render_app(n):
    px = bytearray(n * n * 4)
    for y in range(n):
        for x in range(n):
            acc = [0, 0, 0, 0]
            for sy in range(2):
                for sx in range(2):
                    p = appicon((x + (sx + .5) / 2) / n, (y + (sy + .5) / 2) / n)
                    acc = [acc[k] + p[k] * (p[3] / 255 if k < 3 else 1) for k in range(4)]
            a = acc[3] / 4
            i = (y * n + x) * 4
            if a > 0:
                px[i:i + 4] = bytes((int(acc[0] / 4 / (a / 255)), int(acc[1] / 4 / (a / 255)), int(acc[2] / 4 / (a / 255)), int(a)))
    return px


def main():
    os.makedirs(os.path.join(OUT, "tray"), exist_ok=True)
    for kind in ("connected", "disconnected", "pending", "paused"):
        png(os.path.join(OUT, "tray", f"{kind}.png"), 44, 44, render(44, tray(kind), (0, 0, 0)))
    for name, n in (("32x32.png", 32), ("128x128.png", 128), ("128x128@2x.png", 256), ("icon.png", 512)):
        png(os.path.join(OUT, name), n, n, render_app(n))
    iconset = os.path.join(OUT, "icon.iconset")
    os.makedirs(iconset, exist_ok=True)
    for n in (16, 32, 128, 256, 512):
        png(os.path.join(iconset, f"icon_{n}x{n}.png"), n, n, render_app(n))
        png(os.path.join(iconset, f"icon_{n}x{n}@2x.png"), n * 2, n * 2, render_app(n * 2))
    if sys.platform == "darwin":
        subprocess.run(["iconutil", "-c", "icns", iconset, "-o", os.path.join(OUT, "icon.icns")], check=True)
    import shutil
    shutil.rmtree(iconset)


main()
