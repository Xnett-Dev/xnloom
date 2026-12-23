---
name: website
description: "Build a website or landing page that follows best practice: semantic HTML, accessibility, speed, SEO and security headers, with checks that prove it. For static sites and simple front ends."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.0"
  author: Xnett
  category: Web Development
  permissions: "read, edit, run"
  triggers: ["website", "web site", "webside", "nettside", "hjemmeside", "landing page", "homepage", "static site", "index.html", "seo", "accessibility", "wcag", "lighthouse", "meta description", "open graph"]
  references: "Own text, informed by the WHATWG HTML standard, WCAG 2.2 and the Open Graph protocol. Nothing copied."
---
# A website done properly

Start from `templates/index.html` and `templates/style.css` (load them with read_skill, file=...) unless the project has its own setup.

## Every page has
1. `<!doctype html>`, `<html lang="en">` (the page's real language), `<meta charset="utf-8">`,
   `<meta name="viewport" content="width=device-width, initial-scale=1">`.
2. A unique `<title>` (under 60 characters) and `<meta name="description">` (under 160) that say what the page is.
3. Landmarks: `header`, `nav`, `main` (exactly one), `footer`. Exactly one `h1`; headings go h1, h2, h3 without skipping a level.
4. Images: `alt` on every `img` (`alt=""` when it is only decoration), `width` and `height` so nothing jumps, `loading="lazy"` below the
   first screen.
5. Forms: every input has a `<label for=...>` (a placeholder is not a label), the right `type` (`email`, `tel`), `autocomplete`,
   `required` where needed. Buttons are `<button>`, links are `<a href>`. Never `div onclick`.
6. Link text says where it goes ("Opening hours", not "click here"). External links that open a new tab get `rel="noopener"`.
7. Contrast at least 4.5:1, focus is visible (never `outline: none` without a replacement), the page works with only a keyboard and at
   360 px wide. Respect `prefers-reduced-motion`.

## Speed
- No framework for a page that does not need one. CSS in one file in `head`; scripts at the end or with `defer`.
- Images in WebP or AVIF at the size shown; a hero picture at most about 200 KB. Fonts: system fonts, or one family with `font-display: swap`.

## SEO and sharing
- `<link rel="canonical">`, Open Graph (`og:title`, `og:description`, `og:image`), a `robots.txt` and a `sitemap.xml` for more than one page.
- Real text in HTML, not in pictures. Business facts (address, hours, phone) as text; JSON-LD `LocalBusiness` is a plus.

## Security (set by the web server, see reverse-proxy-tls)
HTTPS only with HSTS, `Content-Security-Policy` (start with `default-src 'self'`), `X-Content-Type-Options: nosniff`,
`Referrer-Policy: strict-origin-when-cross-origin`, `frame-ancestors 'none'`. Keep inline scripts and styles out so the CSP can stay strict.
Never put keys or passwords in front-end code: anyone can read it.

## Common mistakes
- Several `h1`, or headings picked for their size. Use CSS for size.
- `alt="image"` or a file name as alt text. Describe what the picture tells.
- Text in light grey on white; a fixed height that cuts text on a phone.
- A form that only works with JavaScript and says nothing when it fails.

## Verify before you say it is done
Run each check that is installed. When a check program is missing and `podman` does not work here either, do not install
packages or hunt for a way around it: finish the work, give the user the exact command to run, and say it was not run.
Read the files again and go through "Every page has" item by item. Then use the checkers that are installed (installing one is the
user's decision, so ask first):
- `html-validate index.html` or the W3C checker `vnu index.html` for HTML errors.
- `lighthouse URL --only-categories=accessibility,seo,best-practices,performance --chrome-flags="--headless"` and `axe URL`: read the
  failed audits, fix them, run again.
- Open the page at 360 px and wide; tab through it; the browser console must be empty.
Say which checks ran and which could not run. Never claim a score you did not measure.
