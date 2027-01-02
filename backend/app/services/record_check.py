"""Which services on this machine nobody has written down yet, and which records are not finished.

A record belongs to a service when its title names it, or when the owner says
so. The owner can also say that a service needs none.
"""

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.db.models import Document
from app.services import directory_layout
from app.services.directory_survey import Found
from app.services.doc_template import HEADING_HELP, RECORD_HEADINGS
from app.services.doc_tree import keeps_every_version

# Parts of the operating system: nobody built them, so nobody needs to rebuild them.
_SYSTEM = re.compile(
    r"^(?:systemd-.*|sshd?|avahi-daemon|cups(?:-browsed)?|dbus.*|networkmanager.*|networking|wpa_supplicant|bluetooth|"
    r"hciuart|cron|anacron|rsyslog|getty.*|serial-getty.*|polkit|udisks2|modemmanager|dhcpcd|dnsmasq-base|ntp|chrony.*|"
    r"rpcbind|rpc-.*|nfs-.*|smbd|nmbd|winbind|triggerhappy|alsa-.*|apt-.*|dpkg-.*|man-db|logrotate|fstrim|e2scrub.*|"
    r"rpi-.*|raspi-.*|user@.*|packagekit|lightdm|colord|accounts-daemon|rtkit-daemon|keyboard-setup|console-setup)$",
    re.IGNORECASE,
)
_EMPTY = re.compile(r"(?:unknown|tbd|todo|not known|to do|…|-|)[.!]?", re.IGNORECASE)


def _squashed(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _names(title: str, service: str) -> bool:
    """Whether a page called `title` is about a service called `service`."""
    title, service = _squashed(title), _squashed(service)
    if not title or not service:
        return False
    short, long = sorted((title, service), key=len)
    return title == service or (len(short) >= 5 and short in long)


def _plain(text: str) -> str:
    return re.sub(r"^\s*(?:\d+\.|[-*>])\s+|[*_`]+", "", text).strip()


_HINTS = {_plain(line) for hint in HEADING_HELP.values() for line in hint.split("\n")}


def gaps(body: str) -> list[str]:
    """The sections of a record that say nothing yet."""
    written: dict[str, bool] = {}
    section: str | None = None
    fence = ""
    for line in (body or "").split("\n"):
        mark = re.match(r"\s*(`{3,}|~{3,})", line)
        if mark and (not fence or mark[1].startswith(fence)):
            fence = "" if fence else mark[1]
        heading = None if fence or mark else re.match(r"(#{1,2})\s+(.+?)\s*#*\s*$", line)
        if heading:
            section = _plain(heading[2]).lower()
            written.setdefault(section, False)
        elif section is not None:
            words = _plain(re.sub(r"^#+\s+", "", line))
            if fence or (words and words not in _HINTS and not _EMPTY.fullmatch(words)):
                written[section] = True
    return [heading for heading in RECORD_HEADINGS if not written.get(heading.lower())]


def _services(found: list[Found]) -> dict[str, dict[str, Any]]:
    """What runs on this machine, one entry for each thing however many ports it has."""
    out: dict[str, dict[str, Any]] = {}
    for thing in found:
        if thing.kind != "service" or not thing.extra.get("host_machine") or thing.gone:
            continue
        service = thing.extra["service"]
        unit = service.get("unit")
        row = out.setdefault(
            unit or _squashed(thing.name) or str(service.get("port")),
            {"names": [], "name": thing.name, "what": "", "unit": unit, "ports": [], "url": None, "ref": thing.ref},
        )
        row["names"].append(thing.name)
        row["what"] = row["what"] or thing.description
        if thing.url and not row["url"]:
            row.update(url=thing.url, name=thing.name, ref=thing.ref, what=thing.description or row["what"])
        if service.get("port") and service["port"] not in row["ports"]:
            row["ports"].append(service["port"])
    return out


async def check(db: AsyncSession) -> dict[str, Any]:
    _page, found, state = await directory_layout.load_page(db)
    said = state.records or {}
    docs = (await db.execute(select(Document).where(Document.kind != "folder"))).scalars().all()
    by_id = {doc.id: doc for doc in docs}
    records = [doc for doc in docs if keeps_every_version(doc)]
    services = []
    for key, row in _services(found).items():
        answer = said.get(key) or {}
        linked = [by_id[doc_id] for doc_id in answer.get("docs") or [] if doc_id in by_id]
        unit = (row["unit"] or "").removesuffix(".service")
        about = linked or [doc for doc in records if any(_names(doc.title, name) for name in (*row["names"], unit))]
        services.append(
            {
                "key": key,
                **{field: row[field] for field in ("name", "what", "unit", "ports", "url")},
                "records": [{"id": doc.id, "title": doc.title} for doc in about],
                "linked": bool(linked),
                "skip": bool(answer.get("skip", bool(unit and _SYSTEM.match(unit)))),
            }
        )
    return {
        "services": sorted(services, key=lambda row: str(row["name"]).lower()),
        "unfinished": [
            {"id": doc.id, "title": doc.title, "gaps": missing}
            for doc in sorted(records, key=lambda doc: doc.title.lower())
            if (missing := gaps(doc.body or ""))
        ],
    }


async def answer(db: AsyncSession, key: str, changes: dict[str, Any]) -> bool:
    """Keep what the owner said about one service. False when there is no such service. Does not commit."""
    _page, found, state = await directory_layout.load_page(db)
    row = _services(found).get(key)
    if row is None:
        return False
    said = {**((state.records or {}).get(key) or {})}
    if "document_id" in changes:
        said["docs"] = [changes["document_id"]] if changes["document_id"] else []
    if changes.get("skip") is not None:
        said["skip"] = changes["skip"]
    state.records = {**(state.records or {}), key: said}
    flag_modified(state, "records")
    if changes.get("description") is not None:
        await directory_layout.describe(db, row["ref"], changes["description"].strip())
    return True
