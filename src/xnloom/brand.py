"""The brand: name, maker, tagline, parts, GitHub, fonts and colours, from brand.json beside this file.

The same file is read by the interface (ui/src/brand.ts), the terminal interface and the desktop window (include_str!), and
checked against the app's metadata by tests/test_brand.py. Change the name or the tagline there, never in a component.
"""
import json
from pathlib import Path

BRAND: dict = json.loads((Path(__file__).with_name("brand.json")).read_text(encoding="utf-8"))

NAME: str = BRAND["name"]                 # always written in lower case: xnloom
COMPANY: str = BRAND["company"]
BYLINE: str = BRAND["byline"]             # "xnloom, by Xnett"
TAGLINE: str = BRAND["tagline"]
DESCRIPTION: str = BRAND["description"]
PARTS: dict[str, str] = BRAND["parts"]    # "desktop": "xnloom desktop", ...


def repository(which: str = "app") -> str:
    """The address of one of the product's repositories on GitHub."""
    github = BRAND["github"]
    return f"https://github.com/{github['organisation']}/{github['repositories'][which]}"
