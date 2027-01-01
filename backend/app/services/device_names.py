"""What a device is called, and who said so.

One rule: a name typed in Homelable fills a gap, and a name the *device itself*
announces replaces it. "Itself" is what counts — a DHCP request, mDNS or
NetBIOS comes from the device. Reverse DNS comes from whoever runs the DNS
server, so like a typed or pasted name it only fills a gap.

`InventoryDevice.announced_names` keeps the last name heard from each source,
so the choice between them is the same on every scan and a name does not flip
back and forth as different sources happen to answer.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import event, inspect, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.db.models import HeardName, InventoryDevice, RackDevice
from app.services.inventory_sync import ip_tokens
from app.services.mac_utils import normalize_mac

# Best first. "bonjour" is the name shown to people ("Living Room TV"); the
# other three are host names.
SOURCES = ("bonjour", "dhcp", "mdns", "netbios")
HOST_SOURCES = ("dhcp", "mdns", "netbios")
MAX_LENGTH = 120
HISTORY_KEEP = 30
# Every packet on the network can add a row here, so the table is bounded.
MAX_HEARD = 5000

_NOT_A_NAME = re.compile(
    r"^(?:localhost|unknown|none|null|\(none\)|\*+|-+|android-dhcp-\d+"
    r"|[0-9a-f]{8,}|(?:[0-9a-f]{2}[:_-]){5}[0-9a-f]{2}"
    r"|[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}|\d+(?:[.-]\d+){3})$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Heard:
    """One name, as one source gave it."""

    source: str
    name: str
    ip: str | None = None
    mac: str | None = None


def clean_name(raw: Any) -> str | None:
    """The name worth showing, or None for a placeholder, an address or a bare serial."""
    if not isinstance(raw, str):
        return None
    name = re.sub(r"\s+", " ", "".join(c if c.isprintable() else " " for c in raw)).strip().rstrip(".")
    bare = short_name(name)
    if not bare or _NOT_A_NAME.match(bare):
        return None
    return name[:MAX_LENGTH]


def short_name(name: str) -> str:
    """`printer.local` reads as `printer`; any other domain is part of the name."""
    return re.sub(r"\.local$", "", name, flags=re.IGNORECASE)


def _best(names: dict[str, Any], sources: Iterable[str]) -> str | None:
    return next((names[s]["name"] for s in sources if isinstance(names.get(s), dict) and names[s].get("name")), None)


def announce(device: InventoryDevice, source: str, raw: Any) -> bool:
    """Record a name the device announced and let it win. True when anything shown changed."""
    name = clean_name(raw)
    if name is None or source not in SOURCES:
        return False
    names = dict(device.announced_names or {})
    if (names.get(source) or {}).get("name") != name:
        names[source] = {"name": name, "at": datetime.now(timezone.utc).isoformat()}
        device.announced_names = names

    changed = False
    host = _best(names, HOST_SOURCES)
    # `nas` and `nas.local` are one name; the longer one also works as an address.
    if host and short_name(host).lower() != short_name(device.hostname or "").lower():
        device.hostname = host
        changed = True
    shown = short_name(_best(names, SOURCES) or name)
    # An importer (Proxmox, Zigbee…) names its devices on purpose: only fill those.
    if shown != device.label and not (device.ieee_address and device.label):
        if _typed(device, device.label):
            # The device's own name is the truth; the user's stays beside it, for reference.
            device.friendly_name = device.label
        device.label = shown
        changed = True
    return changed


def _typed(device: InventoryDevice, name: str | None) -> bool:
    """Whether someone chose this name, as opposed to a device, a DNS server or Homelable itself."""
    if not clean_name(name) or name == "device":
        return False
    heard = [entry.get("name") for entry in (device.announced_names or {}).values() if isinstance(entry, dict)]
    heard += [entry.get("new") for entry in device.name_history or [] if entry.get("source") in SOURCES]
    heard.append(device.hostname)
    return short_name(str(name)).lower() not in {short_name(h).lower() for h in heard if h}


async def recover_typed_names(db: AsyncSession) -> int:
    """Put back names that were typed before they were kept beside the announced one. Does not commit."""
    found = 0
    for device in (await db.execute(select(InventoryDevice))).scalars():
        if device.friendly_name or device.ieee_address:
            continue
        for entry in device.name_history or []:
            old = entry.get("old")
            # A dot means a DNS name, which nobody types as what they call a thing.
            if entry.get("source") in SOURCES and old and "." not in old and _typed(device, old):
                device.friendly_name = old
                found += 1
                break
    return found


def fill(device: InventoryDevice, raw: Any) -> bool:
    """Give a nameless device a name that did not come from the device."""
    name = clean_name(raw)
    if name is None:
        return False
    changed = False
    if not device.hostname and " " not in name:
        device.hostname = name
        changed = True
    if not device.label:
        device.label = short_name(name)
        changed = True
    return changed


async def _devices(db: AsyncSession) -> list[InventoryDevice]:
    return list(
        (await db.execute(select(InventoryDevice).where(InventoryDevice.status != "hidden"))).scalars().all()
    )


def _match(devices: list[InventoryDevice], ip: str | None, mac: str | None) -> list[InventoryDevice]:
    """By MAC, which a device keeps; by address only where no MAC says otherwise."""
    if mac:
        found = [d for d in devices if normalize_mac(d.mac) == mac]
        if found:
            return found
    if not ip:
        return []
    return [d for d in devices if ip in ip_tokens(d.ip) and not (mac and d.mac)]


async def apply_heard(db: AsyncSession, heard: Iterable[Heard]) -> int:
    """Name the devices these came from. Does not commit. Returns how many changed."""
    devices = await _devices(db)
    changed: set[str] = set()
    for item in heard:
        for device in _match(devices, item.ip, normalize_mac(item.mac)):
            if announce(device, item.source, item.name):
                changed.add(device.id)
    return len(changed)


async def mark_seen(db: AsyncSession, mac: str) -> None:
    """A device that just joined the network is not missing, whether or not anything checks on it."""
    for device in _match(await _devices(db), None, mac):
        device.last_seen = datetime.now(timezone.utc)


async def apply_remembered(db: AsyncSession) -> int:
    """Name devices found by a scan after their DHCP request was heard. Does not commit."""
    remembered = {row.mac: row for row in (await db.execute(select(HeardName))).scalars()}
    if not remembered:
        return 0
    changed = 0
    for device in await _devices(db):
        row = remembered.get(normalize_mac(device.mac) or "")
        # Once only: a name typed since then stands until the device speaks again.
        if row is not None and "dhcp" not in (device.announced_names or {}):
            changed += announce(device, "dhcp", row.name)
    return changed


async def remember(db: AsyncSession, mac: str, name: str, ip: str | None) -> None:
    """Keep a DHCP name for a device no scan has found yet. Does not commit."""
    row = await db.get(HeardName, mac)
    if row is None:
        count = len((await db.execute(select(HeardName.mac).limit(MAX_HEARD))).all())
        if count >= MAX_HEARD:
            return
        row = HeardName(mac=mac, name=name)
        db.add(row)
    row.name, row.ip, row.heard_at = name, ip or row.ip, datetime.now(timezone.utc)


# ── a pasted list ───────────────────────────────────────────────────────────

_MAC = re.compile(r"(?i)\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b")
_IP = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


def parse_list(text: str) -> list[tuple[str | None, str | None, str]]:
    """(ip, mac, name) from lines in any order: a router page, a CSV, a hand-made list."""
    out: list[tuple[str | None, str | None, str]] = []
    for line in text.splitlines()[:5000]:
        mac, ip = _MAC.search(line), _IP.search(line)
        if not mac and not ip:
            continue
        rest = _IP.sub("\t", _MAC.sub("\t", line))
        parts = [part.strip(" \"'") for part in re.split(r"[\t,;|]+", rest)]
        name = next((part for part in parts if clean_name(part)), None)
        if name:
            out.append((ip.group(0) if ip else None, normalize_mac(mac.group(0)) if mac else None, name))
    return out


async def import_list(db: AsyncSession, text: str) -> dict[str, int]:
    """Fill names from a pasted list. A device that has a name keeps it. Does not commit."""
    entries = parse_list(text)
    devices = await _devices(db)
    named = already = unknown = 0
    for ip, mac, name in entries:
        found = _match(devices, ip, mac)
        if not found:
            unknown += 1
        elif any([fill(device, name) for device in found]):
            named += 1
        else:
            already += 1
    return {"read": len(entries), "named": named, "already_named": already, "not_found": unknown}


# ── history ─────────────────────────────────────────────────────────────────


@event.listens_for(Session, "before_flush")
def _record_renames(session: Session, *_: Any) -> None:
    """Note every change of the shown name, whichever screen, scan or import made it."""
    for device in session.dirty:
        if not isinstance(device, InventoryDevice):
            continue
        state = inspect(device).attrs
        if not any(state[f].history.has_changes() for f in ("label", "friendly_name", "hostname")):
            continue

        def before(field: str, state: Any = state) -> Any:
            history = state[field].history
            return history.deleted[0] if history.deleted else (None if history.added else state[field].value)

        old = before("label") or before("friendly_name") or before("hostname")
        new = device.label or device.friendly_name or device.hostname
        if old == new:
            continue
        names = device.announced_names or {}
        said = {s: names[s]["name"] for s in SOURCES if isinstance(names.get(s), dict) and names[s].get("name")}
        source = next((s for s, name in said.items() if new in (name, short_name(name))), "homelable")
        entry = {"at": datetime.now(timezone.utc).isoformat(), "old": old, "new": new, "source": source}
        device.name_history = [entry, *(device.name_history or [])][:HISTORY_KEEP]
        if old and new:
            # A rack keeps its own copy of the name for its label strip.
            for mount in session.execute(
                select(RackDevice).where(RackDevice.device_id == device.id, RackDevice.label == old)
            ).scalars():
                mount.label = new
