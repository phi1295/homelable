"""Turns pasted text and `.md` files from anywhere into private pages.

The text is somebody else's. It becomes words on a page and nothing more: it
cannot run, cannot publish itself, and cannot pass itself off as a page that
shows live facts.
"""

import re
from dataclasses import dataclass
from typing import Any

from app.services.doc_live import without_markers
from app.services.doc_template import RECORD_HEADINGS, TEMPLATE_GUIDE, TEMPLATE_RECORD
from app.services.doc_tree import parse_frontmatter

MAX_FILES = 100
MAX_CHARS = 1_000_000

_WRAPPED = re.compile(r"\A\s*(`{3,}|~{3,})(?:markdown|md)?[ \t]*\n(.*)\n\1[ \t]*\s*\Z", re.DOTALL | re.IGNORECASE)
_HEADING = re.compile(r"^#[ \t]+(.+?)[ \t]*#*[ \t]*$", re.MULTILINE)
_ANY_HEADING = re.compile(r"^#{1,4}[ \t]+(.+?)[ \t]*#*[ \t]*$", re.MULTILINE)


@dataclass
class Imported:
    title: str
    body: str
    template_id: str | None


def read(name: str, text: str) -> Imported:
    """One file, or one pasted text. Raises ValueError when there is nothing in it."""
    text = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    wrapped = _WRAPPED.match(text)
    # A chat often hands a whole document over inside one code box.
    if wrapped and not re.search(rf"^{re.escape(wrapped[1])}", wrapped[2], re.MULTILINE):
        text = wrapped[2]
    if not text.strip():
        raise ValueError("There is no text in it")
    if len(text) > MAX_CHARS:
        raise ValueError("It is too long for one page")
    body = without_markers(text)
    front = parse_frontmatter(body)
    return Imported(title=_title(name, front, body), body=body.strip("\n") + "\n", template_id=_template(front, body))


def _title(name: str, front: dict[str, Any], body: str) -> str:
    written = front.get("title")
    if isinstance(written, str) and written.strip():
        return written.strip()[:200]
    heading = _HEADING.search(re.sub(r"^(```+|~~~+).*?^\1", "", body, flags=re.DOTALL | re.MULTILINE))
    if heading:
        return re.sub(r"[*_`]+|\[([^\]]*)\]\([^)]*\)", r"\1", heading[1]).strip()[:200] or "Imported page"
    stem = re.sub(r"\.(md|markdown|txt)$", "", name.replace("\\", "/").rsplit("/", 1)[-1], flags=re.IGNORECASE)
    return re.sub(r"[-_]+", " ", stem).strip()[:200] or "Imported page"


def _template(front: dict[str, Any], body: str) -> str | None:
    if front.get("template") in (TEMPLATE_RECORD, TEMPLATE_GUIDE):
        return str(front["template"])
    headings = {heading.strip().lower() for heading in _ANY_HEADING.findall(body)}
    alike = sum(1 for heading in RECORD_HEADINGS if heading.lower() in headings)
    return TEMPLATE_RECORD if alike >= 4 else None
