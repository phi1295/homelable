"""Live facts inside a document.

A body does not hold a copy of what the inventory knows. It holds a marker —

    <!-- live:device-info -->

— and whoever shows the document puts the current facts in its place. The
device row stays the only copy, so the canvas, the inventory and the document
cannot disagree.

Files that leave the app (the zip export, the git backup) must read on their
own, so there the marker is *expanded*: the facts follow it, closed by
`<!-- /live:device-info -->`. Whatever comes back in is *collapsed* again, so a
stored body never carries a copy whichever way it arrived.
"""

import json
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from sqlalchemy import event, inspect, select
from sqlalchemy.orm import Session

from app.db.models import Document, InventoryDevice
from app.services import doc_search
from app.services.doc_reconcile import split_blocks
from app.services.doc_template import (
    _PROMPT,
    FRONTMATTER_VERSION,
    _guess_subnet,
    block_device_info,
    block_hardware,
    block_properties,
    block_rack,
    cell,
    device_name,
    render_frontmatter,
    service_url,
)
from app.services.doc_tree import slugify

_OPEN = re.compile(r"^[ \t]*<!-- live:([a-z-]+) -->[ \t]*$")
_CLOSE = re.compile(r"^[ \t]*<!-- /live:([a-z-]+) -->[ \t]*$")
_FENCE = re.compile(r"^[ \t]*(```+|~~~+)")
_FRONT = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.DOTALL)


# Links that only mean something inside the app.
_APP_LINK = re.compile(r"\[([^\]\n]*)\]\(#(?:doc|service)=[^)\s]*\)")


def _service_ref(service: dict[str, Any]) -> str:
    """Names one service in a link, for a page not written yet."""
    fields = ("port", "protocol", "host", "path", "service_name")
    return quote(json.dumps({key: service[key] for key in fields if service.get(key) not in (None, "")}), safe="")


def _live_services(device: Any, *, pages: Any = (), **_: Any) -> str:
    services = [s for s in (getattr(device, "services", None) or []) if isinstance(s, dict)]
    if not services:
        return ""
    host = getattr(device, "ip", None) or getattr(device, "hostname", None)
    lines = ["| Service | Port | Address | Category |", "|---|---|---|---|"]
    for service in services:
        port = service.get("port")
        url = service_url(service, host)
        name = cell(service.get("service_name") or "Service")
        target = f"doc={service['doc_id']}" if service.get("doc_id") in pages else f"service={_service_ref(service)}"
        columns = (
            f"[{name}](#{target})",
            cell(f"{port}/{service.get('protocol') or 'tcp'}" if port else None),
            f"<{url}>" if url else cell(None),
            cell(service.get("category")),
        )
        lines.append("| " + " | ".join(columns) + " |")
    return "\n".join(lines)


def _live_network(device: Any, *, connections: list[str] | None = None, **_: Any) -> str:
    rows = [
        ("Subnet", _guess_subnet(getattr(device, "ip", None))),
        ("Connected to", ", ".join(connections or []) or None),
    ]
    return "\n".join(["| | |", "|---|---|", *(f"| {label} | {cell(value)} |" for label, value in rows)])


def _live_notes(device: Any, **_: Any) -> str:
    return (getattr(device, "notes", None) or "").strip()


_STATES = {
    "running": "Running",
    "stopped": "Stopped",
    "failed": "Failed. It tried to run and could not.",
    "scheduled": "Waiting for its next scheduled run",
    "removed": "No longer installed",
}


def _live_service(device: Any, *, service: dict[str, Any] | None = None, pages: Any = (), **_: Any) -> str:
    if not service:
        return ""
    host = getattr(device, "ip", None) or getattr(device, "hostname", None) or service.get("_ip")
    url = service_url(service, host)
    port = service.get("port")
    where = f"{port}/{service.get('protocol') or 'tcp'}" if port else None
    if where and service.get("local"):
        where += " (only from the machine itself)"
    machine = cell(device_name(device) if device is not None else service.get("_device"))
    page = pages.get(device.id) if device is not None and isinstance(pages, dict) else None
    rows = [
        ("What it is", cell(service.get("description"))),
        ("Address", f"<{url}>" if url else cell(None)),
        ("Runs on", f"[{machine}](#doc={page})" if page else machine),
        ("Status", cell(_STATES.get(service.get("state") or ""))),
        ("Port", cell(where)),
        ("Service", cell(service.get("unit") or service.get("program"))),
        ("Folder", cell(service.get("folder"))),
    ]
    if device is None:
        rows.insert(0, ("Note", "No longer in the inventory. These are the last known details."))
    always = ("What it is", "Address", "Runs on")
    shown = [(name, value) for name, value in rows if name in always or value != cell(None)]
    return "\n".join(["| | |", "|---|---|", *(f"| {name} | {value} |" for name, value in shown)])


def _live_commands(_device: Any, *, service: dict[str, Any] | None = None, **_: Any) -> str:
    unit = (service or {}).get("unit")
    if not unit or not re.fullmatch(r"[\w@.:-]+", unit):
        return ""
    name = unit.removesuffix(".service")
    rows = [
        ("Restart it", f"sudo systemctl restart {name}"),
        ("Stop it", f"sudo systemctl stop {name}"),
        ("Start it", f"sudo systemctl start {name}"),
        ("See if it is running", f"systemctl status {name}"),
        ("See its latest messages", f"journalctl -u {name} -n 50"),
    ]
    return "\n".join(["| | |", "|---|---|", *(f"| {what} | `{command}` |" for what, command in rows)])


# An empty string means "nothing recorded"; the page words that itself.
LIVE_BLOCKS: dict[str, Callable[..., str]] = {
    "device-info": block_device_info,
    "hardware": block_hardware,
    "rack": block_rack,
    "properties": block_properties,
    "services": _live_services,
    "network": _live_network,
    "notes": _live_notes,
    "service": _live_service,
    "service-commands": _live_commands,
}


def marker(name: str) -> str:
    return f"<!-- live:{name} -->"


def _scan(body: str) -> list[tuple[str, str | None, str | None]]:
    """Each line as (line, opened block, closed block); a marker inside a code fence is just text."""
    out: list[tuple[str, str | None, str | None]] = []
    fence: str | None = None
    for line in (body or "").split("\n"):
        fenced = _FENCE.match(line)
        if fence is not None:
            if fenced and fenced.group(1)[0] == fence[0] and len(fenced.group(1)) >= len(fence):
                fence = None
            out.append((line, None, None))
            continue
        if fenced:
            fence = fenced.group(1)
            out.append((line, None, None))
            continue
        opened, closed = _OPEN.match(line), _CLOSE.match(line)
        out.append(
            (
                line,
                opened.group(1) if opened and opened.group(1) in LIVE_BLOCKS else None,
                closed.group(1) if closed and closed.group(1) in LIVE_BLOCKS else None,
            )
        )
    return out


def live_names(body: str) -> list[str]:
    """The live blocks a body asks for, in order, each once."""
    return list(dict.fromkeys(name for _, name, _ in _scan(body) if name))


def is_live(body: str | None) -> bool:
    return "<!-- live:" in (body or "") and bool(live_names(body or ""))


def collapse(body: str) -> str:
    """Drop the facts an export wrote between a marker and its closing marker.

    A marker nobody closed keeps everything after it: that text is the user's.
    """
    if "<!-- /live:" not in (body or ""):
        return body or ""
    lines = _scan(body)
    out: list[str] = []
    index = 0
    while index < len(lines):
        line, opened, closed = lines[index]
        if opened:
            end = None
            for ahead in range(index + 1, len(lines)):
                if lines[ahead][1]:
                    break
                if lines[ahead][2] == opened:
                    end = ahead
                    break
            out.append(marker(opened))
            index = (end if end is not None else index) + 1
            continue
        if not closed:
            out.append(line)
        index += 1
    return "\n".join(out)


def expand(body: str, blocks: dict[str, str]) -> str:
    """The body as a file that reads on its own, facts written after each marker."""
    if not blocks or not is_live(body):
        return body or ""
    out: list[str] = []
    for line, opened, _ in _scan(collapse(body)):
        out.append(line)
        if opened:
            facts = _APP_LINK.sub(r"\1", blocks.get(opened) or "_Nothing recorded._")
            out += ["", facts, "", f"<!-- /live:{opened} -->"]
    return "\n".join(out)


def freeze(body: str, blocks: dict[str, str]) -> str:
    """The body with its facts written in for good, for a page that loses its device."""
    names = "|".join(LIVE_BLOCKS)
    text = expand(body, blocks)
    return re.sub(rf"^<!-- /?live:(?:{names}) -->\n\n?|\n\n?<!-- /live:(?:{names}) -->$", "", text, flags=re.MULTILINE)


def without_markers(body: str) -> str:
    """The body with its markers gone and any facts between them kept as plain text."""
    return "\n".join(line for line, opened, closed in _scan(body) if not opened and not closed)


def render_live_blocks(body: str, device: Any, context: dict[str, Any]) -> dict[str, str]:
    return {name: LIVE_BLOCKS[name](device, **context) for name in live_names(body)}


def render_live_document(device: Any, *, created: str) -> str:
    """The page a device starts with: live facts, and room for what only the user knows."""
    # No title and no type here: both are facts, read from the device.
    front = render_frontmatter(
        {
            "homelable": FRONTMATTER_VERSION,
            "device": getattr(device, "id", None),
            "tags": [],
            "criticality": "medium",
            "review_every": "6m",
            "created": created,
        }
    )
    parts = [front, "", "> _One line: what this device is for. Replace this quote._", "", "## Device Information", ""]
    for name in ("device-info", "hardware", "rack", "properties"):
        parts += [marker(name), ""]
    parts += ["## Services", "", marker("services"), "", "## Network", "", marker("network"), ""]
    parts += ["## Configuration", "", _PROMPT, "", "## How to", ""]
    for heading in ("Start / stop", "Back up", "Update"):
        parts += [f"### {heading}", "", _PROMPT, ""]
    parts += ["## If it breaks", "", _PROMPT, "", "## Notes", "", marker("notes"), ""]
    return "\n".join(parts)


def is_service_page(body: str | None) -> bool:
    return "service" in live_names(body or "")


def render_service_document(service: dict[str, Any], *, created: str) -> str:
    """The page a service starts with."""
    front = render_frontmatter(
        {"homelable": FRONTMATTER_VERSION, "tags": [], "review_every": "6m", "created": created}
    )
    parts = [front, "", "## At a glance", "", marker("service"), ""]
    for heading in ("Signing in", "Settings and where they are"):
        parts += [f"## {heading}", "", _PROMPT, ""]
    parts += ["## How to", "", marker("service-commands"), ""] if service.get("unit") else ["## How to", ""]
    for heading in ("Update", "Back up"):
        parts += [f"### {heading}", "", _PROMPT, ""]
    parts += ["## If it breaks", "", _PROMPT, "", "## Notes", "", _PROMPT, ""]
    return "\n".join(parts)


# ── converting a page that holds a copy ─────────────────────────────────────

_SECTIONS = {
    "Device Information": "device-info",
    "Hardware": "hardware",
    "Physical location": "rack",
    "Properties": "properties",
    "Services": "services",
    "Network": "network",
}
_FACT_KEYS = ("title", "type")
_KEPT = "**Your earlier changes to this section**"


def _lines(block: Any) -> list[str]:
    return [line.rstrip() for line in block.lines[1:]] if block is not None else []


def _bullet(line: str) -> str:
    """A two-column table row reads as a bullet once it leaves its table."""
    match = re.fullmatch(r"\|\s*((?:\\.|[^|\\])+?)\s*\|\s*((?:\\.|[^|\\])*?)\s*\|", line)
    return f"- **{match.group(1)}** — {match.group(2)}" if match else line


def _own_lines(name: str, current: list[str], generated: set[str]) -> list[str]:
    """What the user wrote in a generated section, i.e. everything the generator did not."""
    if name == "services":
        groups: list[list[str]] = [[]]
        for line in current:
            if line.startswith("### "):
                groups.append([])
            groups[-1].append(line)
        kept: list[str] = []
        for group in groups:
            changed = [line for line in group if line.strip() and line not in generated]
            if not changed:
                continue
            # Its heading says which service the text is about, changed or not.
            if group[0].startswith("### ") and group[0] not in changed:
                changed.insert(0, group[0])
            first, *rest = changed
            kept += ["", first, "", *rest] if first.startswith("### ") else ["", *changed]
        return kept
    own = [line for line in current if line.strip() and line not in generated]
    if name in ("device-info", "properties"):
        own = [_bullet(line) for line in own]
    return own


def make_live(body: str, *, baseline: str | None, generated: str, title: str, notes: str | None = None) -> str:
    """Swap the copied facts of a page for live ones, keeping every line the user wrote.

    `baseline` is what the generator wrote, so a line that differs from it is
    the user's. Without one the fresh `generated` text stands in, and a fact
    that merely went stale is kept too: too much is recoverable, too little is not.
    """
    body = collapse(body)
    front_match = _FRONT.match(body)
    front = front_match.group(0) if front_match else ""
    if front:
        front = "\n".join(
            line for line in front.split("\n") if not any(line.startswith(f"{key}:") for key in _FACT_KEYS)
        )
    content = body[front_match.end():] if front_match else body

    source = {block.heading: block for block in split_blocks(baseline or generated)}
    found = False
    out: list[str] = []
    for block in split_blocks(content):
        if block.level == 1 and block.heading in (title, device_title(baseline)):
            # The page already shows its name; a second copy could only go stale.
            rest = "\n".join(block.lines[1:]).strip("\n")
            out += [rest, ""] if rest else []
            continue
        name = _SECTIONS.get(block.heading or "")
        if block.heading == "Notes" and _is_copy_of(block, notes):
            out += [block.lines[0], "", marker("notes"), ""]
            continue
        if name is None:
            out.append("\n".join(block.lines))
            continue
        found = True
        current = _lines(block)
        generated_lines = set(_lines(source.get(block.heading)))
        if name == "network":
            # The prompts are the user's checklist; only the two facts go live.
            facts = ("- **Subnet / VLAN**", "- **Connected to**")
            generated_lines = {line for line in generated_lines if line.startswith(facts)}
        own = _own_lines(name, current, generated_lines)
        out += [block.lines[0], "", marker(name), ""]
        if own:
            out += [*([] if name == "network" else [_KEPT, ""]), "\n".join(own).strip("\n"), ""]
    text = "\n".join(out)
    if not found:
        text = "\n".join(
            ["## Device Information", "", marker("device-info"), "", "## Services", "", marker("services"), "", text]
        )
    return front + ("\n" if front and not text.startswith("\n") else "") + text.rstrip("\n") + "\n"


def _is_copy_of(block: Any, notes: str | None) -> bool:
    """Whether a Notes section holds the device's own notes and nothing else."""
    text = "\n".join(line for line in _lines(block) if not line.startswith("<!--")).strip()
    recorded = "\n".join(line.rstrip() for line in (notes or "").splitlines()).strip()
    return text == (recorded or "_Anything worth remembering about this device._")


def device_title(body: str | None) -> str | None:
    """The name a generated body opened with."""
    match = re.search(r"^# (.+)$", body or "", re.MULTILINE)
    return match.group(1).strip() if match else None


# ── the name is a fact too ──────────────────────────────────────────────────

_NAME_FIELDS = ("label", "friendly_name", "hostname", "ip")


@event.listens_for(Session, "before_flush")
def _titles_follow_devices(session: Session, *_: Any) -> None:
    """Name a live page after its device, whichever screen, import or scan renamed it or moved the page."""
    renamed = {
        row.id
        for row in session.dirty
        if isinstance(row, InventoryDevice)
        and any(inspect(row).attrs[name].history.has_changes() for name in _NAME_FIELDS)
    }
    moved = [
        row
        for row in session.dirty
        if isinstance(row, Document) and row.device_id and inspect(row).attrs.device_id.history.has_changes()
    ]
    docs = {doc.id: doc for doc in moved}
    if renamed:
        for doc in session.execute(select(Document).where(Document.device_id.in_(renamed))).scalars():
            docs[doc.id] = doc
    for row in session.dirty:
        if isinstance(row, InventoryDevice) and (
            row.id in renamed or inspect(row).attrs.services.history.has_changes()
        ):
            _service_pages_follow(session, row)
    for doc in docs.values():
        device = session.get(InventoryDevice, doc.device_id) if doc.device_id else None
        if device is None or not is_live(doc.body) or doc.title == device_name(device):
            continue
        _rename(session, doc, device_name(device))


def _service_pages_follow(session: Session, device: InventoryDevice) -> None:
    """Name each service's page after it, and keep its last details for when it is gone."""
    for service in device.services or []:
        doc = session.get(Document, service["doc_id"]) if isinstance(service, dict) and service.get("doc_id") else None
        if doc is None or not is_service_page(doc.body):
            continue
        last = {**service, "_device": device_name(device), "_ip": device.ip}
        if doc.facts_snapshot != last:
            doc.facts_snapshot = last
        name = service.get("service_name")
        if name and name != doc.title:
            _rename(session, doc, name)


def _rename(session: Session, doc: Document, name: str) -> None:
    base, slug, suffix = slugify(name), slugify(name), 2
    siblings = Document.parent_id.is_(None) if doc.parent_id is None else Document.parent_id == doc.parent_id
    taken = set(session.execute(select(Document.slug).where(siblings, Document.id != doc.id)).scalars())
    while slug in taken:
        slug, suffix = f"{base}-{suffix}", suffix + 1
    doc.title, doc.slug = name, slug
    doc_search.retitle(session, doc.id, name)
