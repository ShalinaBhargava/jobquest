"""A deliberately tiny markdown renderer.

The agent emits headings, bullets, bold and inline code; prep guides add numbered lists,
fenced code and `>` callouts. Pulling in a full markdown library would still be overkill.
Everything is HTML-escaped first, which matters because part of this text is written by an LLM.

Like real markdown, text is wrapped for the file, not for the screen: consecutive lines are one
paragraph (or one list item), and a blank line starts the next.
"""
from __future__ import annotations

import html
import re

_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITALIC = re.compile(r"(?<!\*)\*([^*]+?)\*(?!\*)")
_CODE = re.compile(r"`([^`]+?)`")
_BULLET = re.compile(r"^[-*+]\s+(.*)$")
_NUMBERED = re.compile(r"^\d+[.)]\s+(.*)$")
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_QUOTE = re.compile(r"^>\s?(.*)$")


def _inline(text: str) -> str:
    text = html.escape(text)
    text = _CODE.sub(r'<code class="k">\1</code>', text)
    text = _BOLD.sub(r"<strong>\1</strong>", text)
    text = _ITALIC.sub(r"<em>\1</em>", text)
    return text


def _code_block(lines: list[str]) -> str:
    return '<pre class="code"><code>' + html.escape("\n".join(lines)) + "</code></pre>"


def render(md: str | None) -> str:
    if not md:
        return ""

    out: list[str] = []
    in_list: str | None = None      # "ul" or "ol"
    code: list[str] | None = None   # lines of an open fenced block
    block: list[str] = []           # the paragraph, item or callout being collected
    kind = ""                       # what block holds: "p", "li" or "callout"

    def flush() -> None:
        nonlocal block, kind
        if block:
            text = _inline(" ".join(block))
            out.append({"li": f"<li>{text}</li>", "callout": f'<p class="callout">{text}</p>'}.get(kind, f"<p>{text}</p>"))
        block = []
        kind = ""

    def close_list() -> None:
        nonlocal in_list
        flush()
        if in_list:
            out.append(f"</{in_list}>")
            in_list = None

    def open_list(list_kind: str) -> None:
        nonlocal in_list
        flush()
        if in_list != list_kind:
            close_list()
            out.append(f"<{list_kind}>")
            in_list = list_kind

    for raw in md.splitlines():
        line = raw.rstrip()
        stripped = line.strip()

        # Inside a fence nothing is markdown, and indentation matters.
        if stripped.startswith("```"):
            if code is None:
                close_list()
                code = []
            else:
                out.append(_code_block(code))
                code = None
            continue
        if code is not None:
            code.append(line)
            continue

        if not stripped:
            close_list()
            continue

        heading = _HEADING.match(stripped)
        if heading:
            close_list()
            level = min(len(heading.group(1)) + 1, 6)  # shift down so page h1 stays unique
            out.append(f"<h{level}>{_inline(heading.group(2))}</h{level}>")
            continue

        bullet = _BULLET.match(stripped)
        if bullet:
            open_list("ul")
            block, kind = [bullet.group(1)], "li"
            continue

        numbered = _NUMBERED.match(stripped)
        if numbered:
            open_list("ol")
            block, kind = [numbered.group(1)], "li"
            continue

        quote = _QUOTE.match(stripped)
        if quote:
            if kind != "callout":
                close_list()
                block, kind = [], "callout"
            block.append(quote.group(1))
            continue

        # Anything else continues the block above it: a wrapped paragraph, or the rest of a
        # list item written on the next line.
        if kind in ("li", "p", "callout"):
            block.append(stripped)
            continue
        close_list()
        block, kind = [stripped], "p"

    if code is not None:  # an unclosed fence still shows its code
        out.append(_code_block(code))
    close_list()
    return "\n".join(out)
