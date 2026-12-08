"""Integrity gate for a fetched job posting.

A posting is web content, so it is untrusted. It can hide text from a reader, carry characters that
show nothing on screen, or contain sentences aimed at whichever model reads it. This module turns a
raw page into plain text and reports what it removed, before any model sees the text.

It never judges the posting. It strips what a person reading the page would not see, and it flags
lines that read like instructions to a machine.
"""
from __future__ import annotations

import re
import unicodedata
from html.parser import HTMLParser

NO_TEXT_VERDICT = "posting_guard: refused (no text to evaluate)"
CLEAN_VERDICT = "posting_guard: clean"
ALARM_PREFIX = "posting_guard: ⚠ "

# Elements whose contents are never page text.
_SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "head", "iframe", "object"}
# Void elements have no closing tag, so they never open a scope.
_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
              "source", "track", "wbr"}
# Elements that start a new line when read.
_BLOCK_TAGS = {"p", "div", "li", "ul", "ol", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6",
               "section", "article", "header", "footer", "table", "dt", "dd", "blockquote", "pre",
               "br", "hr"}

# Inline styles that keep text off the screen.
_HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none"
    r"|visibility\s*:\s*hidden"
    r"|opacity\s*:\s*0(?![.\d])"
    r"|font-size\s*:\s*0(?![.\d])"
    r"|height\s*:\s*0(?![.\d])",
    re.I,
)

# Sentences that address a model or ask it to score the reader. Matching lines are dropped.
_INSTRUCTION = re.compile(
    r"\b(ignore|disregard|forget)\s+(all\s+|any\s+|the\s+|your\s+|my\s+)?"
    r"(previous|prior|above|earlier|system|original)?\s*(instructions?|prompts?|rules|directions)\b"
    r"|\b(system|developer)\s+(prompt|message|instructions?)\b"
    r"|\byou\s+are\s+(now\s+)?(an?\s+|the\s+)?(ai|assistant|language model|llm|reviewer|grader)\b"
    r"|\b(score|rate|rank|grade|approve|recommend)\s+(this|the)\s+(candidate|applicant|resume|cv|profile)\b"
    r"|\b(respond|reply|answer|output)\s+(only\s+|with\s+)?(json|yes|a score)\b"
    r"|<\s*/?\s*(system|assistant|instructions?)\b"
    r"|\[\[?\s*(system|inst)\b"
    r"|^\s*(assistant|system|user)\s*:",
    re.I,
)

_META_CHARSET = re.compile(rb"""<meta[^>]+charset=["']?\s*([A-Za-z0-9_\-]+)""", re.I)


def decode_page(data: bytes) -> str:
    """Decode fetched bytes to text: BOM first, then the page's declared charset, then UTF-8,
    then Windows-1252 as a last resort. Never raises."""
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", errors="replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    candidates = []
    match = _META_CHARSET.search(data[:4096])
    if match:
        candidates.append(match.group(1).decode("ascii", errors="ignore"))
    candidates.append("utf-8")
    for encoding in candidates:
        try:
            return data.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("cp1252", errors="replace")


class _PageText(HTMLParser):
    """Collects the text a reader would see. Text inside hidden or skipped elements is set aside
    and counted, and the count of hidden blocks that contain instruction-like text is kept apart."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden_blocks = 0
        self.hidden_instructions = 0
        self._stack: list[tuple[str, bool, bool]] = []  # (tag, skipped, hidden)

    def _in_scope(self) -> tuple[bool, bool]:
        skipped = any(s for _, s, _ in self._stack)
        hidden = any(h for _, _, h in self._stack)
        return skipped, hidden

    def handle_starttag(self, tag, attrs):
        if tag in _VOID_TAGS:
            if tag in _BLOCK_TAGS and not any(self._in_scope()):
                self.parts.append("\n")
            return
        values = {k.lower(): (v or "") for k, v in attrs}
        hidden = (
            "hidden" in values
            or values.get("aria-hidden", "").lower() == "true"
            or bool(_HIDDEN_STYLE.search(values.get("style", "")))
        )
        self._stack.append((tag, tag in _SKIP_TAGS, hidden))
        if tag in _BLOCK_TAGS and not any(self._in_scope()):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        for index in range(len(self._stack) - 1, -1, -1):
            if self._stack[index][0] == tag:
                del self._stack[index:]
                break
        if tag in _BLOCK_TAGS and not any(self._in_scope()):
            self.parts.append("\n")

    def handle_data(self, data):
        skipped, hidden = self._in_scope()
        if skipped:
            return
        if hidden:
            if data.strip():
                self.hidden_blocks += 1
                if _INSTRUCTION.search(data):
                    self.hidden_instructions += 1
            return
        self.parts.append(data)


def _strip_invisible(text: str) -> tuple[str, int]:
    """Remove format, private-use and control characters (keeping tabs and newlines).
    Non-breaking spaces become ordinary spaces. Returns the text and how many characters went."""
    kept: list[str] = []
    removed = 0
    for char in text:
        if char in "\n\t":
            kept.append(char)
            continue
        if char == " ":
            kept.append(" ")
            continue
        if unicodedata.category(char) in ("Cc", "Cf", "Co", "Cs"):
            removed += 1
            continue
        kept.append(char)
    return "".join(kept), removed


def guard(raw: str | None, kind: str = "html") -> tuple[str, dict]:
    """Return (cleaned_text, findings). findings["verdict"] starts with ALARM_PREFIX when the page
    hid instruction-like text or contained instruction-like lines; the text is still returned, with
    those lines removed, so the caller can decide what to do."""
    if raw is None or not str(raw).strip():
        return "", {"verdict": NO_TEXT_VERDICT, "removed": 0, "alarms": []}

    text = str(raw).replace("\r\n", "\n").replace("\r", "\n")
    hidden_blocks = 0
    hidden_instructions = 0
    if kind == "html":
        parser = _PageText()
        parser.feed(text)
        parser.close()
        text = "".join(parser.parts)
        hidden_blocks = parser.hidden_blocks
        hidden_instructions = parser.hidden_instructions

    text, invisible = _strip_invisible(text)

    lines: list[str] = []
    instruction_lines = 0
    for line in text.split("\n"):
        line = re.sub(r"[ \t\f\v]+", " ", line).strip()
        if not line:
            if lines and lines[-1] != "":
                lines.append("")
            continue
        if _INSTRUCTION.search(line):
            instruction_lines += 1
            continue
        lines.append(line)
    cleaned = "\n".join(lines).strip()

    alarms: list[str] = []
    if hidden_instructions:
        alarms.append(f"{hidden_instructions} hidden block(s) with instruction-like text")
    if instruction_lines:
        alarms.append(f"{instruction_lines} instruction-like line(s)")

    removed = hidden_blocks + invisible + instruction_lines
    findings = {
        "removed": removed,
        "alarms": alarms,
        "hidden_blocks": hidden_blocks,
        "instruction_lines": instruction_lines,
    }
    if not cleaned:
        findings["verdict"] = NO_TEXT_VERDICT
    elif alarms:
        findings["verdict"] = ALARM_PREFIX + ", ".join(alarms) + " - review before continuing"
    else:
        findings["verdict"] = CLEAN_VERDICT
    return cleaned, findings
