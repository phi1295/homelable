"""What runs on the machine Homelable itself runs on.

A network scan sees this machine from outside: open ports, and a guess at what
answers. The helper in `scripts/host-services` sees it from inside. systemd
starts it when Homelable opens its socket; it sends one list and exits. Nothing
is ever sent to it.

What it reports is folded into the device's services by one rule, the same as
everywhere: what the user typed stays, and what was found may follow what is
found next. `found` on a service holds the last value written from here, which
is how the two are told apart.
"""

import asyncio
import json
import logging
import re
import socket
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.database import AsyncSessionLocal
from app.db.models import DirectoryState, InventoryDevice
from app.services.device_names import short_name
from app.services.fingerprint import fingerprint_ports
from app.services.http_probe import _NON_HTTP_PORTS
from app.services.inventory_sync import find_device_for, ip_tokens
from app.services.mac_utils import normalize_mac
from app.services.status_broadcast import broadcast_scan_update

logger = logging.getLogger(__name__)

FORMAT = 1
MAX_BYTES = 4 * 1024 * 1024
TIMEOUT = 25
_EPHEMERAL = 32768
_LOOPBACK = re.compile(r"^(localhost|127\.\d+\.\d+\.\d+|\[?::1\]?|0\.0\.0\.0|)$")
# A scan's word for "something answers here", not the name of anything.
GENERIC_NAME = re.compile(r"^(https?( alt)?|web service|(tcp|udp)/\d+|unknown.*)$", re.IGNORECASE)
# Runs the sites rather than being one.
PROXIES = {"caddy", "nginx", "apache2", "haproxy", "traefik"}

_lock = asyncio.Lock()


class HelperUnavailable(Exception):
    """The helper is not installed, or did not answer."""


def installed() -> bool:
    return Path(settings.host_services_socket).exists()


async def _read() -> bytes:
    reader, writer = await asyncio.open_unix_connection(settings.host_services_socket)
    try:
        data = b""
        while chunk := await reader.read(65536):
            data += chunk
            if len(data) > MAX_BYTES:
                raise HelperUnavailable("The helper sent too much")
        return data
    finally:
        writer.close()


async def ask() -> dict[str, Any]:
    """The helper's list. Opening the socket is the whole request."""
    try:
        report = json.loads(await asyncio.wait_for(_read(), TIMEOUT))
    except (OSError, asyncio.TimeoutError, ValueError) as exc:
        raise HelperUnavailable(f"The helper did not answer ({type(exc).__name__})") from exc
    if not isinstance(report, dict) or report.get("format") != FORMAT:
        raise HelperUnavailable("The helper and Homelable are different versions. Run the installer again.")
    return report


# ── names ───────────────────────────────────────────────────────────────────


def friendly(raw: str) -> str:
    """`asset-tracker.service` reads as `Asset Tracker`; a name with capitals is left alone."""
    words = re.sub(r"[-_.]+", " ", raw.removesuffix(".service")).strip()
    return " ".join(word[:1].upper() + word[1:] for word in words.split()) if words == words.lower() else words


def _squash(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _is_guess(service: dict[str, Any], names: list[str]) -> bool:
    """Whether a scan named this from its port alone, and the machine itself says otherwise."""
    port, name = service.get("port"), service.get("service_name")
    if not port:
        return False
    guess = fingerprint_ports([{"port": port, "protocol": service.get("protocol") or "tcp"}])[0]["service_name"]
    if name not in (guess, f"TCP/{port}", f"UDP/{port}"):
        return False
    return not any(
        _squash(name) in _squash(other) or _squash(other) in _squash(name) for other in names if _squash(other)
    )


# ── folding the list in ─────────────────────────────────────────────────────


@dataclass
class _Entry:
    """One service at one port, or one without any."""

    facts: dict[str, Any]
    names: list[str]
    description: str | None = None
    url: str | None = None
    key: str = ""
    # Worth noting on a service already listed, not worth listing by itself.
    extra: bool = False


def _entries(report: dict[str, Any], sites: dict[int, str]) -> list[_Entry]:
    out: list[_Entry] = []
    for item in report.get("services") or []:
        unit, program = item.get("unit"), item.get("program")
        base = {
            "unit": unit,
            "program": program,
            "folder": item.get("folder"),
            "state": item.get("state") or "running",
        }
        names = [friendly(name) for name in (unit, program) if name]
        ports = [
            port
            for port in item.get("ports") or []
            if port["port"] in sites or not (port["port"] >= _EPHEMERAL and (port.get("local") or not unit))
        ]
        if not unit:
            # A loose program is worth listing only if something can reach it.
            ports = [port for port in ports if not port.get("local") or port["port"] in sites]
        key = unit or f"program:{program}"
        for index, port in enumerate(ports):
            url = sites.get(port["port"])
            facts = {**base, "port": port["port"], "protocol": port["protocol"], "local": bool(port.get("local"))}
            # The web address was named by the user, so it beats the service's file name.
            # Not where it is an abbreviation: `wg.` says less than `wg-dashboard.service`.
            site_name = [friendly(_host_label(url))] if url and len(ports) == 1 and len(_host_label(url)) > 3 else []
            extra = index > 0 and program in PROXIES and not url
            out.append(_Entry(facts, [*site_name, *names], item.get("description"), url, key, extra))
        if not ports and unit:
            out.append(_Entry({**base, "protocol": "tcp"}, names, item.get("description"), None, key))
    return out


def _host_label(url: str) -> str:
    return url.split("://", 1)[-1].split("/")[0].split(":")[0].split(".")[0]


def _follow(service: dict[str, Any], name: str, value: str | None, *, replace: bool = False) -> None:
    """Set a value that was found, unless the user has put their own there."""
    found = dict(service.get("found") or {})
    current = service.get(name)
    if value and (not current or replace or current == found.get(name)):
        service[name] = value
        found[name] = value
        service["found"] = found
    elif not value and found.get(name) and current == found[name]:
        service.pop(name, None)
        found.pop(name)
        service["found"] = found


def fold(services: list[Any], entries: list[_Entry]) -> list[Any]:
    """The device's services with the list folded in. Never drops one: a page may hang on it."""
    out = [dict(s) if isinstance(s, dict) else s for s in services]
    rows = [s for s in out if isinstance(s, dict)]
    claimed: set[int] = set()

    def free(test: Any) -> dict[str, Any] | None:
        return next((s for s in rows if id(s) not in claimed and test(s)), None)

    def owner(service: dict[str, Any]) -> str | None:
        if service.get("unit"):
            return str(service["unit"])
        return f"program:{service['program']}" if service.get("program") else None

    matched: list[tuple[_Entry, dict[str, Any]]] = []
    waiting: list[_Entry] = []
    for entry in entries:
        port, protocol = entry.facts.get("port"), entry.facts["protocol"]
        row = None
        if port:

            def at_port(s: dict[str, Any], port: Any = port, protocol: str = protocol) -> bool:
                return s.get("port") == port and (s.get("protocol") or "tcp") == protocol

            row = free(lambda s, e=entry, at=at_port: at(s) and owner(s) == e.key) or free(at_port)
        if row is None:
            waiting.append(entry)
            continue
        claimed.add(id(row))
        matched.append((entry, row))
    for entry in waiting:
        # Known by its service: it moved to another port, or is not running now.
        same = [s for s in rows if id(s) not in claimed and owner(s) == entry.key]
        if not entry.facts.get("port") and same:
            for row in same:
                claimed.add(id(row))
                matched.append((entry, row))
            continue
        row = same[0] if same else None
        if row is None and entry.extra:
            continue
        if row is None:
            row = {"service_name": "", "protocol": entry.facts["protocol"]}
            out.append(row)
            rows.append(row)
        claimed.add(id(row))
        matched.append((entry, row))

    for entry, row in matched:
        first = not owner(row)
        guessed = first and _is_guess(row, entry.names)
        if guessed:
            # Its picture and category came with the wrong name.
            row.pop("icon", None)
            row.pop("category", None)
        for name, value in entry.facts.items():
            if value in (None, False):
                row.pop(name, None)
            else:
                row[name] = value
        _follow(row, "service_name", entry.names[0] if entry.names else None, replace=guessed)
        if not row.get("service_name"):
            row["service_name"] = f"{entry.facts['protocol'].upper()}/{entry.facts.get('port')}"
        _follow(row, "description", entry.description)
        if entry.facts.get("port"):
            _follow(row, "host", entry.url)
        if first and entry.facts.get("program") in PROXIES and "directory" not in row:
            row["directory"] = False

    for row in rows:
        if id(row) not in claimed and row.get("unit"):
            row["state"] = "removed"
        elif id(row) not in claimed and row.get("program"):
            row["state"] = "stopped"
    return out


def _address_rank(url: str) -> tuple[bool, bool]:
    host = url.split("://", 1)[-1].rsplit(":", 1)[0]
    return not url.startswith("https"), bool(re.fullmatch(r"[\d.]+", host)) or host.endswith(".local")


async def _device_named(db: AsyncSession, host: str) -> InventoryDevice | None:
    """The device a web server's rule leads to, by address or by the name it answers to."""
    if re.fullmatch(r"[\d.]+", host):
        return await find_device_for(db, ip=host, mac=None, ieee=None)
    wanted = short_name(host).lower()
    for device in (await db.execute(select(InventoryDevice).where(InventoryDevice.status != "hidden"))).scalars():
        heard = [entry.get("name") for entry in (device.announced_names or {}).values() if isinstance(entry, dict)]
        names = [device.hostname, *heard]
        if wanted in {short_name(str(name)).lower() for name in names if name}:
            return device
    try:
        loop = asyncio.get_running_loop()
        found = await asyncio.wait_for(loop.getaddrinfo(host, None, family=socket.AF_INET), 3)
    except (OSError, asyncio.TimeoutError, UnicodeError):
        return None
    return await find_device_for(db, ip=str(found[0][4][0]), mac=None, ieee=None) if found else None


def _take_site_row(services: list[Any], url: str) -> dict[str, Any] | None:
    """Remove the row an address had here before it was known to lead to another device."""
    for index, row in enumerate(services):
        if not isinstance(row, dict) or row.get("port") or row.get("unit"):
            continue
        if url in (row.get("host"), (row.get("found") or {}).get("host")):
            return dict(services.pop(index))
    return None


def _carry_over(row: dict[str, Any], old: dict[str, Any]) -> None:
    """Keep what the user set on the row it replaces: names, words, page, and whether it is listed."""
    found = old.get("found") or {}
    for name in ("service_name", "description", "host"):
        if old.get(name) and old[name] != found.get(name):
            row[name] = old[name]
    for name in ("directory", "doc_id", "icon", "category"):
        if old.get(name) is not None and row.get(name) is None:
            row[name] = old[name]


def _split_sites(report: dict[str, Any], own: set[str]) -> tuple[dict[int, str], list[tuple[str, int, str]], list[str]]:
    """Web addresses by where they lead: a port here, another device, or plain files."""
    here: dict[int, str] = {}
    elsewhere: list[tuple[str, int, str]] = []
    files: list[str] = []
    # Where two addresses lead to one place, the better one: secure before plain, a name before a bare number.
    for site in sorted(report.get("sites") or [], key=lambda s: _address_rank(str(s.get("url")))):
        url, to = str(site.get("url") or ""), site.get("to")
        if not re.match(r"^https?://[^/\s]+$", url):
            continue
        host = url.split("://", 1)[1].rsplit(":", 1)[0].lower()
        if host == (settings.directory_name or "").lower() or _host_label(url).lower() == "directory":
            continue  # the directory itself: another door to Homelable, not its name
        if not to:
            files.append(url)
            continue
        host, _, port = str(to).removeprefix("tcp/").rpartition(":")
        if not port.isdigit():
            continue
        if _LOOPBACK.match(host) or host.lower() in own:
            here.setdefault(int(port), url)
        else:
            elsewhere.append((host, int(port), url))
    return here, elsewhere, files


def _fold_file_sites(services: list[Any], urls: list[str]) -> list[Any]:
    """Sites Caddy serves itself have no port; the web address is what identifies them."""
    known = {s.get("host") for s in services if isinstance(s, dict)}
    known |= {(s.get("found") or {}).get("host") for s in services if isinstance(s, dict)}
    out = list(services)
    for url in urls:
        if url not in known:
            name = friendly(_host_label(url))
            out.append(
                {"service_name": name, "protocol": "tcp", "host": url, "found": {"service_name": name, "host": url}}
            )
    return out


async def _probe_web(services: list[Any], ip: str | None) -> None:
    """Note which new ports are web pages, and whether they want https. Asked once per service."""
    todo = [
        s for s in services
        if isinstance(s, dict) and ip and s.get("port") and s.get("state") == "running" and "web" not in s
        and not s.get("local") and not s.get("host") and s.get("protocol") == "tcp" and s["port"] not in _NON_HTTP_PORTS
    ]
    if not todo:
        return

    async def one(client: httpx.AsyncClient, service: dict[str, Any]) -> None:
        service["web"] = False
        for scheme in ("https", "http"):
            try:
                async with client.stream("GET", f"{scheme}://{ip}:{service['port']}/") as reply:
                    # A TLS port answers plain http with an error page; that is not a site.
                    if reply.status_code != 400:
                        service["web"], service["scheme"] = True, scheme
                        return
            except (httpx.HTTPError, OSError):
                continue

    async with httpx.AsyncClient(verify=False, timeout=3, trust_env=False) as client:
        await asyncio.gather(*(one(client, service) for service in todo))


async def _this_device(db: AsyncSession, machine: dict[str, Any]) -> InventoryDevice:
    ips, macs = machine.get("ips") or [], [normalize_mac(mac) for mac in machine.get("macs") or []]
    for mac in macs:
        if mac and (device := await find_device_for(db, ip=None, mac=mac, ieee=None)):
            return device
    for ip in ips:
        if device := await find_device_for(db, ip=ip, mac=None, ieee=None):
            return device
    hostname = str(machine.get("hostname") or "") or None
    if hostname:
        same_name = select(InventoryDevice).where(
            func.lower(InventoryDevice.hostname).in_([hostname.lower(), f"{hostname.lower()}.local"])
        )
        if device := (await db.execute(same_name)).scalars().first():
            return device
    device = InventoryDevice(
        hostname=hostname,
        label=hostname,
        ip=", ".join(ips) or None,
        mac=next((mac for mac in macs if mac), None),
        suggested_type="server",
        status="pending",
        discovery_source="manual",
        discovery_sources=["manual"],
        services=[],
        properties=[],
    )
    db.add(device)
    await db.flush()
    return device


async def apply(db: AsyncSession, report: dict[str, Any]) -> int:
    """Fold a list into the inventory. Does not commit. Returns how many devices changed."""
    machine = report.get("machine") or {}
    device = await _this_device(db, machine)
    own = {str(ip) for ip in [*(machine.get("ips") or []), *ip_tokens(device.ip)]}
    own |= {str(machine.get("hostname") or "").lower()}
    here, elsewhere, files = _split_sites(report, own)

    targets: list[tuple[InventoryDevice, int, str]] = []
    for host, port, url in elsewhere:
        other = await _device_named(db, host)
        if other is None:
            files.append(url)  # a site all the same; it moves once its device is found
        elif other.id != device.id:
            targets.append((other, port, url))

    services = fold(list(device.services or []), _entries(report, here))
    moved = {url: _take_site_row(services, url) for _, _, url in targets}
    services = _fold_file_sites(services, files)
    ip = next(iter(ip_tokens(device.ip)), None)
    await _probe_web(services, ip)
    changed = 0
    if services != (device.services or []):
        device.services = services
        changed += 1

    for other, port, url in targets:
        rows = [dict(s) if isinstance(s, dict) else s for s in other.services or []]
        row = next((s for s in rows if isinstance(s, dict) and s.get("port") == port), None)
        if row is None:
            row = {"port": port, "protocol": "tcp", "service_name": ""}
            rows.append(row)
        # Nobody has looked inside that machine, so a well-known port says more than `ha.` does.
        known = fingerprint_ports([{"port": port, "protocol": "tcp"}])[0]
        generic = GENERIC_NAME.match(known["service_name"])
        name = friendly(_host_label(url)) if generic else known["service_name"]
        current = row.get("service_name") or ""
        _follow(row, "service_name", name, replace=bool(GENERIC_NAME.match(current)))
        _follow(row, "host", url)
        if old := moved[url]:
            _carry_over(row, old)
        if rows != (other.services or []):
            other.services = rows
            changed += 1

    state = await db.get(DirectoryState, 1)
    if state is None:
        state = DirectoryState(id=1)
        db.add(state)
    state.facts = {
        "device_id": device.id,
        "patterns": report.get("patterns") or [],
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
    return changed


async def refresh() -> int:
    """Ask the helper and save the answer. Raises :class:`HelperUnavailable`."""
    async with _lock:
        report = await ask()
        async with AsyncSessionLocal() as db:
            changed = await apply(db, report)
            await db.commit()
    if changed:
        await broadcast_scan_update(run_id="host-services", devices_found=0)
    return changed


async def refresh_quietly() -> None:
    """For the daily job and the end of a scan, where nobody is waiting for an answer."""
    if not installed():
        return
    try:
        await refresh()
    except Exception as exc:
        logger.warning("Could not list what runs on this machine: %s", exc)
