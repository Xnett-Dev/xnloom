---
name: web-development
description: "Build or fix web pages and web apps: structure, layout, accessibility, speed and browser errors."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.1"
  author: Xnett
  category: Web Development
  permissions: "read, edit, run"
  triggers: ["html", "css", "react", "javascript", "typescript", "frontend", "web page", "website", "responsive"]
---
# Web development

- Use the right element before ARIA: `button`, `a`, `label`, `nav`, headings in order. Everything works with the keyboard and shows where the focus is.
- Layout with grid and flex, sizes in `rem`, `min-width: 0` where long text breaks a column. Start from the narrow screen; try 360 px and a wide one.
- Every view has four states: loading, empty, error, and full. Say in the error what the user can do.
- Keep state where it is used. Compute what can be computed. Effects are for things outside the component, and they clean up after themselves.
- Text from users or an API is text, never HTML. If it must be HTML, clean it with a known library.
- Speed: size and format of images, less JavaScript at the start, no layout shift (give images their size). Measure before and after.
- Contrast at least 4.5:1 for text, and never colour alone to carry meaning. Respect `prefers-reduced-motion`.

Faults: first the browser's console and network list, then the element's computed styles. Finish by opening the page: look at it, click through it, and
check that the console is empty.
