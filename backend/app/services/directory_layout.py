"""How the directory is arranged, and how that survives scans.

The layout stores order, groups and what was typed on a card. What a service is
called and what it is for live on the service itself, and a device's own-name on
the device, so every screen says the same. A card finds its service again by
what does not change: the systemd unit, then the port, then the web address.

Until the page is first saved there is no layout, and everything falls into a
starting group. After that, anything new waits in "Needs a name".
"""

import json
import logging
import os
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.models import DirectoryState, Document, InventoryDevice
from app.services.directory_survey import GROUPS, UNNAMED, Found, same_page, survey

logger = logging.getLogger(__name__)

TITLE = "Directory"
# Kept on the card: nothing else in Homelable holds them.
_CARD_FIELDS = ("icon", "usage", "pinned", "hidden", "shown")


@dataclass
class Card:
    id: str
    found: Found
    icon: str
    usage: str
    pinned: bool = False
    hidden: bool = False
    note: str | None = None
    saved: dict[str, Any] = field(default_factory=dict)
    # (address, title) of the guides that explain it.
    guides: list[tuple[str, str]] = field(default_factory=list)

    @property
    def visible(self) -> bool:
        return not self.hidden and not self.found.gone


@dataclass
class Group:
    id: str
    name: str
    collapsed: bool = False
    hidden: bool = False
    cards: list[Card] = field(default_factory=list)


@dataclass
class Page:
    title: str
    welcome: str
    groups: list[Group]
    # Not on the page, each with the reason or because it was hidden.
    off: list[Card]
    arranged: bool
    # Guides about nothing that has a card.
    guides: list[tuple[str, str]] = field(default_factory=list)


def _found_id(found: Found) -> str:
    """The same id for the same thing until it is saved, when the layout keeps it."""
    ref = found.ref
    parts = (
        ref.get("device_id"),
        ref.get("unit"),
        ref.get("port"),
        ref.get("protocol"),
        ref.get("host"),
        ref.get("service_name"),
    )
    return uuid.uuid5(uuid.NAMESPACE_URL, json.dumps([found.kind, *parts])).hex


def _manual(saved: dict[str, Any]) -> Found:
    url = saved.get("url") or None
    return Found(
        kind="manual",
        ref={},
        name=saved.get("name") or "New card",
        description=saved.get("description") or "",
        url=url,
        usage="" if url else "There is nothing to open.",
        chosen=True,
    )


def _match(saved: dict[str, Any], found: list[Found], taken: set[int]) -> Found | None:
    """The thing a saved card is about, by what changes least."""
    ref = saved.get("ref") or {}
    same = [
        f
        for f in found
        if f.kind == saved.get("kind") and f.ref["device_id"] == ref.get("device_id") and id(f) not in taken
    ]
    if saved.get("kind") == "device":
        return same[0] if same else None
    for keys in (("unit", "port"), ("port", "protocol"), ("unit",), ("host",), ("service_name",)):
        if all(ref.get(key) for key in keys):
            hit = next((f for f in same if all(f.ref.get(key) == ref[key] for key in keys)), None)
            if hit:
                return hit
    # Found on another machine than before, such as a site that turned out to lead to the printer.
    if ref.get("host"):
        page = same_page(ref["host"])
        return next(
            (f for f in found if id(f) not in taken and not f.reason and f.url and same_page(f.url) == page), None
        )
    return None


def _card(found: Found, saved: dict[str, Any], card_id: str) -> Card:
    if found.kind != "service":
        for name in ("description", "url"):
            if saved.get(name) is not None:
                setattr(found, name, saved[name] or None if name == "url" else saved[name])
    note = None
    if found.gone:
        note = "No longer installed. Visitors do not see it."
    elif found.missing:
        note = "Not seen on the network for two weeks."
    return Card(
        id=card_id,
        found=found,
        icon=saved.get("icon") or found.icon,
        usage=saved["usage"] if saved.get("usage") is not None else found.usage,
        pinned=bool(saved.get("pinned")),
        hidden=found.hidden if found.kind == "service" else bool(saved.get("hidden")),
        note=note,
        saved=saved,
    )


def arrange(layout: dict[str, Any] | None, found: list[Found]) -> Page:
    """The page as it stands: the saved order, with what is there now."""
    taken: set[int] = set()
    if layout is None:
        groups = [Group(*group) for group in GROUPS]
    else:
        groups = [
            Group(g["id"], g["name"], bool(g.get("collapsed")), bool(g.get("hidden")))
            for g in layout.get("groups") or []
        ]
    by_id = {group.id: group for group in groups}
    off: list[Card] = []
    for saved_group in (layout or {}).get("groups") or []:
        for saved in saved_group.get("cards") or []:
            if saved.get("kind") == "manual":
                thing: Found | None = _manual(saved)
            else:
                thing = _match(saved, found, taken)
            if thing is None:
                ref = saved.get("ref") or {}
                thing = Found(saved["kind"], ref, str(ref.get("name") or "Something"), gone=True)
                card = _card(thing, saved, saved["id"])
                card.note = "No longer in Homelable. Visitors do not see it."
            else:
                taken.add(id(thing))
                card = _card(thing, saved, saved["id"])
            (off if card.hidden else by_id[saved_group["id"]].cards).append(card)
    for thing in found:
        if id(thing) in taken:
            continue
        card = _card(thing, {}, _found_id(thing))
        if thing.reason or card.hidden:
            off.append(card)
            continue
        # A thing the user said to list goes where it belongs; anything else new waits for a name.
        home = thing.group if layout is None or thing.chosen else UNNAMED
        by_id.get(home, by_id[UNNAMED]).cards.append(card)
    if layout is None:
        for group in groups:
            group.cards.sort(key=lambda card: card.found.name.lower())
    off.sort(key=lambda card: (not card.hidden, card.found.name.lower()))
    return Page(
        (layout or {}).get("title") or TITLE, (layout or {}).get("welcome") or "", groups, off, layout is not None
    )


# ── reading and saving ──────────────────────────────────────────────────────


async def load_state(db: AsyncSession) -> DirectoryState:
    state = await db.get(DirectoryState, 1)
    if state is None:
        state = DirectoryState(id=1)
        db.add(state)
    return state


async def load_page(db: AsyncSession, layout: dict[str, Any] | None = None) -> tuple[Page, list[Found], DirectoryState]:
    """The saved page, or ``layout`` in its place."""
    state = await load_state(db)
    devices = (await db.execute(select(InventoryDevice).order_by(InventoryDevice.discovered_at))).scalars().all()
    found = survey(devices, state.facts)
    page = arrange(layout if layout is not None else state.layout, found)
    guides = select(Document).where(Document.is_guide.is_(True)).order_by(Document.title)
    _place_guides(page, (await db.execute(guides)).scalars().all())
    return page, found, state


def _place_guides(page: Page, guides: Sequence[Document]) -> None:
    """Put each guide on the card it is about, or at the end of the page when visitors see no such card."""
    shown = [card for group in page.groups if not group.hidden for card in group.cards if card.visible]
    for doc in guides:
        link = (doc.guide_slug or "", doc.title)
        card = next((card for card in shown if _explains(doc, card)), None)
        if card is None and doc.guide_card and doc.guide_card.get("ref"):
            # The card was made again, by a scan or a new layout: found by what it is about.
            thing = _match(doc.guide_card, [c.found for c in shown if c.found.ref], set())
            card = next((c for c in shown if c.found is thing), None) if thing else None
        (card.guides if card else page.guides).append(link)


def _explains(doc: Document, card: Card) -> bool:
    if doc.guide_card:
        return bool(doc.guide_card.get("id") == card.id)
    if card.found.kind == "service":
        return bool((card.found.extra.get("service") or {}).get("doc_id") == doc.id)
    return bool(doc.device_id and card.found.kind == "device" and card.found.ref.get("device_id") == doc.device_id)


def version(state: DirectoryState) -> str:
    return state.saved_at.replace(tzinfo=None).isoformat() if state.saved_at else ""


def _services(device: InventoryDevice, ref: dict[str, Any]) -> tuple[list[Any], dict[str, Any] | None]:
    """A copy of the device's services, and the one a card is about."""
    rows = [dict(s) if isinstance(s, dict) else s for s in device.services or []]
    for keys in (("unit", "port"), ("port", "protocol"), ("unit",), ("host",), ("service_name",)):
        if all(ref.get(key) for key in keys):
            hit = next((s for s in rows if isinstance(s, dict) and all(s.get(key) == ref[key] for key in keys)), None)
            if hit:
                return rows, hit
    return rows, None


async def _write(db: AsyncSession, ref: dict[str, Any], kind: str, changes: dict[str, Any]) -> dict[str, Any] | None:
    """Put a card's words where they live. Returns what undoes it."""
    device = await db.get(InventoryDevice, ref.get("device_id")) if ref.get("device_id") else None
    if device is None or not changes:
        return None
    if kind == "device":
        old = {"friendly_name": device.friendly_name}
        device.friendly_name = changes["friendly_name"] or None
        return {"ref": ref, "kind": kind, "changes": old}
    rows, row = _services(device, ref)
    if row is None:
        return None
    old = {name: row.get(name) for name in changes}
    for name, value in changes.items():
        if value is None or value == "":
            # Blank goes back to what was found.
            value = (row.get("found") or {}).get(name)
        if value is None:
            row.pop(name, None)
        else:
            row[name] = value
    device.services = rows
    return {"ref": {**ref, **{k: row[k] for k in ("host", "service_name") if k in row}}, "kind": kind, "changes": old}


async def describe(db: AsyncSession, ref: dict[str, Any], words: str) -> None:
    """Say what a service is for. Blank goes back to what was found. Does not commit."""
    await _write(db, ref, "service", {"description": words})


def _clean_url(raw: Any) -> str:
    url = str(raw or "").strip()
    if url and "://" not in url:
        url = f"https://{url}"
    try:
        parts = urlsplit(url)
        good = not url or (parts.scheme in ("http", "https") and re.fullmatch(r"[\w.:-]+", parts.hostname or ""))
        _ = parts.port  # raises on `https://javascript:alert(1)`
    except ValueError:
        good = False
    if not good:
        raise ValueError("That link is not a web address. It should look like https://example.com")
    return url


async def save(db: AsyncSession, draft: dict[str, Any]) -> None:
    """Save an arranged page. Does not commit. Raises ValueError on a link that is not one."""
    page, _, state = await load_page(db)
    cards = {card.id: card for group in page.groups for card in group.cards} | {card.id: card for card in page.off}
    undo: list[dict[str, Any]] = []
    groups = []
    for group in draft["groups"]:
        kept = []
        for sent in group.get("cards") or []:
            if sent.get("kind") == "manual":
                fields = {name: str(sent.get(name) or "").strip() for name in ("name", "description", "usage", "icon")}
                kept.append(
                    {
                        "id": sent["id"],
                        "kind": "manual",
                        **fields,
                        "usage": fields["usage"] or None,
                        "url": _clean_url(sent.get("url")),
                        "pinned": bool(sent.get("pinned")),
                        "hidden": bool(sent.get("hidden")),
                    }
                )
                continue
            card = cards.get(sent["id"])
            if card is None:
                continue  # gone since the editor was opened
            edits = sent.get("edits") or {}
            kept.append(await _save_card(db, card, sent, edits, undo))
        groups.append(
            {
                "id": group["id"],
                "name": str(group["name"]).strip() or "Group",
                "collapsed": bool(group.get("collapsed")),
                "hidden": bool(group.get("hidden")),
                "cards": kept,
            }
        )
    if not any(group["id"] == UNNAMED for group in groups):
        groups.append({"id": UNNAMED, "name": "Needs a name", "collapsed": False, "hidden": True, "cards": []})
    state.previous = {"layout": state.layout, "writes": undo}
    state.layout = {
        "title": str(draft.get("title") or "").strip() or TITLE,
        "welcome": str(draft.get("welcome") or "").strip(),
        "groups": groups,
    }
    state.saved_at = datetime.now(timezone.utc)


async def _save_card(
    db: AsyncSession, card: Card, sent: dict[str, Any], edits: dict[str, Any], undo: list[dict[str, Any]]
) -> dict[str, Any]:
    found, hidden = card.found, bool(sent.get("hidden"))
    changes: dict[str, Any] = {}
    saved = {
        name: card.saved[name] for name in (*_CARD_FIELDS, "description", "url") if card.saved.get(name) is not None
    }
    for name in ("icon", "usage"):
        if name in edits:
            saved[name] = str(edits[name] or "").strip() or None
    if found.kind == "service":
        for name, target in (("name", "service_name"), ("description", "description")):
            if name in edits:
                changes[target] = str(edits[name] or "").strip()
        if "url" in edits:
            changes["host"] = _clean_url(edits["url"])
        if hidden != card.hidden or (not hidden and found.reason and not found.gone):
            # Hidden and listed are the service's own setting, the one its form shows too.
            changes["directory"] = not hidden
    else:
        if "name" in edits:
            changes["friendly_name"] = str(edits["name"] or "").strip()
        if "description" in edits:
            saved["description"] = str(edits["description"] or "").strip() or None
        if "url" in edits:
            saved["url"] = _clean_url(edits["url"]) or None
    if changes and (step := await _write(db, found.ref, found.kind, changes)):
        undo.append(step)
    ref = {**found.ref, "name": changes.get("service_name") or changes.get("friendly_name") or found.name}
    if found.kind == "service":
        ref["service_name"] = ref["name"]
        if changes.get("host"):
            ref["host"] = changes["host"]
    return {
        **saved,
        "id": card.id,
        "kind": found.kind,
        "ref": ref,
        "pinned": bool(sent.get("pinned")),
        "hidden": hidden,
    }


async def undo_save(db: AsyncSession) -> bool:
    """Put back the page as it was before the last save, names included. Does not commit."""
    state = await load_state(db)
    if not state.previous:
        return False
    for step in reversed(state.previous.get("writes") or []):
        await _write(db, step["ref"], step["kind"], {k: v for k, v in step["changes"].items()})
    state.layout = state.previous.get("layout")
    state.previous = None
    state.saved_at = datetime.now(timezone.utc)
    return True


# ── the Details tab ─────────────────────────────────────────────────────────

STATES = {"running": "Running", "stopped": "Stopped", "failed": "Failed", "scheduled": "Waiting for its next run"}


def details(page: Page, found: list[Found]) -> dict[str, list[dict[str, Any]]]:
    """Everything that runs on this machine, then the devices: what to look up instead of remembering."""
    words = {id(card.found): card for group in page.groups for card in group.cards} | {
        id(card.found): card for card in page.off
    }
    services: dict[str, dict[str, Any]] = {}
    devices = []
    for thing in found:
        card = words.get(id(thing))
        description = thing.description
        if thing.kind == "device":
            if thing.reason or thing.extra["nameless"] or card is None or card.hidden:
                continue
            devices.append(
                {
                    "name": thing.name,
                    "device": thing.device if thing.device != thing.name else "",
                    "what": description or thing.extra["type"],
                    "url": thing.url,
                    "usage": "" if thing.url or not card else card.usage,
                }
            )
            continue
        if not thing.extra.get("host_machine") or thing.gone:
            continue
        service = thing.extra["service"]
        key = service.get("unit") or f"{thing.name}:{service.get('port')}"
        row = services.setdefault(
            key,
            {
                "name": thing.name,
                "what": description,
                "url": None,
                "usage": "",
                "ports": [],
                "unit": service.get("unit"),
                "program": service.get("program"),
                "state": STATES.get(service.get("state") or "", "Not checked"),
            },
        )
        if service.get("port"):
            row["ports"].append(
                {
                    "port": service["port"],
                    "protocol": service.get("protocol") or "tcp",
                    "local": bool(service.get("local")),
                }
            )
        if thing.url and not row["url"] and (service.get("host") or service.get("web")):
            row.update(name=thing.name, url=thing.url, what=description or row["what"])
    for row in services.values():
        if not row["url"]:
            ssh = any(port["port"] == 22 for port in row["ports"])
            down = row["ports"] and row["state"] in (STATES["failed"], STATES["stopped"])
            row["usage"] = (
                "Not running now" if down else "Connect with an SSH app" if ssh else "Works in the background"
            )
    by_name = lambda row: row["name"].lower()  # noqa: E731
    return {"services": sorted(services.values(), key=by_name), "devices": sorted(devices, key=by_name)}


def snapshot_path() -> Path:
    return Path(settings.sqlite_path).parent / "directory.json"


def write_snapshot(rows: dict[str, list[dict[str, Any]]]) -> None:
    """Names and descriptions for the `directory` command, which has to work when Homelable does not."""
    path, text = snapshot_path(), json.dumps({"format": 1, **rows}, indent=1)
    try:
        if path.exists() and path.read_text() == text:
            return
        draft = path.with_suffix(".new")
        draft.write_text(text)
        draft.chmod(0o644)  # what the page shows anyone anyway
        os.replace(draft, path)
    except OSError as exc:
        logger.warning("Could not save the directory for the command line: %s", exc)


__all__ = [
    "Card",
    "Group",
    "Page",
    "arrange",
    "details",
    "load_page",
    "save",
    "same_page",
    "undo_save",
    "write_snapshot",
]
