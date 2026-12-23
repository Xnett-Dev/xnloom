"""Draws Loomi's files from one description of the figure: the SVG files for each look, still and animated, and the frames of
the terminal interface for each look and size. Loomi's colours come from src/xnloom/loomi.json, its motion from
ui/src/loomi/loomi.css (the same rules the app uses). Needs only Python:

    python brand/loomi/make.py            # writes brand/loomi/*.svg, brand/loomi/static/*.svg and brand/loomi/terminal/
    python brand/loomi/make.py --check    # exit 1 when a file differs from what would be written

The PNG files are drawn from the still SVGs by brand/render.mjs.
"""
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "brand/loomi"
SPEC = json.loads((ROOT / "src/xnloom/loomi.json").read_text())
CSS = (ROOT / "ui/src/loomi/loomi.css").read_text()
P = SPEC["palette"]
VISUALS = SPEC["visuals"]
# What each look says, for the title of its file.
SAYS = {"idle": "idle", "thinking": "thinking", "working": "working", "learning": "learning", "completed": "done",
        "waiting": "waiting for you", "error": "a problem"}

# -- the figure, in units: centred on 0,0, about 140 across. The interface draws the same (ui/src/loomi/Loomi.tsx).
BAR_HALF_WIDTH, BAR_HALF_LENGTH, BAR_RADIUS = 21, 78, 20
RING, WELL = 32, 26
PUPIL = (8, 13)


def svg(visual: str, moving: bool) -> str:
    """One look of Loomi as a file of its own: with its shadow, still or moving (the motion stops where the reader asks the
    system for less motion)."""
    css = CSS.replace("[data-motion=on]", "[data-motion=on]") + (
        "\n@media (prefers-reduced-motion: reduce) { .loomi * { animation: none !important; } }\n" if moving else "")
    return f"""<svg xmlns="http://www.w3.org/2000/svg" class="loomi" data-visual="{visual}" data-motion="{'on' if moving else 'off'}" viewBox="-90 -86 180 190" width="180" height="190" role="img" aria-label="Loomi, {SAYS[visual]}">
<title>Loomi, {SAYS[visual]}</title>
<style>
{css.strip()}
</style>
{body('lm')}
</svg>
"""


def body(uid: str) -> str:
    return f"""<defs>
<linearGradient id="{uid}-g" x1="0" y1="1" x2="1" y2="0"><stop offset="0" stop-color="{P['blue']}"/><stop offset=".55" stop-color="{P['mid']}"/><stop offset="1" stop-color="{P['light']}"/></linearGradient>
<radialGradient id="{uid}-e"><stop offset="0" stop-color="#0d2340"/><stop offset="1" stop-color="{P['well']}"/></radialGradient>
</defs>
<ellipse class="lm-shadow" cx="0" cy="96" rx="46" ry="5" fill="{P['mid']}" fill-opacity=".18"/>
<g class="lm-float">
<g class="lm-bars"><g transform="rotate(45)">
<rect x="-{BAR_HALF_WIDTH}" y="-{BAR_HALF_LENGTH}" width="{2 * BAR_HALF_WIDTH}" height="{2 * BAR_HALF_LENGTH}" rx="{BAR_RADIUS}" fill="url(#{uid}-g)"/>
<rect x="-{BAR_HALF_LENGTH}" y="-{BAR_HALF_WIDTH}" width="{2 * BAR_HALF_LENGTH}" height="{2 * BAR_HALF_WIDTH}" rx="{BAR_RADIUS}" fill="url(#{uid}-g)"/>
<path d="M-10 -71V-30M-70 -10H-30" stroke="{P['pupil']}" stroke-width="2" stroke-linecap="round" opacity=".4"/>
</g></g>
<circle class="lm-ring" r="{RING}" fill="{P['deep']}" stroke="{P['accent']}" stroke-width="2"/>
<circle class="lm-arc" r="{RING}" fill="none" stroke="{P['pupil']}" stroke-width="3" stroke-linecap="round" stroke-dasharray="34 167"/>
<circle r="{WELL}" fill="url(#{uid}-e)"/>
<g class="lm-eye">
<ellipse class="lm-pupil" rx="{PUPIL[0]}" ry="{PUPIL[1]}" fill="{P['pupil']}"/>
<path class="lm-happy" d="M-11 5Q0 -9 11 5" fill="none" stroke="{P['pupil']}" stroke-width="5" stroke-linecap="round"/>
<path class="lm-flat" d="M-10 2H10" stroke="{P['pupil']}" stroke-width="5" stroke-linecap="round"/>
<g class="lm-dots" fill="{P['pupil']}"><circle cx="-7" r="4"/><circle cx="7" r="4"/></g>
</g>
</g>"""


# -- the terminal: pixels of two to a character cell (half blocks), so a pixel is about square
SIZES = {"micro": 4, "compact": 8, "welcome": 16}
KEYS = {"1": P["blue"], "2": "#1680f8", "3": P["mid"], "4": "#1ab6ff", "5": P["light"], "d": P["deep"], "a": P["accent"],
        "w": P["well"], "p": P["pupil"], "y": P["waiting"], "r": P["error"]}
SHADES = "12345"


def mix(t: float) -> str:
    return SHADES[min(4, max(0, int(t * 5)))]


def inside_bar(x: float, y: float) -> bool:
    """Is the point inside one of the two rounded bars, turned by 45 degrees?"""
    c = math.cos(math.radians(45))
    u, v = c * x + c * y, -c * x + c * y
    for a, b in ((u, v), (v, u)):
        dx = max(abs(a) - (BAR_HALF_WIDTH - BAR_RADIUS), 0)
        dy = max(abs(b) - (BAR_HALF_LENGTH - BAR_RADIUS), 0)
        if math.hypot(dx, dy) <= BAR_RADIUS:
            return True
    return False


def base(n: int) -> tuple[list[list[str]], list[tuple[int, int]], list[tuple[int, int]], list[tuple[int, int]]]:
    """The figure on n by n pixels: the bars by their place on the diagonal, the ring and the well; with the ring's pixels in
    order around it, the well's pixels and the bar's pixels."""
    unit = 144 / n
    grid = [["." for _ in range(n)] for _ in range(n)]
    ring, well, bar = [], [], []
    for y in range(n):
        for x in range(n):
            hits = {"bar": 0, "ring": 0, "well": 0}
            for sy in range(4):
                for sx in range(4):
                    px, py = (x + (sx + .5) / 4) * unit - 72, (y + (sy + .5) / 4) * unit - 72
                    r = math.hypot(px, py)
                    if r <= WELL + 1:
                        hits["well"] += 1
                    elif r <= RING + 2:
                        hits["ring"] += 1
                    elif inside_bar(px, py):
                        hits["bar"] += 1
            kind = max(hits, key=hits.get)
            if hits[kind] < 7:
                continue
            if kind == "bar":
                grid[y][x] = mix((x + (n - 1 - y)) / (2 * (n - 1)))
                bar.append((x, y))
            elif kind == "ring":
                grid[y][x] = "d"
                ring.append((x, y))
            else:
                grid[y][x] = "w"
                well.append((x, y))
    centre = (n - 1) / 2
    ring.sort(key=lambda p: math.atan2(p[1] - centre, p[0] - centre))
    return grid, ring, well, bar


def eye(n: int, how: str, shift: int = 0) -> list[tuple[int, int, str]]:
    """The pixels of the eye: open (with a look to one side), closed, happy, flat or two dots."""
    m = n // 2
    if n == 4:
        cells = {"open": [(1, 1), (2, 1), (1, 2), (2, 2)], "closed": [(1, 2), (2, 2)], "happy": [(1, 1), (2, 1)],
                 "flat": [(1, 2), (2, 2)], "dots": [(1, 1), (1, 2), (2, 1), (2, 2)]}[how]
        if how == "open" and shift:
            cells = [(1 if shift < 0 else 2, 1), (1 if shift < 0 else 2, 2)]
        return [(x, y, "p") for x, y in cells]
    if n == 8:
        cells = {"open": [(3, 3), (4, 3), (3, 4), (4, 4)], "closed": [(3, 4), (4, 4)], "happy": [(3, 3), (4, 3)],
                 "flat": [(3, 4), (4, 4)], "dots": [(3, 3), (3, 4), (4, 3), (4, 4)]}[how]
        if how == "open" and shift:
            cells = [(3 + (shift > 0), 3), (3 + (shift > 0), 4)]
        return [(x, y, "p") for x, y in cells]
    cells = {"open": [(m - 1, m - 1), (m, m - 1), (m - 1, m), (m, m)],
             "closed": [(m - 2, m), (m - 1, m), (m, m), (m + 1, m)],
             "happy": [(m - 2, m), (m - 1, m - 1), (m, m - 1), (m + 1, m)],
             "flat": [(m - 2, m), (m - 1, m), (m, m), (m + 1, m)],
             "dots": [(m - 2, m - 1), (m - 2, m), (m + 1, m - 1), (m + 1, m)]}[how]
    return [(x + shift, y, "p") for x, y in cells]


def frame(n: int, visual: str, step: int) -> tuple[list[list[str]], int]:
    """The pixels of one frame, and how long it is shown (ms)."""
    grid, ring, well, bar = base(n)
    for x, y in well:
        grid[y][x] = "w"
    paint = []
    ms = 0
    if visual == "idle":
        paint, ms = (eye(n, "open"), 3600) if step == 0 else (eye(n, "closed"), 160)
    elif visual == "thinking":
        shift = (0, -1, 0, 1)[step]
        paint, ms = eye(n, "open", shift), 400
        for i in range(max(1, len(ring) // 4)):
            x, y = ring[(step * len(ring) // 4 + i) % len(ring)] if ring else (0, 0)
            if ring:
                grid[y][x] = "p"
    elif visual == "working":
        paint, ms = eye(n, "open"), 200
        band = step / 5
        for x, y in bar:
            t = (x + (n - 1 - y)) / (2 * (n - 1))
            if abs(t - band) < .12:
                grid[y][x] = "p"
        for i in range(max(1, len(ring) // 3)):
            if ring:
                x, y = ring[(step * len(ring) // 6 + i) % len(ring)]
                grid[y][x] = "a"
    elif visual == "learning":
        paint, ms = (eye(n, "open"), 800) if step % 2 == 0 else ([(x, y, "a") for x, y, _ in eye(n, "open")], 800)
        for x, y in ring:
            grid[y][x] = "a" if step % 2 else "d"
    elif visual == "completed":
        paint, ms = eye(n, "happy"), 1800
        for x, y in ring:
            grid[y][x] = "5"
    elif visual == "waiting":
        paint, ms = [(x, y, "p" if step == 0 else "3") for x, y, _ in eye(n, "dots")], 800
        for x, y in ring:
            grid[y][x] = "y"
    elif visual == "error":
        paint, ms = eye(n, "flat"), 1000
        for x, y in ring:
            grid[y][x] = "r"
    for x, y, key in paint:
        if 0 <= x < n and 0 <= y < n:
            grid[y][x] = key
    if n == 4:      # no room for a ring: the eye says what Loomi does
        colour = {"waiting": "y", "error": "r"}.get(visual)
        for x, y, _ in paint:
            if colour:
                grid[y][x] = colour
    return grid, ms


STEPS = {"idle": 2, "thinking": 4, "working": 6, "learning": 2, "completed": 1, "waiting": 2, "error": 1}


def cells(grid: list[list[str]]) -> tuple[list[str], list[str], list[str], list[str]]:
    """Pixels to half-block characters: the character, its colour and the colour behind it, and the shape alone (no colour)."""
    rows, fg, bg, mono = [], [], [], []
    for y in range(0, len(grid), 2):
        r, f, b, m = "", "", "", ""
        for x in range(len(grid[0])):
            top, low = grid[y][x], grid[y + 1][x]
            on_top, on_low = top not in ".w", low not in ".w"
            m += "█" if on_top and on_low else "▀" if on_top else "▄" if on_low else " "
            if top == "." and low == ".":
                r, f, b = r + " ", f + ".", b + "."
            elif top == low:
                r, f, b = r + "█", f + top, b + "."
            elif low == ".":
                r, f, b = r + "▀", f + top, b + "."
            elif top == ".":
                r, f, b = r + "▄", f + low, b + "."
            else:
                r, f, b = r + "▀", f + top, b + low
        rows.append(r), fg.append(f), bg.append(b), mono.append(m)
    return rows, fg, bg, mono


# Plain ASCII, for a terminal that cannot show the block characters: the arms and an eye that says the same as the pixels.
ARMS = {
    "welcome": ["\\\\\\       ///", " \\\\\\     /// ", "   \\\\.-.//   ", "    ( {e} )    ", "   //'-'\\\\   ", " ///     \\\\\\ ", "///       \\\\\\"],
    "compact": ["\\\\   //", " ( {e} ) ", "//   \\\\"],
    "micro": [">{e}<"],
}
EYES = {"idle": ["o", "-"], "thinking": ["o", "O", "o", "0"], "working": ["x", "+", "x", "+", "x", "+"], "learning": ["o", "."],
        "completed": ["^"], "waiting": [":", " "], "error": ["_"]}
EYE_KEY = {"waiting": "y", "error": "r", "completed": "5"}


def ascii_frame(size: str, visual: str, step: int) -> tuple[list[str], list[str]]:
    eyes = EYES[visual]
    e = eyes[step % len(eyes)]
    rows = [r.replace("{e}", e) for r in ARMS[size]]
    colours = []
    for y, row in enumerate(rows):
        c = ""
        for x, ch in enumerate(row):
            if ch == " ":
                c += "."
            elif ch == e and "{e}" in ARMS[size][y] and x == ARMS[size][y].index("{e}"):
                c += EYE_KEY.get(visual, "p")
            elif ch in "().-'":
                c += {"waiting": "y", "error": "r"}.get(visual, "a")
            else:
                c += mix((x + (len(rows) - 1 - y) * 2) / (len(row) + 2 * (len(rows) - 1)))
        colours.append(c)
    return rows, colours


def terminal(size: str, visual: str) -> dict:
    n = SIZES[size]
    frames = []
    for step in range(STEPS[visual]):
        grid, ms = frame(n, visual, step)
        rows, fg, bg, mono = cells(grid)
        text, colours = ascii_frame(size, visual, step)
        frames.append({"ms": ms, "unicode": rows, "fg": fg, "bg": bg, "mono": mono, "ascii": text, "ascii_fg": colours})
    return {"figure": "Loomi", "size": size, "visual": visual, "width": n, "height": n // 2,
            "ascii_width": len(frames[0]["ascii"][0]), "ascii_height": len(frames[0]["ascii"]), "loop": visual != "completed",
            "palette": KEYS, "frames": frames}


def files() -> dict[Path, str]:
    out = {}
    for visual in VISUALS:
        out[HERE / f"loomi-{visual}.svg"] = svg(visual, True)
        out[HERE / f"static/loomi-{visual}.svg"] = svg(visual, False)
        for size in SIZES:
            out[HERE / f"terminal/{size}/{visual}.json"] = json.dumps(terminal(size, visual), ensure_ascii=False, indent=1) + "\n"
    return out


def main() -> int:
    check = "--check" in sys.argv
    stale = []
    for path, text in files().items():
        if check:
            if not path.exists() or path.read_text() != text:
                stale.append(str(path.relative_to(ROOT)))
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    if stale:
        print("Not current, run python brand/loomi/make.py:\n  " + "\n  ".join(stale))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
