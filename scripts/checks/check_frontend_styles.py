#!/usr/bin/env python3
"""
The panel's styles stay inside its design tokens and its Content Security Policy.

Lifted from OSaaS (`check_design_tokens.py` and `check_component_styles.py`, ADR 0003):

* every colour, radius, shadow and font size a template names is a token in
  `frontend/src/styles.css`. Tailwind emits nothing for a class it cannot resolve, so a
  misspelt token is an element that silently loses its border or background (OSaaS,
  2026-10-06: twenty screens);
* no component carries its own CSS: no `styles`/`styleUrl`, no `<style>` element, no static
  `style` attribute. Angular injects those at runtime as inline styles, which the panel's
  policy (`style-src 'self'`, backend/panel.py) refuses. Use Tailwind classes, `host: { class }`,
  a `[style.prop]` binding (CSSOM, which CSP does not govern), or styles.css.

Negative control: tests/test_check_frontend_styles.py adds a stock colour, an unknown token, a
component stylesheet and a static style attribute, and expects each reported.

Run: make check-frontend-styles
"""

import re
import sys
from pathlib import Path

from _repo import repo_from_argv

COLOR_PREFIXES = (
    "bg", "text", "border", "border-t", "border-b", "border-l", "border-r", "border-x",
    "border-y", "border-s", "border-e", "ring", "ring-offset", "divide", "outline", "fill",
    "stroke", "decoration", "caret", "from", "via", "to", "shadow", "placeholder",
)

# Values those prefixes take that are not colours.
NOT_COLOR = {
    "bg": {"fixed", "local", "scroll", "cover", "contain", "auto", "repeat", "no-repeat",
           "repeat-x", "repeat-y", "repeat-round", "repeat-space", "top", "bottom", "left",
           "right", "center", "none", "clip-border", "clip-padding", "clip-content",
           "clip-text", "origin-border", "origin-padding", "origin-content", "blend-normal",
           "left-top", "left-bottom", "right-top", "right-bottom"},
    "text": {"left", "center", "right", "justify", "start", "end", "wrap", "nowrap",
             "balance", "pretty", "ellipsis", "clip"},
    "border": {"solid", "dashed", "dotted", "double", "hidden", "none", "collapse",
               "separate", "x", "y", "t", "b", "l", "r", "s", "e"},
    "ring": {"inset"},
    "outline": {"none", "hidden", "solid", "dashed", "dotted", "double"},
    "divide": {"x", "y", "x-reverse", "y-reverse", "solid", "dashed", "dotted", "double",
               "none"},
    "decoration": {"solid", "double", "dotted", "dashed", "wavy", "from-font", "auto",
                   "clone", "slice"},
    "fill": {"none"},
    "stroke": {"none"},
    "shadow": {"none", "inner"},
}

STOCK_TEXT_SIZES = {"xs", "sm", "base", "lg", "xl", "2xl", "3xl", "4xl", "5xl", "6xl",
                    "7xl", "8xl", "9xl"}

CLASS_ATTRIBUTE = re.compile(r"""\bclass\s*=\s*"([^"]*)"|\[class\]\s*=\s*"([^"]*)\"""")
CLASS_BINDING = re.compile(r"""\[class\.([^\]\s=]+)\]""")
INLINE_TEMPLATE = re.compile(r"template\s*:\s*`([^`]*)`")
STRING_LITERAL = re.compile(r"""'([^'\n]*)'|`([^`]*)`""")


def tokens(styles: str, kind: str) -> set[str]:
    return set(re.findall(rf"--{kind}-([a-z0-9-]+?):", styles))


def utility(token: str) -> str:
    """`max-sm:hover:!bg-accent/30` → `bg-accent`."""
    depth, cut = 0, 0
    for index, char in enumerate(token):
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
        elif char == ":" and depth == 0:
            cut = index + 1
    base = token[cut:].strip("\"'>,;{}").lstrip("!").lstrip("-")
    return re.sub(r"/[\w.]+$", "", base)


def problem(name: str, palette: dict) -> str | None:
    COLORS, RADII, SHADOWS, TEXT_SIZES = (palette["colors"], palette["radii"],
                                          palette["shadows"], palette["text"])
    if "[" in name or "(" in name or "{" in name or "$" in name:
        return None
    match = re.fullmatch(r"rounded(?:-(?:t|b|l|r|s|e|tl|tr|bl|br|ss|se|es|ee))?(?:-(.+))?", name)
    if match:
        value = match.group(1)
        if value is None:
            return "a radius that is not a token (use rounded-control or rounded-card)"
        return None if value in RADII else f"radius `{value}` is not a --radius-* token"
    if name == "shadow":
        return "a shadow that is not a token (use shadow-card or shadow-raised)"
    for prefix in sorted(COLOR_PREFIXES, key=len, reverse=True):
        if not name.startswith(prefix + "-"):
            continue
        value = name[len(prefix) + 1:]
        if value[:1].isdigit() or value in NOT_COLOR.get(prefix, set()):
            return None
        if prefix == "ring-offset" or (prefix in {"outline", "ring"}
                                       and value.startswith("offset")):
            return None
        if prefix in {"border", "divide"} and re.fullmatch(r"[xytblrse](?:-\d+)?", value):
            return None
        if prefix == "text" and value in TEXT_SIZES:
            return None
        if prefix == "text" and value in STOCK_TEXT_SIZES:
            return f"stock font size `{name}` (use a --text-* step)"
        if prefix == "shadow" and value in SHADOWS:
            return None
        if prefix == "shadow" and value in {"xs", "sm", "md", "lg", "xl", "2xl"}:
            return f"stock shadow `{name}` (use shadow-card or shadow-raised)"
        if value in COLORS:
            return None
        return f"colour `{value}` is not a --color-* token"
    return None


def class_strings(path: Path, text: str):
    """(line, string) for every place in `text` that holds classes."""
    templates = []
    if path.suffix == ".ts":
        templates = list(INLINE_TEMPLATE.finditer(text))
        markup = [(match.start(1), match.group(1)) for match in templates]
    else:
        markup = [(0, text)]
    for offset, body in markup:
        for line, string in markup_class_strings(body):
            yield text.count("\n", 0, offset) + line, string
    if path.suffix == ".ts":
        # Class strings built in code: host classes, variant maps, computed classes.
        code = text
        for match in reversed(templates):
            blank = re.sub(r"[^\n]", " ", match.group(0))
            code = code[: match.start()] + blank + code[match.end():]
        for match in STRING_LITERAL.finditer(code):
            body = match.group(1) if match.group(1) is not None else match.group(2)
            if body and re.search(r"(?:^|\s)[\w:-]*(?:bg|text|border|rounded|shadow|ring)-", body):
                yield code.count("\n", 0, match.start()) + 1, body


def markup_class_strings(text: str):
    for match in CLASS_ATTRIBUTE.finditer(text):
        body = match.group(1) if match.group(1) is not None else match.group(2)
        line = text.count("\n", 0, match.start()) + 1
        if match.group(2) is not None:
            # A binding: only its string literals are classes.
            for literal in STRING_LITERAL.finditer(body):
                yield line, literal.group(1) or literal.group(2) or ""
        else:
            yield line, re.sub(r"\{\{.*?\}\}", " ", body)
    for match in CLASS_BINDING.finditer(text):
        yield text.count("\n", 0, match.start()) + 1, match.group(1)



DECORATOR_STYLES = re.compile(r"^\s*(styleUrls?|styles)\s*:", re.M)
STYLE_ELEMENT = re.compile(r"<style[\s>]", re.I)
STATIC_STYLE_ATTRIBUTE = re.compile(r"(?<![\w.\[-])style\s*=\s*[\"']")
STYLESHEET_SUFFIXES = {".css", ".scss", ".sass", ".less"}


def sources(app: Path):
    for path in sorted(app.rglob("*")):
        if path.is_file() and not path.name.endswith(".spec.ts"):
            yield path


def token_problems(repo: Path, app: Path, palette: dict):
    for path in sources(app):
        if path.suffix not in {".ts", ".html"}:
            continue
        text = path.read_text(errors="ignore")
        if path.suffix == ".ts" and not re.search(r"@(?:Component|Directive)\(", text):
            continue
        seen = set()
        for line, string in class_strings(path, text):
            for token in string.split():
                found = problem(utility(token), palette)
                if found and (line, token) not in seen:
                    seen.add((line, token))
                    yield f"{path.relative_to(repo).as_posix()}:{line}: `{token}`: {found}"


def style_problems(repo: Path, app: Path):
    for path in sources(app):
        name = path.relative_to(repo).as_posix()
        if path.suffix in STYLESHEET_SUFFIXES:
            yield f"{name}: a component stylesheet"
            continue
        if path.suffix not in {".ts", ".html"}:
            continue
        for number, line in enumerate(path.read_text(errors="ignore").splitlines(), start=1):
            if path.suffix == ".ts" and DECORATOR_STYLES.search(line):
                yield f"{name}:{number}: component styles in the decorator"
            if STYLE_ELEMENT.search(line):
                yield f"{name}:{number}: a <style> element in a template"
            if STATIC_STYLE_ATTRIBUTE.search(line):
                yield f"{name}:{number}: a static style attribute"


def main(argv=None) -> int:
    repo = repo_from_argv(argv)
    app = repo / "frontend" / "src" / "app"
    styles_path = repo / "frontend" / "src" / "styles.css"
    if not app.is_dir() or not styles_path.is_file():
        print("check-frontend-styles: no frontend/src/app or styles.css", file=sys.stderr)
        return 1
    styles = styles_path.read_text()
    palette = {
        "colors": tokens(styles, "color") | {"transparent", "current", "inherit"},
        "radii": tokens(styles, "radius") | {"full", "none"},
        "shadows": tokens(styles, "shadow"),
        "text": {name for name in tokens(styles, "text") if "--" not in name},
    }
    found = list(token_problems(repo, app, palette)) + list(style_problems(repo, app))
    if found:
        print("check-frontend-styles: classes that name no design token, or inline styles the "
              "panel's CSP refuses\n", file=sys.stderr)
        for offender in found:
            print(f"  {offender}", file=sys.stderr)
        return 1
    print("check-frontend-styles: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
