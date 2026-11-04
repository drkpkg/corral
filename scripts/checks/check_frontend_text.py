#!/usr/bin/env python3
"""
No template carries words of its own: every word the panel shows is a message (ADR 0019).

A template reads `t().area.key`; the words live in `frontend/src/app/core/i18n/messages/`, in
`es` and `en`. This check reads every component template (inline `template:` and `.html`) and
reports:

* a text node with a word in it, once interpolations (`{{ ... }}`) and the control flow
  (`@if (...) {`, `} @else {`, `@for`, `@let`, `@switch`, `@case`, `@default`, `@empty`) are
  taken out;
* a static label-like attribute (`placeholder`, `title`, `aria-label`, `alt`, `label`,
  `heading`) with a word in it. A bound one (`[placeholder]="t().x"`) is the way to write it.

A word is two letters in a row. Not words: symbols and figures (`+`, `−`, `·`, `⚠`, `—`, `%`),
an acronym (`CPU`, `SPICE`), a dotted or slashed key (`boot.autostart`, `/etc/hosts`), and the
product's name. Machine text is marked, as docs/design.md asks, and is not checked: inside
`<code>`, `<kbd>`, `<samp>` or `<pre>`, or an element with `translate="no"` or `font-mono`.

Negative control: tests/test_check_frontend_text.py adds a text node and a static placeholder,
and expects each reported.

Run: make check-frontend-text
"""

import re
import sys
from pathlib import Path

from _repo import repo_from_argv

INLINE_TEMPLATE = re.compile(r"template\s*:\s*`([^`]*)`")
WORD = re.compile(r"[^\W\d_]{2,}")
LABEL_ATTRIBUTES = {"placeholder", "title", "aria-label", "alt", "label", "heading"}
STATIC_ATTRIBUTE = re.compile(r"""(?<![\w.\[(*#@-])([a-z][\w-]*)\s*=\s*"([^"]*)\"""")
BLOCK = re.compile(r"@(?:if|for|switch|case|defer|placeholder|loading|error)\b|@else\s+if\b")
BARE_BLOCK = re.compile(r"@(?:else|default|empty)\b")
LET = re.compile(r"@let\s+[^;]*;")
KEY = re.compile(r"[\w#/.:\[\]-]*[./:#\[\]-][\w#/.:\[\]-]*")
NAMES = {"corral"}
MACHINE_TAGS = {"code", "kbd", "samp", "pre"}
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source",
             "track", "wbr"}
TAG_NAME = re.compile(r"</?\s*([\w:-]+)")


def strip_parens(text: str, start: int) -> int:
    """The index after the balanced `( ... )` that starts at or after `start`."""
    index = text.find("(", start)
    if index < 0:
        return start
    depth = 0
    for position in range(index, len(text)):
        if text[position] == "(":
            depth += 1
        elif text[position] == ")":
            depth -= 1
            if depth == 0:
                return position + 1
    return len(text)


def without_control_flow(text: str) -> str:
    text = LET.sub(" ", text)
    out, index = [], 0
    while True:
        match = BLOCK.search(text, index)
        if not match:
            out.append(text[index:])
            break
        out.append(text[index:match.start()])
        index = strip_parens(text, match.end())
    text = BARE_BLOCK.sub(" ", "".join(out))
    return text.replace("{", " ").replace("}", " ")


def split_markup(template: str):
    """(offset, text) for each text node and (offset, tag) for each tag, quotes respected."""
    index, length = 0, len(template)
    while index < length:
        if template.startswith("<!--", index):
            end = template.find("-->", index)
            index = length if end < 0 else end + 3
            continue
        if template[index] == "<":
            quote, position = None, index + 1
            while position < length:
                char = template[position]
                if quote:
                    if char == quote:
                        quote = None
                elif char in "\"'":
                    quote = char
                elif char == ">":
                    break
                position += 1
            yield "tag", index, template[index:position + 1]
            index = position + 1
            continue
        end = template.find("<", index)
        end = length if end < 0 else end
        yield "text", index, template[index:end]
        index = end


def interpolations_out(text: str) -> str:
    return re.sub(r"\{\{.*?\}\}", " ", text, flags=re.S)


def words(text: str) -> list[str]:
    text = KEY.sub(" ", text)
    return [w for w in WORD.findall(text) if not w.isupper() and w not in NAMES]


def machine(tag: str, name: str) -> bool:
    if name in MACHINE_TAGS or re.search(r'\btranslate\s*=\s*"no"', tag):
        return True
    classes = re.search(r'(?<![\w\[.-])class\s*=\s*"([^"]*)"', tag)
    return bool(classes and "font-mono" in classes.group(1).split())


def problems_in(template: str):
    """(offset, message) for each word a template carries of its own."""
    open_tags: list[tuple[str, bool]] = []
    for kind, offset, chunk in split_markup(template):
        if kind == "text":
            if any(exempt for _, exempt in open_tags):
                continue
            found = words(without_control_flow(interpolations_out(chunk)))
            if found:
                yield offset, f"text `{' '.join(found)}`"
            continue
        name_match = TAG_NAME.match(chunk)
        name = name_match.group(1).lower() if name_match else ""
        if chunk.startswith("</"):
            while open_tags:
                if open_tags.pop()[0] == name:
                    break
            continue
        for match in STATIC_ATTRIBUTE.finditer(chunk):
            attribute, value = match.group(1), match.group(2)
            if attribute in LABEL_ATTRIBUTES and words(interpolations_out(value)):
                yield offset + match.start(), f"static {attribute}=\"{value}\""
        if name and name not in VOID_TAGS and not chunk.rstrip(">").rstrip().endswith("/"):
            open_tags.append((name, machine(chunk, name)))


def templates(path: Path, text: str):
    if path.suffix == ".html":
        yield 0, text
        return
    for match in INLINE_TEMPLATE.finditer(text):
        yield match.start(1), match.group(1)


def main(argv=None) -> int:
    repo = repo_from_argv(argv)
    app = repo / "frontend" / "src" / "app"
    if not app.is_dir():
        print("check-frontend-text: no frontend/src/app", file=sys.stderr)
        return 1
    found = []
    for path in sorted(app.rglob("*")):
        if path.suffix not in {".ts", ".html"} or path.name.endswith(".spec.ts"):
            continue
        text = path.read_text(errors="ignore")
        if path.suffix == ".ts" and "@Component(" not in text:
            continue
        for start, template in templates(path, text):
            for offset, message in problems_in(template):
                line = text.count("\n", 0, start + offset) + 1
                found.append(f"{path.relative_to(repo).as_posix()}:{line}: {message}")
    if found:
        print("check-frontend-text: words in templates that are not messages (ADR 0019)\n",
              file=sys.stderr)
        for offender in found:
            print(f"  {offender}", file=sys.stderr)
        return 1
    print("check-frontend-text: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
