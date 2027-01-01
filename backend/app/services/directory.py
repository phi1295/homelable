"""Draws the directory: one page for finding and opening everything on the network.

Open to anyone on the network by design, in two tabs. The first has names,
what things are for and how to open them, with no ports or addresses. The
second is for looking up what runs on this machine, ports included. Neither
shows notes, folders, documents or anyone's phone. `DIRECTORY_ENABLED=false`
turns the page off.
"""

import json
import logging
import re
import secrets
import socket
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.services.directory_layout import Card, Page
from app.services.directory_survey import Found

logger = logging.getLogger(__name__)


_DATA = Path(__file__).parent.parent / "data"
ICONS: dict[str, dict[str, str]] = json.loads((_DATA / "directory_icons.json").read_text(encoding="utf-8"))
_STYLE = (_DATA / "directory.css").read_text(encoding="utf-8")
_SCRIPT = (_DATA / "directory.js").read_text(encoding="utf-8")
_PICTURE = re.compile(r"/api/v1/media/[0-9a-f]{32}\.(?:png|jpg|webp|svg)")


def icon_html(icon: str) -> str:
    if _PICTURE.fullmatch(icon):
        return f'<img src="{escape(icon)}" alt="">'
    drawing = (ICONS.get(icon) or ICONS["app-window"])["svg"]
    return (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
        f'stroke-linejoin="round" aria-hidden="true">{drawing}</svg>'
    )


def _find(*words: str | None) -> str:
    return escape(" ".join(word for word in words if word).lower())


def _card(card: Card) -> str:
    found = card.found
    name = escape(found.name)
    what = f'<span class="what">{escape(found.description)}</span>' if found.description else ""
    # With a link, the line about using it is only worth showing if someone wrote it, or it adds something.
    use = f'<span class="use">{escape(card.usage)}</span>' if card.usage else ""
    buttons = f'<a href="{escape(found.url)}" aria-label="Open {name}">Open</a>' if found.url else ""
    for slug, title in card.guides:
        words = "How to use" if len(card.guides) == 1 else escape(title)
        said = f"{words}: {escape(title)}" if words == "How to use" else words
        buttons += f'<a class="more" href="guide/{escape(slug)}" aria-label="{said}">{words}</a>'
    link = f'<span class="go">{buttons}</span>' if buttons else ""
    titles = " ".join(title for _, title in card.guides)
    return (
        f'<li data-find="{_find(found.name, found.description, card.usage, found.device, titles)}">'
        f'<span class="pic">{icon_html(card.icon)}</span><span class="body"><strong>{name}</strong>'
        f"{what}{use}{link}</span></li>"
    )


def _groups(page: Page) -> str:
    shown = [(group, [card for card in group.cards if card.visible]) for group in page.groups if not group.hidden]
    top = [card for _, cards in shown for card in cards if card.pinned]
    out = f'<section class="top"><h2>Pinned</h2><ul>{"".join(map(_card, top))}</ul></section>' if top else ""
    for group, cards in shown:
        rest = [card for card in cards if not card.pinned]
        if rest:
            out += (
                f'<details{"" if group.collapsed else " open"}><summary><h2>{escape(group.name)}</h2></summary>'
                f'<ul>{"".join(map(_card, rest))}</ul></details>'
            )
    if page.guides:
        out += f'<details open><summary><h2>Guides</h2></summary><ul>{"".join(map(_guide, page.guides))}</ul></details>'
    return out


def _guide(link: tuple[str, str]) -> str:
    slug, title = link
    return (
        f'<li data-find="{_find(title)}"><span class="pic">{icon_html("book-open")}</span><span class="body">'
        f'<strong>{escape(title)}</strong><span class="go"><a href="guide/{escape(slug)}" '
        f'aria-label="Read {escape(title)}">Read</a></span></span></li>'
    )


def _how(row: dict[str, Any]) -> str:
    return f'<a href="{escape(row["url"])}">Open</a>' if row["url"] else escape(str(row["usage"]))


def _port(port: dict[str, Any]) -> str:
    kind = "/udp" if port["protocol"] == "udp" else ""
    return f"{port['port']}{kind}{' (this machine only)' if port['local'] else ''}"


def _details(rows: dict[str, list[dict[str, Any]]], checked: str) -> str:
    services = ""
    for row in rows["services"]:
        ports = ", ".join(_port(port) for port in row["ports"])
        bad = ' class="bad"' if row["state"] in ("Failed", "Stopped") else ""
        services += (
            f'<tr data-find="{_find(row["name"], row["what"], row["unit"], row["program"], ports, row["state"])}">'
            f'<td><strong>{escape(row["name"])}</strong></td><td>{escape(row["what"])}</td>'
            f'<td data-k="Port">{escape(ports) or "None"}</td>'
            f'<td data-k="Status"><span{bad}>{escape(row["state"])}</span></td>'
            f"<td>{_how(row)}</td></tr>"
        )
    devices = ""
    for row in rows["devices"]:
        other = f'<small>Calls itself {escape(row["device"])}</small>' if row["device"] else ""
        devices += (
            f'<tr data-find="{_find(row["name"], row["device"], row["what"])}">'
            f'<td><strong>{escape(row["name"])}</strong>{other}</td><td>{escape(row["what"])}</td><td>{_how(row)}</td></tr>'
        )
    out = ""
    if services:
        out += (
            f'<div class="part"><h2>Running on this server</h2><p class="what">{escape(checked)}</p><table><thead><tr>'
            "<th>Name</th><th>What it does</th><th>Port</th><th>Status</th><th>How to open it</th></tr></thead>"
            f"<tbody>{services}</tbody></table></div>"
        )
    if devices:
        out += (
            '<div class="part"><h2>Other devices</h2><table><thead><tr><th>Name</th><th>What it is</th>'
            f"<th>How to use it</th></tr></thead><tbody>{devices}</tbody></table></div>"
        )
    return out


def _ago(at: str | None) -> str:
    if not at:
        return ""
    minutes = int((datetime.now(timezone.utc) - datetime.fromisoformat(at)).total_seconds() // 60)
    if minutes < 2:
        return "Checked just now."
    if minutes < 120:
        return f"Checked {minutes} minutes ago."
    return f"Checked {minutes // 60} hours ago." if minutes < 2880 else f"Checked {minutes // 1440} days ago."


def edit_url(found: list[Found]) -> str | None:
    """Homelable's own address, where the page is arranged."""
    for thing in found:
        if (
            thing.kind == "service"
            and thing.ref.get("unit") == "homelable.service"
            and thing.url
            and thing.ref.get("host")
        ):
            return f"{thing.url.rstrip('/')}/?view=directory"
    return None


def render(
    page: Page, rows: dict[str, list[dict[str, Any]]], *, checked_at: str | None = None, edit: str | None = None
) -> tuple[str, str]:
    """The page, and the Content-Security-Policy that goes with it."""
    nonce = secrets.token_urlsafe(16)
    cards = _groups(page)
    empty = "Nothing matches that." if cards else "Nothing here yet. Things appear as Homelable finds them."
    title = escape(page.title)
    welcome = f'<p class="welcome">{escape(page.welcome)}</p>' if page.welcome else ""
    footer = f'<footer><a href="{escape(edit)}">Edit</a></footer>' if edit else ""
    html = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">'
        '<link rel="icon" href="data:,">'
        f'<title>{title}</title><style nonce="{nonce}">{_STYLE}</style></head><body><main>'
        f"<header><h1>{title}</h1>{welcome}</header>"
        '<div class="bar"><input type="search" placeholder="What are you looking for?" aria-label="Search" '
        'autocomplete="off"><div class="tabs" role="tablist">'
        '<button role="tab" id="t1" aria-controls="open" aria-selected="true">Open something<span></span></button>'
        '<button role="tab" id="t2" aria-controls="details" aria-selected="false">Details<span></span></button>'
        "</div></div>"
        f'<div id="open" role="tabpanel" aria-labelledby="t1">{cards}</div>'
        f'<div id="details" role="tabpanel" aria-labelledby="t2" hidden>{_details(rows, _ago(checked_at))}</div>'
        f'<p id="none" role="status"{" hidden" if cards else ""}>{empty}</p>{footer}'
        f'</main><script nonce="{nonce}">{_SCRIPT}</script></body></html>'
    )
    policy = (
        f"default-src 'none'; img-src 'self' data:; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )
    return html, policy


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
                    "_http._tcp.local.",
                    "Directory._http._tcp.local.",
                    port=80,
                    server=f"{name}.",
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
