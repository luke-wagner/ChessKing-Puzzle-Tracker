#!/usr/bin/env python3
"""Draw the extension's toolbar icon and write it to extension/icons/.

The icon is a hollow jigsaw piece with a pawn inside, in a flat two-tone
style: the piece is filled with soft white so it shows on dark toolbars, each
shape has a darker shadow band down its left side, and the pawn's
head has a small highlight dot on the upper left.

Writes icon.svg (the source) and icon-16/32/48/128.png. The PNGs are rendered
by headless Google Chrome and scaled down with Pillow, so both must be
installed. Run from anywhere:

    python3 tools/make_icons.py
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

OUT = Path(__file__).resolve().parent.parent / "extension" / "icons"
SIZES = (16, 32, 48, 128)
RENDER = 512  # draw large, then scale down for clean edges

# Colours
BODY = "#4a515c"       # main tone of the outline and the pawn
SHADE = "#30353d"      # shadow band
HIGHLIGHT = "#b4bcc6"  # dot on the pawn's head
BACKDROP = "#f7f7f5"   # soft white inside the piece, so it shows on dark toolbars

# Piece geometry, in a 128 x 128 box. Body square L..R by T..B, with knobs on
# the top and left and slots on the right and bottom.
L = T = 26
R = B = 122
CORNER = 12
KNOB = 9
OUTLINE = 7
CX = CY = (L + R) / 2

# Pawn: native height spans y 36..92.5 (centre 64.25); scaled and centred
# between the top edge and the bottom slot.
PAWN_SCALE = 0.95
PAWN_CY = 63.7
SHADOW = -3.2  # pawn shadow band width; negative puts it on the left


def n(v):
    return f"{v:g}"


def piece_path():
    k, r = KNOB, CORNER
    return " ".join([
        f"M{L} {T+r} Q{L} {T} {L+r} {T}",
        f"H{n(CX-11)} C{n(CX-5)} {T} {n(CX-3.5)} {T-2.5} {n(CX-6.5)} {T-5.5}",
        f"A{k} {k} 0 1 1 {n(CX+6.5)} {T-5.5} C{n(CX+3.5)} {T-2.5} {n(CX+5)} {T} {n(CX+11)} {T}",
        f"H{R-r} Q{R} {T} {R} {T+r}",
        f"V{n(CY-11)} C{R} {n(CY-5)} {R-2.5} {n(CY-3.5)} {R-5.5} {n(CY-6.5)}",
        f"A{k} {k} 0 1 0 {R-5.5} {n(CY+6.5)} C{R-2.5} {n(CY+3.5)} {R} {n(CY+5)} {R} {n(CY+11)}",
        f"V{B-r} Q{R} {B} {R-r} {B}",
        f"H{n(CX+11)} C{n(CX+5)} {B} {n(CX+3.5)} {B-2.5} {n(CX+6.5)} {B-5.5}",
        f"A{k} {k} 0 1 0 {n(CX-6.5)} {B-5.5} C{n(CX-3.5)} {B-2.5} {n(CX-5)} {B} {n(CX-11)} {B}",
        f"H{L+r} Q{L} {B} {L} {B-r}",
        f"V{n(CY+11)} C{L} {n(CY+5)} {L-2.5} {n(CY+3.5)} {L-5.5} {n(CY+6.5)}",
        f"A{k} {k} 0 1 1 {L-5.5} {n(CY-6.5)} C{L-2.5} {n(CY-3.5)} {L} {n(CY-5)} {L} {n(CY-11)} Z",
    ])


def pawn_shapes():
    px = CX
    return (f'<circle cx="{n(px)}" cy="45.5" r="9.5"/>'
            f'<rect x="{n(px-12)}" y="53.8" width="24" height="4.4" rx="2.2"/>'
            f'<path d="M{n(px-4.2)} 57 C{n(px-4.6)} 71 {n(px-11)} 81 {n(px-19.5)} 85.8 '
            f'H{n(px+19.5)} C{n(px+11)} 81 {n(px+4.6)} 71 {n(px+4.2)} 57 Z"/>'
            f'<rect x="{n(px-21)}" y="85" width="42" height="7.5" rx="3"/>')


def svg(size=128):
    p = piece_path()
    outline_shift = -SHADOW * 0.55
    pawn_tf = f"translate({n(CX)} {PAWN_CY}) scale({PAWN_SCALE}) translate({n(-CX)} -64.25)"
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 128 128">
<defs>
<clipPath id="pawn">{pawn_shapes()}</clipPath>
<mask id="outline" maskUnits="userSpaceOnUse" x="0" y="0" width="128" height="128"><path d="{p}" fill="none" stroke="#fff" stroke-width="{OUTLINE}" stroke-linejoin="round"/></mask>
</defs>
<path d="{p}" fill="{BACKDROP}"/>
<g mask="url(#outline)">
<path d="{p}" fill="none" stroke="{SHADE}" stroke-width="{OUTLINE+2}" stroke-linejoin="round"/>
<path d="{p}" fill="none" stroke="{BODY}" stroke-width="{OUTLINE}" stroke-linejoin="round" transform="translate({n(outline_shift)} {n(abs(outline_shift)*0.6)})"/>
</g>
<g transform="{pawn_tf}">
<g fill="{SHADE}">{pawn_shapes()}</g>
<g clip-path="url(#pawn)"><g fill="{BODY}" transform="translate({n(-SHADOW)} 0)">{pawn_shapes()}</g></g>
<circle cx="{n(CX-3.2)}" cy="41.8" r="2.3" fill="{HIGHLIGHT}"/>
</g>
</svg>
'''


def find_chrome():
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        if shutil.which(name):
            return name
    sys.exit("Google Chrome or Chromium is needed to render the PNGs.")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "icon.svg").write_text(svg())
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        page = tmp / "icon.html"
        page.write_text(f'<html><body style="margin:0">{svg(RENDER)}</body></html>')
        big = tmp / "big.png"
        subprocess.run([
            find_chrome(), "--headless=new", "--disable-gpu", "--no-sandbox",
            f"--user-data-dir={tmp / 'profile'}", "--hide-scrollbars",
            "--default-background-color=00000000",
            f"--window-size={RENDER},{RENDER}", f"--screenshot={big}", page.as_uri(),
        ], check=True, capture_output=True, timeout=120)
        img = Image.open(big).convert("RGBA").crop((0, 0, RENDER, RENDER))
        for s in SIZES:
            img.resize((s, s), Image.LANCZOS).save(OUT / f"icon-{s}.png")
    print("Wrote", ", ".join(["icon.svg"] + [f"icon-{s}.png" for s in SIZES]), "to", OUT)


if __name__ == "__main__":
    main()
