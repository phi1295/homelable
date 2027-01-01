"""Hear the names devices announce when they join the network.

A device asking for an address broadcasts its request, usually with its name in
it. That is where a router's device list gets its names, and it is the only
time many smart devices ever say theirs. This listens and never sends: it is
not a DHCP server and cannot hand out or change an address.

Off unless `DHCP_LISTENER_ENABLED=true`. It takes the DHCP server port, so it
does not belong on a machine that runs one, and that port needs
CAP_NET_BIND_SERVICE (`scripts/install-baremetal.sh` grants it).
"""

import asyncio
import logging
import socket
import struct
import time
from dataclasses import dataclass
from typing import Any

from app.core.config import settings
from app.db.database import AsyncSessionLocal
from app.services.device_names import Heard, apply_heard, clean_name, mark_seen, remember
from app.services.mac_utils import normalize_mac

logger = logging.getLogger(__name__)

DHCP_PORT = 67
_COOKIE = b"\x63\x82\x53\x63"
_DISCOVER, _REQUEST = 1, 3
# A device repeats itself while joining; once is enough.
_REPEAT_SECONDS = 30


@dataclass(frozen=True)
class Announcement:
    mac: str
    name: str
    ip: str | None


def parse_request(data: bytes) -> Announcement | None:
    """The name in a device's own DHCP request, or None for anything else."""
    # 1 = a request from a client; Ethernet, six-byte hardware address.
    if len(data) < 240 or data[0] != 1 or data[1] != 1 or data[2] != 6 or data[236:240] != _COOKIE:
        return None
    options: dict[int, bytes] = {}
    offset = 240
    while offset < len(data) and data[offset] != 255:
        code = data[offset]
        if code == 0:
            offset += 1
            continue
        if offset + 1 >= len(data):
            break
        length = data[offset + 1]
        options[code] = data[offset + 2 : offset + 2 + length]
        offset += 2 + length
    if options.get(53, b"")[:1] not in (bytes([_DISCOVER]), bytes([_REQUEST])):
        return None
    name = clean_name(options.get(12, b"").decode("utf-8", "replace"))
    if name is None:
        name = clean_name(_fqdn(options.get(81, b"")))
    mac = normalize_mac(":".join(f"{b:02x}" for b in data[28:34]))
    if name is None or mac is None:
        return None
    asked, current = options.get(50, b""), data[12:16]
    raw_ip = current if any(current) else asked
    ip = socket.inet_ntoa(raw_ip) if len(raw_ip) == 4 and any(raw_ip) else None
    return Announcement(mac=mac, name=name, ip=ip)


def _fqdn(value: bytes) -> str:
    """Option 81: flags, then the name as text or, with bit 2 set, as DNS labels."""
    if len(value) < 4:
        return ""
    body = value[3:]
    if not value[0] & 0x04:
        return body.decode("utf-8", "replace").strip("\x00").split(".")[0]
    length = body[0]
    return body[1 : 1 + length].decode("utf-8", "replace")


class DhcpListener(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.transport: asyncio.DatagramTransport | None = None
        self.error: str | None = None
        self.heard = 0
        self.last_heard: float | None = None
        self._recent: dict[tuple[str, str], float] = {}
        self._queue: asyncio.Queue[Announcement] = asyncio.Queue(maxsize=200)
        self._worker: asyncio.Task[None] | None = None

    @property
    def listening(self) -> bool:
        return self.transport is not None

    async def start(self) -> None:
        self.error = None
        if not settings.dhcp_listener_enabled:
            return
        try:
            transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
                lambda: self, local_addr=("0.0.0.0", DHCP_PORT), allow_broadcast=True
            )
        except PermissionError:
            self.error = "Homelable is not allowed to use the DHCP port. Run the installer again to grant it."
        except OSError as exc:
            self.error = f"The DHCP port is in use, perhaps by a DHCP server on this machine ({exc.strerror})."
        else:
            self.transport = transport
            self._worker = asyncio.create_task(self._work())
            logger.info("Listening for the names devices announce when they join the network")
        if self.error:
            logger.warning("Not listening for device names: %s", self.error)

    async def stop(self) -> None:
        if self._worker:
            self._worker.cancel()
            self._worker = None
        if self.transport:
            self.transport.close()
            self.transport = None

    def datagram_received(self, data: bytes, addr: tuple[str | Any, int]) -> None:
        try:
            found = parse_request(data)
        except (IndexError, ValueError, OSError, struct.error):
            return
        if found is None:
            return
        now, key = time.monotonic(), (found.mac, found.name)
        if now - self._recent.get(key, -_REPEAT_SECONDS) < _REPEAT_SECONDS:
            return
        if len(self._recent) > 1000:
            self._recent = {k: t for k, t in self._recent.items() if now - t < _REPEAT_SECONDS}
        try:
            self._queue.put_nowait(found)
        except asyncio.QueueFull:
            return
        self._recent[key] = now
        self.heard += 1
        self.last_heard = time.time()

    async def _work(self) -> None:
        while True:
            found = await self._queue.get()
            try:
                async with AsyncSessionLocal() as db:
                    await remember(db, found.mac, found.name, found.ip)
                    # By MAC alone: the address asked for may be another device's by now.
                    changed = await apply_heard(db, [Heard("dhcp", found.name, mac=found.mac)])
                    await mark_seen(db, found.mac)
                    await db.commit()
                logger.info("Heard %s announce itself as %r (%d device(s) renamed)", found.mac, found.name, changed)
            except Exception as exc:  # one bad write must not stop the listening
                logger.warning("Could not record a device name: %s", exc)


listener = DhcpListener()
