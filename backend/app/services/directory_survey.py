"""What could be on the directory: every service and device, each with a card or the reason it has none.

Pure reading. How the cards are arranged is `directory_layout`, and how they
are drawn is `directory`.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from app.db.models import InventoryDevice
from app.services.device_names import short_name
from app.services.doc_template import device_name, device_type, service_url
from app.services.host_services import GENERIC_NAME, PROXIES, friendly
from app.services.inventory_sync import ip_tokens

UNNAMED = "unnamed"
# (id, name, collapsed, hidden from visitors)
GROUPS = (
    ("everyday", "Everyday", False, False),
    ("screens", "TVs and speakers", False, False),
    ("gadgets", "Gadgets and projects", False, False),
    ("network", "Running the network", True, False),
    (UNNAMED, "Needs a name", False, True),
)
MISSING_AFTER = timedelta(days=14)

_PERSONAL = {"mobile", "laptop", "computer"}
_TYPE_GROUP = {
    "tv": "screens",
    "printer": "everyday",
    "camera": "gadgets",
    "iot": "gadgets",
    "socket": "gadgets",
    "light": "gadgets",
    "router": "network",
    "isp": "network",
    "firewall": "network",
    "switch": "network",
    "ap": "network",
    "nas": "network",
    "kvm": "network",
    "ups": "network",
}
# One machine, one card: its ports are parts of it, not things of their own.
_ONE_THING = {"tv", "printer", "camera", "iot", "router", "isp", "firewall", "switch", "ap", "socket", "light", "ups"}
_TYPE_ICON = {
    "tv": "tv",
    "printer": "printer",
    "camera": "camera",
    "iot": "plug",
    "socket": "plug",
    "light": "lightbulb",
    "router": "router",
    "isp": "router",
    "firewall": "shield",
    "switch": "network",
    "ap": "wifi",
    "nas": "hard-drive",
    "kvm": "terminal",
    "ups": "plug",
}
_TYPE_WORDS = {
    "tv": "TV",
    "iot": "Smart device",
    "ap": "Wi-Fi access point",
    "nas": "Storage",
    "isp": "Internet box",
    "ups": "Battery backup",
    "kvm": "Remote screen",
    "generic": "Device",
    "computer": "Computer",
    "server": "Server",
}
_SCREEN = re.compile(
    r"\b(tv|television|roku|chromecast|fire ?stick|apple ?tv|shield|bravia|sonos|sound ?bar|speakers?|homepod|echo|"
    r"(google|nest) ?(home|mini|hub|audio))\b",
    re.IGNORECASE,
)
_SPEAKER = re.compile(r"sonos|speaker|homepod|echo|mini|audio|sound", re.IGNORECASE)
_ADMIN = re.compile(
    r"\b(cockpit|webmin|backrest|wg|wg ?dashboard|wireguard|homelable|portainer|pi-?hole|adguard|grafana|prometheus|"
    r"netdata|uptime|proxmox|nginx|traefik|caddy|unifi|router|vpn|dns|backups?)\b",
    re.IGNORECASE,
)
_GADGET = re.compile(
    r"\b(3d|print|octoprint|klipper|fluidd|mainsail|moonraker|time ?lapse|u1|esphome|camera|cam|live)\b", re.IGNORECASE
)
# First match wins.
_ICONS = (
    (r"time ?lapse|film|movie", "film"),
    (r"\blive\b|stream", "video"),
    (r"camera|\bcam\b|nvr|frigate", "camera"),
    (r"home ?assistant|\bhome\b", "house"),
    (r"3d|octoprint|klipper|fluidd|mainsail|\bu1\b", "box"),
    (r"asset|inventory", "package"),
    (r"trade|option|stock|scanner", "chart-line"),
    (r"backrest|backup", "archive"),
    (r"\bwg\b|wireguard|vpn", "shield"),
    (r"cockpit|webmin", "settings"),
    (r"homelable", "network"),
    (r"jellyfin|plex|emby", "film"),
    (r"immich|photo", "image"),
    (r"music|audio", "music"),
    (r"book|calibre|kavita", "book-open"),
)
# Apps a port scan can recognise that a person would open. The rest of its words are plumbing.
_APP_CATEGORIES = {
    "automation",
    "media",
    "nas",
    "nvr",
    "monitoring",
    "containers",
    "hypervisor",
    "kvm",
    "dev",
    "download",
    "ai",
    "storage",
}
_PLUMBING = re.compile(r"api|exporter|transport|sdk|rpc|peer|loki|broker|\bftp|nfs|smb|afp|rsync|ollama", re.IGNORECASE)
# A name only its maker could love: ESP_12AB34, X1-4415550012345, 4 digits and up in a row.
_SERIAL = re.compile(r"\d{5,}|[0-9a-f]{6,}|^[A-Z]{2,}[-_][0-9A-F]{4,}$", re.IGNORECASE)


@dataclass
class Found:
    """One service or device as it is now. ``reason`` says why it has no card by itself."""

    kind: str
    ref: dict[str, Any]
    name: str
    description: str = ""
    url: str | None = None
    auto_url: str | None = None
    usage: str = ""
    icon: str = "app-window"
    group: str = "everyday"
    reason: str | None = None
    hidden: bool = False
    chosen: bool = False
    device: str = ""
    missing: bool = False
    gone: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


def _aware(moment: datetime | None) -> datetime | None:
    return moment.replace(tzinfo=timezone.utc) if moment and moment.tzinfo is None else moment


def _seen(device: InventoryDevice) -> datetime | None:
    moments = [_aware(at) for at in (device.last_seen, device.last_scan, device.discovered_at)]
    return max((at for at in moments if at), default=None)


def is_missing(device: InventoryDevice, latest_scan: datetime | None) -> bool:
    """Unseen for two weeks of scanning. Without newer scans nothing is known, so nothing is missing."""
    seen, latest_scan = _seen(device), _aware(latest_scan)
    return bool(device.ip and seen and latest_scan and latest_scan - seen > MISSING_AFTER)


def latest_scan(devices: Iterable[InventoryDevice]) -> datetime | None:
    return max((at for device in devices if (at := _aware(device.last_scan))), default=None)


def pattern_url(device: InventoryDevice, port: int, patterns: list[dict[str, Any]]) -> str | None:
    """The address the web server gives any device by its own `.local` name."""
    heard = device.announced_names or {}
    names = [(heard.get("mdns") or {}).get("name"), device.hostname]
    for pattern in patterns:
        for name in names:
            label = short_name(str(name or "")).lower()
            if not str(name or "").lower().endswith(".local") or not re.fullmatch(r"[a-z0-9-]+", label):
                continue
            leads_to = (pattern.get("ports") or {}).get(label, pattern.get("port"))
            if label not in (pattern.get("taken") or []) and str(leads_to) == str(port):
                return str(pattern["url"]).replace("{}", label)
    return None


def best_url(
    service: dict[str, Any], device: InventoryDevice, patterns: list[dict[str, Any]]
) -> tuple[str | None, str | None]:
    """(the link, the link without the user's own address): theirs, the web server's, by name, then by number."""
    host = next(iter(ip_tokens(device.ip)), None) or device.hostname
    found = (service.get("found") or {}).get("host")
    bare = {key: value for key, value in service.items() if key != "host"}
    auto = service_url({**bare, "host": found}, host) if found else None
    port = service.get("port")
    if not _is_web(service):
        host = None  # a port that speaks something else has no page, whatever address it is at
    if auto is None and port and service_url(bare, host):
        named = pattern_url(device, int(port), patterns)
        auto = service_url({**bare, "host": named}, host) if named else None
    auto = auto or service_url(bare, host)
    typed = service.get("host")
    auto = _tidy(auto)
    return (_tidy(service_url(service, typed)) if typed and typed != found else auto), auto


def _is_web(service: dict[str, Any]) -> bool:
    if service.get("web") or service.get("path"):
        return True
    if service.get("unit") or service.get("program"):
        return False  # looked at from the inside, and it is no web page
    name = str(service.get("service_name") or "")
    known = service.get("category") in _APP_CATEGORIES and not _PLUMBING.search(name)
    return bool(known or service.get("category") == "web" or re.match(r"https?\b|web service", name, re.IGNORECASE))


def _tidy(url: str | None) -> str | None:
    """Without a port the address implies anyway."""
    return re.sub(r"^(http://[^/]+):80(?=/|$)|^(https://[^/]+):443(?=/|$)", r"\1\2", url) if url else url


def same_page(url: str) -> str:
    return re.sub(r":(80|443)(?=/|$)", "", url.split("://", 1)[-1]).rstrip("/").lower()


def _icon(name: str, fallback: str) -> str:
    return next((icon for pattern, icon in _ICONS if re.search(pattern, name, re.IGNORECASE)), fallback)


def _service_ref(device: InventoryDevice, service: dict[str, Any]) -> dict[str, Any]:
    fields = ("unit", "port", "protocol", "host", "service_name")
    return {"device_id": device.id, **{key: service[key] for key in fields if service.get(key) not in (None, "")}}


def _service_card(
    device: InventoryDevice, service: dict[str, Any], patterns: list[dict[str, Any]], is_host: bool
) -> Found:
    url, auto = best_url(service, device, patterns)
    name = str(service.get("service_name") or "Service")
    choice, state = service.get("directory"), service.get("state")
    proxy = (service.get("program") or "") in PROXIES or _squashed(name) in PROXIES
    generic = bool(GENERIC_NAME.match(name))
    inside = bool(service.get("unit") or service.get("program"))
    site = bool(url) and (
        bool(service.get("host") or service.get("web"))
        or (not inside and not generic and service.get("category") in _APP_CATEGORIES and not _PLUMBING.search(name))
    )
    reason = None
    if state == "removed":
        reason = "No longer installed"
    elif choice is not True:
        if proxy:
            reason = "It runs the other sites"
        elif choice is False:
            reason = "You hid it"
        elif service.get("local") and not url:
            reason = "Only this machine itself can reach it"
        elif not site:
            reason = "Works in the background" if inside or not url else "Not known to be something to open"
    admin = _ADMIN.search(name) or _ADMIN.search(str(service.get("unit") or "").replace("-", " "))
    group = "network" if admin else "gadgets" if _GADGET.search(name) else "everyday"
    if generic and not service.get("host"):
        group = UNNAMED
    return Found(
        kind="service",
        ref=_service_ref(device, service),
        name=name,
        description=str(service.get("description") or ""),
        url=url,
        auto_url=auto,
        usage=""
        if url
        else "Connect to it with an SSH app."
        if service.get("port") == 22
        else "There is nothing to open.",
        icon=_icon(name, "app-window"),
        group=group,
        reason=reason,
        hidden=choice is False and not proxy,
        chosen=choice is True,
        device=device_name(device),
        gone=state == "removed",
        extra={"state": state, "host_machine": is_host, "service": service},
    )


def _squashed(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _front_page(
    device: InventoryDevice, services: list[dict[str, Any]], patterns: list[dict[str, Any]]
) -> tuple[dict[str, Any] | None, str | None, str | None]:
    """The page a device itself serves, where it has one: (service, link, automatic link)."""
    pages = []
    for service in services:
        url, auto = best_url(service, device, patterns)
        web = service.get("host") or service.get("web") or GENERIC_NAME.match(str(service.get("service_name") or ""))
        known = service.get("port") in (80, 443, 8080, 8443) or service.get("category") == "web"
        if url and web and known and not service.get("local"):
            order = (not service.get("host"), [80, 443, 8080, 8443, service.get("port")].index(service.get("port")))
            pages.append((order, service, url, auto))
    if not pages:
        return None, None, None
    _, service, url, auto = min(pages, key=lambda page: page[0])
    return service, url, auto


def _usage(kind: str, name: str, linked: bool) -> str:
    if kind == "printer":
        return "Choose it when you print."
    if linked:
        return ""
    if _SCREEN.search(name) and _SPEAKER.search(name):
        return "Choose it in your music app, or ask it out loud."
    if kind == "tv" or _SCREEN.search(name):
        return "Turn it on with its own remote."
    return "Use its own app or its buttons."


def _device_card(
    device: InventoryDevice, page: dict[str, Any] | None, url: str | None, auto: str | None, covered_by: str | None
) -> Found:
    kind = device_type(device) or "generic"
    shown = device_name(device)
    site = friendly(str((page or {}).get("service_name") or "")) if page and page.get("host") else ""
    # A device that announces a serial number may still have been given a short web address.
    name = device.friendly_name or (site if site and not GENERIC_NAME.match(site) and _SERIAL.search(shown) else shown)
    screen = bool(kind == "tv" or _SCREEN.search(f"{name} {shown}"))
    if screen and not (page or {}).get("host"):
        url = auto = None  # a TV's own web page is for its apps, not for people
    group = "screens" if screen else _TYPE_GROUP.get(kind, "gadgets" if _GADGET.search(name) else "everyday")
    nameless = not device.friendly_name and (
        not (device.label or device.hostname)
        or re.fullmatch(r"[\d.]+", name)
        or (name == shown and _SERIAL.search(name))
    )
    if nameless:
        group = UNNAMED
    reason = None
    if kind in _PERSONAL:
        reason = "Someone's own phone or computer"
    elif covered_by:
        reason = f"Opens as {covered_by}"
    elif device.ieee_address and not device.ip:
        reason = "Used through another app"
    elif not url and not screen and kind not in _TYPE_GROUP:
        reason = "Nothing to open or use was found on it"
    return Found(
        kind="device",
        ref={"device_id": device.id},
        name=str(name),
        url=url,
        auto_url=auto,
        usage=_usage(kind, f"{name} {shown}", bool(url)),
        icon="speaker"
        if screen and _SPEAKER.search(f"{name} {shown}")
        else _icon(name, _TYPE_ICON.get(kind, "app-window")),
        group=group,
        reason=reason,
        device=shown,
        extra={
            "type": _TYPE_WORDS.get(kind, kind.replace("_", " ").capitalize()),
            "personal": kind in _PERSONAL,
            "nameless": bool(nameless),
        },
    )


def survey(devices: Iterable[InventoryDevice], facts: dict[str, Any] | None) -> list[Found]:
    """Everything that could have a card, best first where two lead to one page."""
    facts = facts or {}
    patterns, host_id = facts.get("patterns") or [], facts.get("device_id")
    devices = [device for device in devices if device.status != "hidden"]
    latest = latest_scan(devices)
    out: list[Found] = []
    for device in devices:
        is_host = device.id == host_id
        services = [s for s in device.services or [] if isinstance(s, dict)]
        cards: list[Found] = []
        page, url, auto = (None, None, None) if is_host else _front_page(device, services, patterns)
        for service in services:
            if service is page and service.get("directory") is not False:
                continue
            card = _service_card(device, service, patterns, is_host)
            own_thing = card.chosen or card.hidden or service.get("host") or service.get("doc_id")
            one_thing = bool(card.reason) or (device_type(device) or "generic") in _ONE_THING
            if not is_host and not own_thing and one_thing:
                continue  # part of the device
            if (
                is_host
                and not (service.get("unit") or service.get("program") or service.get("host"))
                and (GENERIC_NAME.match(card.name) or card.reason)
            ):
                continue  # a port seen from outside that the machine itself accounts for
            cards.append(card)
        if not is_host:
            # An app with a web address of its own is how people know the machine it runs on.
            addressed = [c.name for c in cards if c.url and not c.reason and c.extra["service"].get("host")]
            bare = url is None or not (page or {}).get("host")
            apps = addressed or [c.name for c in cards if c.url and not c.reason and url is None]
            covering = apps[0] if apps and bare else None
            own = _device_card(device, page, url, auto, covering)
            if page is not None:
                own.description = str(page.get("description") or "")
                if page.get("directory") is True and not covering:
                    own.chosen, own.reason = True, None
            cards.append(own)
        for card in cards:
            card.missing = is_missing(device, latest)
        out += cards
    _drop_repeats(out)
    listed: set[tuple[Any, ...]] = set()
    return [c for c in out if not (c.reason and _again(c, listed))]


def _again(card: Found, listed: set[tuple[Any, ...]]) -> bool:
    """Whether the same service was already explained, as one with several ports would be."""
    key = (card.kind, card.ref["device_id"], card.ref.get("unit") or card.name, card.reason)
    if key in listed:
        return True
    listed.add(key)
    return False


def _drop_repeats(found: list[Found]) -> None:
    """One card for one page, whichever address leads there."""
    first: dict[str, Found] = {}
    for card in sorted(found, key=lambda c: (bool(c.reason), not c.chosen, c.kind != "service")):
        if not card.url or card.reason:
            continue
        kept = first.setdefault(same_page(card.url), card)
        if kept is not card:
            card.reason = f"Same page as {kept.name}"
