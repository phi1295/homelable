"""Draws a guide: a page its owner opened to visitors, who never sign in.

Everything else in Documentation is private, so this module decides what of a
page leaves it. Settings at the top, hidden comments and the device's own notes
do not. A link leads somewhere only if visitors can go there: a web address, an
uploaded file, or another guide.
"""

import re
import secrets
from collections.abc import Mapping, Sequence
from html import escape
from pathlib import Path
from typing import Any

from markdown_it import MarkdownIt
from markdown_it.token import Token
from mdit_py_plugins.footnote import footnote_plugin
from mdit_py_plugins.tasklists import tasklists_plugin

from app.services.doc_live import live_names, marker
from app.services.doc_reconcile import split_blocks
from app.services.doc_template import HEADING_HELP

_DATA = Path(__file__).parent.parent / "data"
_STYLE = "".join((_DATA / name).read_text(encoding="utf-8") for name in ("directory.css", "guide.css"))

_FRONT = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.DOTALL)
# Code first, so a comment shown as an example stays; then comments, closed or not.
_COMMENT = re.compile(
    r"^(?P<fence>[ \t]*(?P<mark>`{3,}|~{3,})[^\n]*\n.*?(?:^[ \t]*(?P=mark)[`~]*[ \t]*$|\Z))"
    r"|(?P<code>(?P<ticks>`+)(?!`)[^\n]*?(?<!`)(?P=ticks)(?!`))"
    r"|<!--.*?(?:-->|\Z)",
    re.DOTALL | re.MULTILINE,
)
_WIKI = re.compile(r"\[\[([^\[\]|\n]+)(?:\|([^\[\]\n]+))?\]\]")
_PROMPT_LINE = re.compile(
    r"^[ \t]*(?:>[ \t]*|\d+\.[ \t]+|[-*][ \t]+)?_(?:…|One line: what this [^_\n]*)_[ \t]*$", re.MULTILINE
)
_FILE = re.compile(r"/api/v1/media/[0-9a-f]{32}\.(?:png|jpg|webp|svg|pdf)")
_PICTURE = re.compile(r"/api/v1/media/[0-9a-f]{32}\.(?:png|jpg|webp|svg)")

# The live facts visitors may see, and the rows of them that are about looking after the device, not using it.
_OPEN_FACTS = {
    "device-info": "About this device",
    "hardware": "Hardware",
    "services": "What runs on it",
    "network": "Network",
    "service": "Details",
}
_PRIVATE_ROWS = re.compile(
    r"^\| (?:MAC|IEEE|OS|Status check|First discovered|Folder|Service|Your name for it|Connected to) \|.*\n?",
    re.MULTILINE,
)
_APP_LINK = re.compile(r"\[([^\]\n]*)\]\(#(?:doc|service)=[^)\s]*\)")


def _bare(line: str) -> str:
    """A line's words, without its list number or slant."""
    return re.sub(r"^[ \t]*(?:\d+\.[ \t]+|[-*][ \t]+)?", "", line).strip(" \t_*")


# A template's hints, where nobody has written yet. They are for the writer.
_HINTS = {_bare(line) for hint in HEADING_HELP.values() for line in hint.split("\n")}


def public_text(body: str) -> str:
    """The words of a page, without its settings, hidden comments and unfilled prompts."""
    text = _FRONT.sub("", body or "", count=1)
    names = live_names(text)
    # Markers are comments too: set aside the ones that stand for facts.
    nonce = secrets.token_hex(8)
    for name in names:
        text = re.sub(rf"^[ \t]*{re.escape(marker(name))}[ \t]*$", f"\n@@{nonce}:{name}@@\n", text, flags=re.MULTILINE)
    text = _COMMENT.sub(lambda m: m.group(0) if m["fence"] or m["code"] else "", text)
    text = "\n".join(line for line in _PROMPT_LINE.sub("", text).split("\n") if _bare(line) not in _HINTS)
    for name in names:
        text = text.replace(f"@@{nonce}:{name}@@", marker(name))
    return text


def _renderer(guides: Mapping[str, str]) -> MarkdownIt:
    """`guides` maps a page's id and its title in lower case to its public address."""
    md = MarkdownIt("commonmark", {"html": False, "linkify": True}).enable(["table", "strikethrough", "linkify"])
    md.use(footnote_plugin).use(tasklists_plugin, enabled=True)
    setattr(md, "validateLink", lambda _url: True)  # noqa: B010  # judged below, where a bad one can become text
    md.linkify.set({"fuzzy_link": False, "fuzzy_email": False})

    def words(text: str) -> str:
        out, at = "", 0
        for link in _WIKI.finditer(text):
            out += escape(text[at : link.start()])
            target, label = link[1].strip(), (link[2] or "").strip()
            slug = guides.get(target.removeprefix("doc:")) or guides.get(target.lower())
            named = label or (target if not re.match(r"(?:doc|device|node|design):", target) else "")
            if slug:
                out += f'<a href="{escape(slug)}">{escape(named or "this guide")}</a>'
            else:
                out += escape(named)
            at = link.end()
        return re.sub(r"&lt;br\s*/?&gt;", "<br>", out + escape(text[at:]))

    def text_rule(tokens: Sequence[Token], index: int, *_: Any) -> str:
        return words(tokens[index].content)

    def image_rule(tokens: Sequence[Token], index: int, *_: Any) -> str:
        token = tokens[index]
        source, alt = str(token.attrs.get("src") or ""), token.content
        if not _PICTURE.fullmatch(source):
            return escape(alt)  # a picture from elsewhere would tell that site who reads this
        return f'<img src="{escape(source)}" alt="{escape(alt)}" loading="lazy">'

    rules: dict[str, Any] = getattr(md.renderer, "rules")  # noqa: B009
    rules["text"] = text_rule
    rules["image"] = image_rule
    rules["table_open"] = lambda *_: '<div class="wide"><table>\n'
    rules["table_close"] = lambda *_: "</table></div>\n"
    md.core.ruler.push("safe_links", lambda state: _safe_links(state.tokens, guides))
    return md


def _safe_links(tokens: list[Token], guides: Mapping[str, str]) -> None:
    for token in tokens:
        bad: list[bool] = []
        for child in token.children or []:
            if child.type == "link_open":
                href = str(child.attrs.get("href") or "")
                page = re.fullmatch(r"#doc=([\w-]+)", href)
                if page and page[1] in guides:
                    child.attrs["href"] = guides[page[1]]
                    bad.append(False)
                    continue
                good = bool(
                    re.match(r"(?:https?://|mailto:|tel:)", href, re.IGNORECASE)
                    or _FILE.fullmatch(href)
                )
                bad.append(not good)
                if not good:
                    child.tag, child.attrs = "span", {}
            elif child.type == "link_close" and bad and bad.pop():
                child.tag = "span"


def _facts(name: str, text: str) -> str:
    """Live facts, folded away: there for whoever wants them."""
    if name not in _OPEN_FACTS or not text:
        return ""
    text = _APP_LINK.sub(r"\1", _PRIVATE_ROWS.sub("", text))
    table = _renderer({}).render(text)
    # A table of two unnamed columns has nothing to head them with.
    table = re.sub(r"<thead>\s*<tr>\s*(?:<th[^>]*></th>\s*)+</tr>\s*</thead>", "", table)
    if "<td" not in table:
        return ""
    return f"<details><summary>{_OPEN_FACTS[name]}</summary>{table}</details>"


def content_html(title: str, body: str, blocks: Mapping[str, str], guides: Mapping[str, str]) -> str:
    text = public_text(body)
    parts = []
    for block in split_blocks(text):
        # The page already has its name at the top.
        if block.level == 1 and (block.heading or "").strip().lower() == title.strip().lower():
            parts.append("\n".join(block.lines[1:]))
        else:
            parts.append("\n".join(block.lines))
    text = "\n".join(parts)
    nonce = secrets.token_hex(8)
    names = live_names(text)
    for name in names:
        text = re.sub(rf"^[ \t]*{re.escape(marker(name))}[ \t]*$", f"\nlive{nonce}{name}\n", text, flags=re.MULTILINE)
    html = _renderer(guides).render(text)
    html = _NOTE_BOX.sub(_note_box, html)
    for name in names:
        shown = _facts(name, blocks.get(name, ""))
        html = html.replace(f"<p>live{nonce}{name}</p>", shown).replace(f"live{nonce}{name}", "")
    return _without_empty_sections(html)


_NOTE_BOX = re.compile(r"(<blockquote>\s*<p>)\[!(\w+)\]\s*")


def _note_box(match: re.Match[str]) -> str:
    return f'<blockquote><b class="kind">{match[2].capitalize()}</b>{match[1].removeprefix("<blockquote>").strip()}'


_EMPTY_SECTION = re.compile(
    r'<h([1-6])>(?:(?!</h\1>).)*</h\1>\s*(?=<h[12]>|<hr class="footnotes-sep"|\Z)', re.DOTALL
)


def _without_empty_sections(html: str) -> str:
    """Drop a heading with nothing under it, as one whose facts stay private would be."""
    return _EMPTY_SECTION.sub("", html)


def page_html(title: str, content: str, *, updated: str = "") -> tuple[str, str]:
    """A whole page, and the Content-Security-Policy that goes with it. No script at all."""
    nonce = secrets.token_urlsafe(16)
    name = escape(title)
    foot = f"<footer>{escape(updated)}</footer>" if updated else ""
    html = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">'
        f'<link rel="icon" href="data:,"><title>{name}</title><style nonce="{nonce}">{_STYLE}</style></head>'
        f'<body><main class="guide"><nav><a href="../">← Directory</a></nav><h1>{name}</h1>'
        f'<div class="text">{content}</div>{foot}</main></body></html>'
    )
    policy = (
        f"default-src 'none'; img-src 'self' data:; style-src 'nonce-{nonce}'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )
    return html, policy
