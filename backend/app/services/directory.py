"""The directory: every site and service by its friendly name, one click away.

One small page, open to anyone on the network by design. So it shows only what
someone needs to get to a service: its name, what it is for, where it runs and
the link. Turn it off with `DIRECTORY_ENABLED=false`.
"""

import logging
import secrets
import socket
from collections.abc import Iterable
from html import escape
from typing import Any

from app.core.config import settings
from app.db.models import InventoryDevice
from app.services.doc_template import device_name, service_url
from app.services.host_services import GENERIC_NAME
from app.services.inventory_sync import ip_tokens

logger = logging.getLogger(__name__)


def in_directory(service: dict[str, Any], url: str | None) -> bool:
    """Whether a service is listed. The user's own choice always decides."""
    if not url or service.get("state") == "removed":
        return False
    if service.get("directory") is not None:
        return bool(service["directory"])
    if service.get("host") or service.get("web"):
        return True
    if service.get("unit") or service.get("program"):
        return False  # looked at from the inside, and it is no web page
    return bool(service.get("category")) and not GENERIC_NAME.match(service.get("service_name") or "")


def entries(devices: Iterable[InventoryDevice]) -> list[dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for device in devices:
        if device.status == "hidden":
            continue
        host = next(iter(ip_tokens(device.ip)), None) or device.hostname
        for service in device.services or []:
            if not isinstance(service, dict):
                continue
            url = service_url(service, host)
            if not url or not in_directory(service, url):
                continue
            out.setdefault(
                url,
                {
                    "name": str(service.get("service_name") or url),
                    "description": str(service.get("description") or ""),
                    "device": device_name(device),
                    "url": url,
                },
            )
    return sorted(out.values(), key=lambda item: (item["name"].lower(), item["url"]))


_STYLE = """
:root{color-scheme:light dark;--bg:#f6f7f9;--card:#fff;--line:#dde1e7;--text:#1b2028;--dim:#5b6472;--accent:#0077a3}
@media(prefers-color-scheme:dark){:root{--bg:#0d1117;--card:#161b22;--line:#30363d;--text:#e6edf3;--dim:#9aa4b0;--accent:#38c6f0}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:16px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1080px;margin:0 auto;padding:32px 20px 64px}
header{display:flex;flex-wrap:wrap;align-items:center;gap:16px;margin-bottom:24px}
h1{margin:0;font-size:1.5rem;flex:1 1 auto}
input{flex:0 1 320px;min-width:200px;font:inherit;color:inherit;background:var(--card);border:1px solid var(--line);
border-radius:8px;padding:10px 14px}
ul{list-style:none;margin:0;padding:0;display:grid;gap:12px;grid-template-columns:repeat(auto-fill,minmax(min(100%,290px),1fr))}
li[hidden]{display:none}
a{display:flex;flex-direction:column;gap:4px;height:100%;padding:16px;background:var(--card);
border:1px solid var(--line);border-radius:10px;color:inherit;text-decoration:none}
a:hover{border-color:var(--accent)}
a:focus-visible,input:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
strong{font-size:1.05rem}
.what{color:var(--dim);font-size:.9rem}
.where{margin-top:auto;padding-top:6px;color:var(--dim);font-size:.8rem;overflow-wrap:anywhere}
.where b{color:var(--accent);font-weight:500}
p{color:var(--dim)}
"""

_SCRIPT = """
const box=document.querySelector('input'),items=[...document.querySelectorAll('li')];
const none=document.getElementById('none');
box.addEventListener('input',()=>{const words=box.value.toLowerCase().split(/\\s+/).filter(Boolean);let left=0;
for(const item of items){const text=item.textContent.toLowerCase(),hit=words.every(word=>text.includes(word));
item.hidden=!hit;if(hit)left++}
none.hidden=left>0});
box.addEventListener('keydown',event=>{if(event.key!=='Enter')return;const first=items.find(item=>!item.hidden);
if(first)location.href=first.querySelector('a').href});
"""


def _card(item: dict[str, str]) -> str:
    text = {key: escape(value) for key, value in item.items()}
    shown = escape(item["url"].split("://", 1)[1].rstrip("/"))
    what = f'<span class="what">{text["description"]}</span>' if item["description"] else ""
    return (
        f'<li><a href="{text["url"]}"><strong>{text["name"]}</strong>{what}'
        f'<span class="where"><b>{shown}</b> on {text["device"]}</span></a></li>'
    )


def render(items: list[dict[str, str]]) -> tuple[str, str]:
    """The page, and the Content-Security-Policy that goes with it."""
    nonce = secrets.token_urlsafe(16)
    cards = "".join(_card(item) for item in items)
    empty = "Nothing matches that." if items else "No sites yet. They appear here as Homelable finds them."
    page = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">'
        f'<title>Directory</title><style nonce="{nonce}">{_STYLE}</style></head><body><main>'
        '<header><h1>Directory</h1><input type="search" placeholder="Find a site or service" '
        'aria-label="Find a site or service" autofocus></header>'
        f'<ul>{cards}</ul><p id="none"{" hidden" if items else ""}>{empty}</p>'
        f'</main><script nonce="{nonce}">{_SCRIPT}</script></body></html>'
    )
    policy = (
        f"default-src 'none'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )
    return page, policy


# ── its name on the network ─────────────────────────────────────────────────


class NamePublisher:
    """Answers for `directory.local` on the local network, so no DNS entry is needed."""

    def __init__(self) -> None:
        self._zeroconf: Any = None

    async def start(self) -> None:
        name = (settings.directory_name or "").strip().lower().rstrip(".")
        if not settings.directory_enabled or not name.endswith(".local"):
            return
        try:
            from zeroconf import ServiceInfo
            from zeroconf.asyncio import AsyncZeroconf

            address = own_address()
            if address is None:
                raise OSError("this machine has no network address yet")
            self._zeroconf = AsyncZeroconf()
            await self._zeroconf.async_register_service(
                ServiceInfo(
                    "_http._tcp.local.", "Directory._http._tcp.local.", port=80, server=f"{name}.",
                    addresses=[socket.inet_aton(address)],
                ),
                allow_name_change=True,
            )
            logger.info("The directory is at http://%s", name)
        except Exception as exc:  # a missing name must not stop Homelable
            logger.warning("Could not announce %s on the network: %s", name, exc)
            await self.stop()

    async def stop(self) -> None:
        if self._zeroconf is not None:
            zeroconf, self._zeroconf = self._zeroconf, None
            await zeroconf.async_unregister_all_services()
            await zeroconf.async_close()


def own_address() -> str | None:
    """The address this machine uses on its network. Sends nothing: UDP only picks a route."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
            return str(probe.getsockname()[0])
        except OSError:
            return None


publisher = NamePublisher()
