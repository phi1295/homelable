"""Ask devices on the network what they are called.

Two small questions, each sent straight to the device: NetBIOS (Windows, Samba,
printers) and mDNS (Apple, Linux, printers, smart speakers). Both are plain UDP
and need no privilege. Nothing is ever changed on a device.
"""

import asyncio
import logging
import secrets
import struct
from collections.abc import Callable, Iterable
from typing import Any

from app.services.device_names import Heard

logger = logging.getLogger(__name__)

NETBIOS_PORT = 137
MDNS_PORT = 5353


def netbios_query(transaction: int) -> bytes:
    """A node status request for the wildcard name (RFC 1002, 4.2.17)."""
    name = b"\x20" + b"CK" + b"A" * 30 + b"\x00"
    return struct.pack(">HHHHHH", transaction, 0, 1, 0, 0, 0) + name + struct.pack(">HH", 0x21, 1)


def parse_netbios(data: bytes) -> str | None:
    """The computer's own name from a node status response."""
    try:
        offset = 12
        # The answer repeats the name it was asked for, in full or as a pointer.
        if data[offset] & 0xC0 == 0xC0:
            offset += 2
        else:
            while data[offset]:
                offset += data[offset] + 1
            offset += 1
        kind = struct.unpack_from(">H", data, offset)[0]
        if kind != 0x21:
            return None
        offset += 10
        count = data[offset]
        offset += 1
        for index in range(count):
            entry = data[offset + index * 18 : offset + index * 18 + 18]
            if len(entry) < 18:
                return None
            flags = struct.unpack(">H", entry[16:18])[0]
            # Suffix 0 is the workstation name; the group bit marks a workgroup.
            if entry[15] == 0 and not flags & 0x8000:
                return entry[:15].decode("cp437", "replace").rstrip(" \x00") or None
    except (IndexError, struct.error):
        pass
    return None


def mdns_query(ip: str) -> bytes:
    """"What is the name of this address?", asking for the answer to come back directly."""
    labels = [*reversed(ip.split(".")), "in-addr", "arpa"]
    name = b"".join(bytes([len(label)]) + label.encode() for label in labels) + b"\x00"
    return struct.pack(">HHHHHH", 0, 0, 1, 0, 0, 0) + name + struct.pack(">HH", 12, 0x8001)


def parse_mdns(data: bytes) -> str | None:
    try:
        from zeroconf import DNSIncoming, DNSPointer  # type: ignore[attr-defined]
    except ImportError:
        return None
    try:
        for record in DNSIncoming(data).answers():
            if isinstance(record, DNSPointer) and record.name.lower().rstrip(".").endswith(".in-addr.arpa"):
                return str(record.alias).rstrip(".") or None
    except Exception as exc:  # a malformed packet is the sender's problem
        logger.debug("Unreadable mDNS answer: %s", exc)
    return None


class _Collector(asyncio.DatagramProtocol):
    def __init__(self, asked: set[str], parse: Callable[[bytes], str | None]) -> None:
        self.asked, self.parse = asked, parse
        self.names: dict[str, str] = {}

    def datagram_received(self, data: bytes, addr: tuple[str | Any, int]) -> None:
        # Only an answer from a device that was asked counts.
        if addr[0] in self.asked and (name := self.parse(data)):
            self.names[addr[0]] = name

    def error_received(self, exc: Exception) -> None:
        pass  # "port unreachable" from a device that does not speak it


async def _ask(
    ips: list[str], port: int, query: Callable[[str], bytes], parse: Callable[[bytes], str | None], wait: float
) -> dict[str, str]:
    transport, collector = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: _Collector(set(ips), parse), local_addr=("0.0.0.0", 0)
    )
    try:
        # Twice: a sleeping Wi-Fi device often misses the first packet.
        for _ in range(2):
            for index, ip in enumerate(ips):
                if ip not in collector.names:
                    transport.sendto(query(ip), (ip, port))
                if index % 50 == 49:
                    await asyncio.sleep(0.02)
            await asyncio.sleep(wait)
    finally:
        transport.close()
    return collector.names


async def probe_names(ips: Iterable[str], *, wait: float = 1.5) -> list[Heard]:
    """Ask every address both questions. Never raises: a scan does not fail over a name."""
    targets = sorted({ip for ip in ips if ip.count(".") == 3})
    if not targets:
        return []
    answers = await asyncio.gather(
        _ask(targets, NETBIOS_PORT, lambda _ip: netbios_query(secrets.randbelow(65536)), parse_netbios, wait),
        _ask(targets, MDNS_PORT, mdns_query, parse_mdns, wait),
        return_exceptions=True,
    )
    heard: list[Heard] = []
    for source, answer in zip(("netbios", "mdns"), answers, strict=True):
        if isinstance(answer, BaseException):
            logger.warning("Asking devices for their %s names failed: %s", source, answer)
            continue
        heard += [Heard(source, name, ip=ip) for ip, name in answer.items()]
    return heard
