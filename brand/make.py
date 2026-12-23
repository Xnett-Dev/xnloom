"""Draws xnloom's logo files from the brand (src/xnloom/brand.json) and the fonts the interface already ships.

The wordmark is Space Grotesk 700, lower case, letter spacing -0.04em, set as outlines so that it looks the same wherever
the file is shown, with or without the font. Run from the repository after `npm ci` in ui/:

    python brand/make.py            # writes the SVG files in brand/ and ui/public/
    python brand/make.py --check    # exit 1 when a file differs from what would be written

Needs fonttools, brotli and uharfbuzz (not needed by xnloom itself). PNG files are drawn from the SVGs by
brand/render.mjs with the Playwright browser of the interface's tests.
"""
import io
import json
import sys
from pathlib import Path

import uharfbuzz as hb
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parents[1]
BRAND = json.loads((ROOT / "src/xnloom/brand.json").read_text())
FILES = ROOT / "ui/node_modules/@fontsource-variable"
FONTS = {"Space Grotesk": FILES / "space-grotesk/files/space-grotesk-latin-wght-normal.woff2",
         "Inter": FILES / "inter/files/inter-latin-wght-normal.woff2"}
MARK = (ROOT / "brand/xnloom-mark.svg").read_text()


class Face:
    def __init__(self, family: str):
        font = TTFont(FONTS[family])
        font.flavor = None
        raw = io.BytesIO()
        font.save(raw)
        self.tt = TTFont(io.BytesIO(raw.getvalue()))
        self.hb = hb.Font(hb.Face(raw.getvalue()))
        self.upem = self.tt["head"].unitsPerEm

    def text(self, words: str, size: float, weight: int, tracking: float = 0.0):
        """Outlines of `words` with the left end of the baseline at 0,0 (y downwards), its advance and its ink box."""
        self.hb.set_variations({"wght": weight})
        buf = hb.Buffer()
        buf.add_str(words)
        buf.guess_segment_properties()
        hb.shape(self.hb, buf, {"kern": True, "liga": True})
        glyphs = self.tt.getGlyphSet(location={"wght": weight})
        order = self.tt.getGlyphOrder()
        scale = size / self.upem
        pen, box = SVGPathPen(glyphs, ntos=lambda v: f"{v:.2f}".rstrip("0").rstrip(".")), BoundsPen(glyphs)
        x = 0.0
        infos, positions = buf.glyph_infos, buf.glyph_positions
        for n, (info, pos) in enumerate(zip(infos, positions)):
            name = order[info.codepoint]
            at = (scale, 0, 0, -scale, (x + pos.x_offset) * scale, -pos.y_offset * scale)
            glyphs[name].draw(TransformPen(pen, at))
            glyphs[name].draw(TransformPen(box, at))
            x += pos.x_advance + (tracking * self.upem if n < len(infos) - 1 else 0)
        return pen.getCommands(), x * scale, box.bounds


def mark(x: float, y: float, height: float) -> str:
    """The existing mark (viewBox 0 0 100 92), placed with its top left corner at x,y."""
    inner = MARK.split("\n", 1)[1].rsplit("</svg>", 1)[0]
    s = height / 92
    return f'<g transform="translate({x:.2f} {y:.2f}) scale({s:.4f})">\n{inner}</g>'


def wordmark(size: float):
    w = BRAND["typography"]["wordmark"]
    return Face(w["family"]).text(BRAND["name"], size, w["weight"], w["tracking_em"])


def svg(width: float, height: float, body: str, label: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:.0f} {height:.0f}" width="{width:.0f}" '
            f'height="{height:.0f}" role="img" aria-label="{label}">\n{body}\n</svg>\n')


def files() -> dict[str, str]:
    c = BRAND["colors"]
    out = {}
    # The wordmark alone, for places that show the mark beside it themselves.
    d, advance, (x0, y0, x1, y1) = wordmark(100)
    for name, ink in (("on-dark", c["ink_on_dark"]), ("on-light", c["ink_on_light"])):
        body = f'<path fill="{ink}" transform="translate({-x0:.2f} {-y0:.2f})" d="{d}"/>'
        out[f"brand/xnloom-wordmark-{name}.svg"] = svg(x1 - x0, y1 - y0, body, BRAND["name"])
    out["ui/public/wordmark.svg"] = out["brand/xnloom-wordmark-on-dark.svg"]
    # Mark and wordmark side by side: the wordmark's ink is centred on the mark, its height 0.62 of the mark's.
    mh = 92
    d, advance, (x0, y0, x1, y1) = wordmark(100)
    s = 0.62 * mh / (y1 - y0)
    d, advance, (x0, y0, x1, y1) = wordmark(100 * s)
    gap = 0.3 * mh
    width = 100 * mh / 92 + gap + (x1 - x0)
    for name, ink in (("on-dark", c["ink_on_dark"]), ("on-light", c["ink_on_light"])):
        body = mark(0, 0, mh) + (f'\n<path fill="{ink}" transform="translate({100 * mh / 92 + gap - x0:.2f} '
                                 f'{mh / 2 - (y0 + y1) / 2:.2f})" d="{d}"/>')
        out[f"brand/xnloom-logo-{name}.svg"] = svg(width, mh, body, f'{BRAND["name"]}, by {BRAND["company"]}')
    # The banner (also GitHub's social preview, 1280 x 640): mark, wordmark, tagline, description, maker.
    W, H = 1280, 640
    inter = Face("Inter")
    parts = [f'<rect width="{W}" height="{H}" fill="{c["background"]}"/>', mark(W / 2 - 150 * 100 / 92 / 2, 78, 150)]
    d, advance, (x0, y0, x1, y1) = wordmark(150)
    parts.append(f'<path fill="{c["ink_on_dark"]}" transform="translate({W / 2 - (x0 + x1) / 2:.2f} {372:.2f})" d="{d}"/>')
    for words, size, weight, tracking, ink, base in ((BRAND["tagline"], 38, 600, -0.01, c["accent"], 446),
                                                     (BRAND["description"], 24, 400, 0, c["muted"], 496),
                                                     (f'BY {BRAND["company"].upper()}', 17, 600, 0.3, c["faint"], 566)):
        d, advance, (x0, y0, x1, y1) = inter.text(words, size, weight, tracking)
        parts.append(f'<path fill="{ink}" transform="translate({W / 2 - (x0 + x1) / 2:.2f} {base})" d="{d}"/>')
    out["brand/xnloom-banner.svg"] = svg(W, H, "\n".join(parts),
                                         f'{BRAND["name"]}: {BRAND["tagline"]} {BRAND["description"]} By {BRAND["company"]}.')
    out["ui/public/logo.svg"] = MARK
    return out


if __name__ == "__main__":
    check = "--check" in sys.argv
    differ = []
    for rel, text in files().items():
        path = ROOT / rel
        if check:
            if not path.exists() or path.read_text() != text:
                differ.append(rel)
        else:
            path.write_text(text)
    if differ:
        sys.exit("brand files differ from brand/make.py: " + ", ".join(differ))
