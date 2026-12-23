# xnloom brand

**xnloom, by Xnett.** Your models. Your memory. Your intelligence.

Xnett is the company and the main brand; xnloom is its product. Everything below comes from one file,
[`src/xnloom/brand.json`](../src/xnloom/brand.json). The program, the interface (`ui/src/brand.ts`), the terminal interface
and the window (`brand.rs`) read it, and `tests/test_brand.py` checks that the app's metadata and logo files agree with it.
To change the name, the tagline or a colour, change it there.

## The name

| Use | Written |
|---|---|
| The product | xnloom |
| The parts | xnloom desktop · xnloom core · xnloom harness · xnloom skills · xnloom CLI · xnloom TUI · xnloom server · xnloom model profiles |
| With the maker | xnloom, by Xnett |
| The command | `xnloom` |

The name is always lower case, also at the start of a sentence and in titles. Do not write it in any other case. Technical
names stay as they are: the `XNLOOM_*` environment variables, the package `xnloom` and the app id `org.xnett.xnloom`.

## Logo files

| File | Use |
|---|---|
| `xnloom-mark.svg`, `xnloom-mark-512.png` | the mark alone: icons, avatars, small places |
| `xnloom-logo-on-dark.svg`, `xnloom-logo-on-light.svg` | mark and wordmark side by side |
| `xnloom-wordmark-on-dark.svg`, `xnloom-wordmark-on-light.svg` | the wordmark alone, where the mark is shown beside it already |
| `xnloom-banner.svg`, `xnloom-banner.png` | mark, wordmark, tagline and maker, 1280 × 640; also GitHub's social preview |

The mark is the blue, woven X. Its four strands keep their gradients; do not recolour, outline or rotate it, and give it
room of at least a quarter of its width on every side.

The wordmark is drawn as outlines, so it looks the same without the font. `brand/make.py` draws every SVG from `brand.json`
and the fonts the interface ships (needs fonttools, brotli and uharfbuzz; `npm ci` in `ui/` first), and
`(cd ui && node ../brand/render.mjs)` draws the PNG files. `python brand/make.py --check` says whether the files are current.

## Loomi

Loomi, xnloom's mascot, has its own files, states and rules of use in [`loomi/`](loomi/README.md). It is added beside the mark,
never instead of it.

## Typography

| Where | Font |
|---|---|
| The wordmark | Space Grotesk, weight 700 (600 at small sizes such as the menu and the title bar), letter spacing -0.04em, lower case |
| The interface | Inter: compact, weights 400, 500 and 600 |
| Terminal and code | JetBrains Mono |

All three are under the SIL Open Font License 1.1 and are shipped with the interface (fontsource). The wordmark is white or
off-white on dark, near-black on light, without glow, shadow or a gradient. A part of the product after the name ("desktop")
follows in Inter 500 in the accent colour: at the title bar's small size Space Grotesk spaces its letters unevenly in the
Linux window.

## Colours

| Name | Value | Use |
|---|---|---|
| Background | `#0a0a0a` | dark surfaces, the banner |
| Ink on dark | `#f2f1ee` | the wordmark on dark |
| Ink on light | `#0b0d12` | the wordmark on light |
| Accent | `#35b7f3` | the tagline, a part's name, links |
| Muted | `#8e9196` | descriptions |
| Faint | `#696d73` | "BY XNETT" |
| Mark | `#0530c8` → `#1150f0` → `#19a9ff` → `#1cc4ff` | the mark's gradients only |

The interface's own colours (themes black, dark, light) are those of `ui/src/styles.css`.
