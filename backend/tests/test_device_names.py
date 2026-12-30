"""Names: typed ones fill a gap, announced ones win, and every change is on record."""

import asyncio
import struct
from unittest.mock import MagicMock

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Design, HeardName, InventoryDevice, Rack, RackDevice
from app.services import dhcp_listener, name_probe, scanner
from app.services.device_merge import merge_devices
from app.services.device_names import (
    Heard,
    announce,
    apply_heard,
    apply_remembered,
    clean_name,
    fill,
    import_list,
    parse_list,
    remember,
)

MAC = "02:00:00:00:00:01"


async def _add(db: AsyncSession, **fields) -> InventoryDevice:
    device = InventoryDevice(**{"ip": "10.0.0.9", "status": "pending", "services": [], "properties": [], **fields})
    db.add(device)
    await db.commit()
    return device


@pytest.mark.parametrize("raw", [
    None, "", "  ", "localhost", "Unknown", "10.0.0.4", "10-0-0-4", "aa:bb:cc:dd:ee:ff", "aabbccddeeff",
    "1b4e28ba-2fa1-11d2-883f-0016d3cca427.local.", "*",
])
def test_placeholders_and_addresses_are_not_names(raw):
    assert clean_name(raw) is None


@pytest.mark.parametrize(("raw", "name"), [
    ("nas.local.", "nas.local"), (" Living\n Room  TV\x00", "Living Room TV"), ("ESP_12AB34", "ESP_12AB34"),
    ("Büro", "Büro"), ("deadbeef-nas", "deadbeef-nas"),
])
def test_names_are_tidied(raw, name):
    assert clean_name(raw) == name


async def test_an_announced_name_replaces_a_typed_one(db_session):
    device = await _add(db_session, label="Office thing", hostname="typed")
    assert announce(device, "dhcp", "printer-01")
    await db_session.commit()
    assert (device.label, device.hostname) == ("printer-01", "printer-01")
    entry = device.name_history[0]
    assert (entry["old"], entry["new"], entry["source"]) == ("Office thing", "printer-01", "dhcp")


async def test_a_typed_name_is_replaced_again_when_the_device_speaks(db_session):
    device = await _add(db_session)
    announce(device, "mdns", "nas.local")
    await db_session.commit()
    device.label = "My NAS"
    await db_session.commit()
    assert device.name_history[0]["source"] == "homelable"
    announce(device, "mdns", "nas.local")
    await db_session.commit()
    assert device.label == "nas"
    assert [e["new"] for e in device.name_history] == ["nas", "My NAS", "nas"]


async def test_the_result_does_not_depend_on_who_answered_last(db_session):
    device = await _add(db_session)
    announce(device, "bonjour", "Living Room TV")
    announce(device, "netbios", "TV-1234")
    announce(device, "mdns", "tv.local")
    assert (device.label, device.hostname) == ("Living Room TV", "tv.local")
    assert not announce(device, "netbios", "TV-1234")
    assert device.label == "Living Room TV"


async def test_the_same_name_with_local_is_not_a_change_of_hostname(db_session):
    device = await _add(db_session, hostname="nas.local", label="nas")
    assert not announce(device, "dhcp", "NAS".lower())
    assert device.hostname == "nas.local"


async def test_an_imported_device_keeps_its_name(db_session):
    device = await _add(db_session, label="vm-web", ieee_address="pve-node-101")
    announce(device, "dhcp", "debian")
    assert (device.label, device.hostname) == ("vm-web", "debian")


async def test_a_name_from_elsewhere_only_fills_a_gap(db_session):
    device = await _add(db_session, label="Mine")
    assert fill(device, "from-router")
    assert (device.label, device.hostname) == ("Mine", "from-router")
    assert not fill(device, "other")


async def test_mac_beats_a_reused_address(db_session):
    device = await _add(db_session, mac="02:00:00:00:00:99")
    assert await apply_heard(db_session, [Heard("dhcp", "phone", ip="10.0.0.9", mac=MAC)]) == 0
    assert device.label is None


async def test_a_rename_reaches_the_rack_label(db_session):
    device = await _add(db_session, label="Old name")
    design = Design(name="R", design_type="rack")
    db_session.add(design)
    await db_session.flush()
    rack = Rack(design_id=design.id, name="R1")
    db_session.add(rack)
    await db_session.flush()
    mounts = [
        RackDevice(design_id=design.id, rack_id=rack.id, device_id=device.id, label=label)
        for label in ("Old name", "Custom strip")
    ]
    db_session.add_all(mounts)
    await db_session.commit()
    announce(device, "dhcp", "switch-1")
    await db_session.commit()
    assert [m.label for m in mounts] == ["switch-1", "Custom strip"]


async def test_history_is_capped(db_session):
    device = await _add(db_session, label="n")
    for i in range(35):
        device.label = f"n{i}"
        await db_session.commit()
    assert len(device.name_history) == 30
    assert device.name_history[0]["new"] == "n34"


async def test_a_name_heard_before_the_scan_is_used_once(db_session):
    await remember(db_session, MAC, "camera-porch", None)
    await db_session.commit()
    device = await _add(db_session, mac=MAC)
    assert await apply_remembered(db_session) == 1
    device.label = "Porch"
    await db_session.commit()
    assert await apply_remembered(db_session) == 0
    assert device.label == "Porch"


async def test_merging_keeps_dns_and_announced_names(db_session):
    a = await _add(db_session, dns_names=["a.example"], announced_names={"dhcp": {"name": "a", "at": ""}})
    b = await _add(db_session, dns_names=["b.example", "a.example"], announced_names={"mdns": {"name": "b", "at": ""}})
    await merge_devices(db_session, a, [b])
    assert a.dns_names == ["a.example", "b.example"]
    assert set(a.announced_names) == {"dhcp", "mdns"}


# ── pasted lists ────────────────────────────────────────────────────────────


def test_a_list_is_read_in_any_layout():
    text = """ip,mac,name
10.0.0.1,02-00-00-00-00-01,router
Kitchen Echo\t10.0.0.2\t02:00:00:00:00:02
"nas";"10.0.0.3"
no address here
10.0.0.4,,Unknown
"""
    assert parse_list(text) == [
        ("10.0.0.1", MAC, "router"),
        ("10.0.0.2", "02:00:00:00:00:02", "Kitchen Echo"),
        ("10.0.0.3", None, "nas"),
    ]


async def test_importing_names_only_the_nameless(db_session):
    bare = await _add(db_session, mac=MAC)
    named = await _add(db_session, ip="10.0.0.3", label="Mine", hostname="mine")
    result = await import_list(db_session, f"10.0.0.200,{MAC},Echo Dot\n10.0.0.3,,nas\n10.0.0.77,,ghost")
    assert result == {"read": 3, "named": 1, "already_named": 1, "not_found": 1}
    # Spaces do not belong in a host name.
    assert (bare.label, bare.hostname, named.label) == ("Echo Dot", None, "Mine")


async def test_api(client: AsyncClient, headers, db_session):
    device = await _add(db_session)
    assert (await client.post("/api/v1/scan/names", json={"text": ""})).status_code == 401
    res = await client.post("/api/v1/scan/names", json={"text": "10.0.0.9,,desk-lamp"}, headers=headers)
    assert res.json()["named"] == 1
    res = await client.patch(
        f"/api/v1/scan/pending/{device.id}",
        json={"dns_names": ["https://Lamp.Example.com/login", "lamp.example.com", " "], "name_history": []},
        headers=headers,
    )
    body = res.json()
    assert body["dns_names"] == ["lamp.example.com"]
    assert body["name_history"][0]["new"] == "desk-lamp"  # not writable
    status = (await client.get("/api/v1/scan/names/listener", headers=headers)).json()
    assert (status["enabled"], status["listening"]) == (False, False)


# ── asking devices ──────────────────────────────────────────────────────────


def _netbios_answer(*entries: tuple[str, int, int]) -> bytes:
    body = bytes([len(entries)]) + b"".join(
        name.ljust(15).encode() + bytes([suffix]) + struct.pack(">H", flags) for name, suffix, flags in entries
    )
    header = struct.pack(">HHHHHH", 1, 0x8400, 0, 1, 0, 0)
    name = b"\x20" + b"CK" + b"A" * 30 + b"\x00"
    return header + name + struct.pack(">HHIH", 0x21, 1, 0, len(body)) + body


def _mdns_answer(question: bytes, alias: str) -> bytes:
    name = question[12:-4]
    target = b"".join(bytes([len(p)]) + p.encode() for p in alias.split(".")) + b"\x00"
    return struct.pack(">HHHHHH", 0, 0x8400, 0, 1, 0, 0) + name + struct.pack(">HHIH", 12, 1, 10, len(target)) + target


def test_netbios_picks_the_computer_not_the_workgroup():
    answer = _netbios_answer(("WORKGROUP", 0, 0x8400), ("DESK-PC", 0x20, 0x0400), ("DESK-PC", 0, 0x0400))
    assert name_probe.parse_netbios(answer) == "DESK-PC"
    for cut in range(len(answer)):
        name_probe.parse_netbios(answer[:cut])  # never raises


class _Device(asyncio.DatagramProtocol):
    def __init__(self, answer):
        self.answer = answer

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        self.transport.sendto(self.answer(data), addr)


async def test_probing_real_sockets(monkeypatch):
    loop = asyncio.get_running_loop()
    netbios, _ = await loop.create_datagram_endpoint(
        lambda: _Device(lambda _q: _netbios_answer(("DESK-PC", 0, 0))), local_addr=("127.0.0.1", 0))
    mdns, _ = await loop.create_datagram_endpoint(
        lambda: _Device(lambda q: _mdns_answer(q, "desk.local")), local_addr=("127.0.0.1", 0))
    monkeypatch.setattr(name_probe, "NETBIOS_PORT", netbios.get_extra_info("sockname")[1])
    monkeypatch.setattr(name_probe, "MDNS_PORT", mdns.get_extra_info("sockname")[1])
    try:
        heard = await name_probe.probe_names({"127.0.0.1", "127.0.0.2", "fe80::1"}, wait=0.1)
    finally:
        netbios.close()
        mdns.close()
    assert heard == [Heard("netbios", "DESK-PC", ip="127.0.0.1"), Heard("mdns", "desk.local", ip="127.0.0.1")]


def test_mdns_service_names():
    def info(server="x.local.", **properties):
        return MagicMock(server=server, properties={k.encode(): v.encode() for k, v in properties.items()})

    cast = scanner._mdns_names("_googlecast._tcp.local.", "Hub-0a1b2c._googlecast._tcp.local.", info(fn="Kitchen hub"))
    assert ("bonjour", "Kitchen hub") in [(s, n) for _, s, n in cast]
    raop = scanner._mdns_names("_raop._tcp.local.", "AABBCCDDEEFF@Den._raop._tcp.local.", info())
    assert ("bonjour", "Den") in [(s, n) for _, s, n in raop]
    http = scanner._mdns_names("_http._tcp.local.", "Some web page._http._tcp.local.", info("nas.local."))
    assert http == [(0, "mdns", "nas.local")]


# ── listening ───────────────────────────────────────────────────────────────


def _dhcp(name: bytes | None = b"porch-cam", *, kind=3, op=1, fqdn=None, ip=b"\x0a\x00\x00\x09") -> bytes:
    packet = bytes([op, 1, 6, 0]) + b"\0" * 24 + bytes.fromhex(MAC.replace(":", "")) + b"\0" * 10 + b"\0" * 192
    packet += b"\x63\x82\x53\x63" + bytes([53, 1, kind, 50, 4]) + ip
    if name is not None:
        packet += bytes([12, len(name)]) + name
    if fqdn is not None:
        packet += bytes([81, len(fqdn)]) + fqdn
    return packet + b"\xff"


def test_dhcp_requests_are_read():
    assert dhcp_listener.parse_request(_dhcp()) == dhcp_listener.Announcement(MAC, "porch-cam", "10.0.0.9")
    assert dhcp_listener.parse_request(_dhcp(None, fqdn=b"\x00\x00\x00desk.lan")).name == "desk"
    assert dhcp_listener.parse_request(_dhcp(None, fqdn=b"\x04\x00\x00\x04desk\x03lan\x00")).name == "desk"


def test_anything_else_is_ignored():
    for packet in (b"", _dhcp(op=2), _dhcp(kind=7), _dhcp(None), _dhcp(b"localhost")):
        assert dhcp_listener.parse_request(packet) is None
    for cut in range(236, len(_dhcp())):
        dhcp_listener.parse_request(_dhcp()[:cut])  # never raises


@pytest.fixture
def listening(monkeypatch, db_session):
    class _Session:
        async def __aenter__(self):
            return db_session

        async def __aexit__(self, *_):
            return None

    monkeypatch.setattr(dhcp_listener.settings, "dhcp_listener_enabled", True)
    monkeypatch.setattr(dhcp_listener, "AsyncSessionLocal", _Session)
    monkeypatch.setattr(dhcp_listener, "DHCP_PORT", 0)
    return dhcp_listener.DhcpListener()


async def test_a_device_joining_is_named_at_once(listening, db_session):
    device = await _add(db_session, mac=MAC, label="Typed")
    sent = []
    await listening.start()
    try:
        assert listening.listening
        port = listening.transport.get_extra_info("sockname")[1]
        client, _ = await asyncio.get_running_loop().create_datagram_endpoint(
            lambda: _Device(lambda q: sent.append(q) or b""), remote_addr=("127.0.0.1", port))
        for _ in range(3):
            client.sendto(_dhcp())
        client.sendto(b"junk")
        await asyncio.sleep(0.2)
        client.close()
    finally:
        await listening.stop()
    assert device.label == "porch-cam"
    assert listening.heard == 1  # the repeats were ignored
    assert sent == []  # and nothing was ever answered
    assert (await db_session.get(HeardName, MAC)).name == "porch-cam"


async def test_a_busy_port_is_reported_not_fatal(listening, monkeypatch):
    other, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        asyncio.DatagramProtocol, local_addr=("0.0.0.0", 0))
    monkeypatch.setattr(dhcp_listener, "DHCP_PORT", other.get_extra_info("sockname")[1])
    try:
        await listening.start()
    finally:
        other.close()
    assert not listening.listening
    assert "in use" in listening.error


async def test_off_by_default(monkeypatch):
    listener = dhcp_listener.DhcpListener()
    await listener.start()
    assert not listener.listening
    assert listener.error is None
