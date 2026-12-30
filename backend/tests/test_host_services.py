"""This machine's own services: the helper, folding its list in, the directory, and service pages."""

import asyncio
import importlib.util
import json
import socket
import sys
from pathlib import Path

import pytest

from app.db.models import Document, InventoryDevice
from app.services import directory, host_services, scanner
from app.services.doc_template import service_url
from app.services.host_services import apply, fold, friendly
from app.services.inventory_sync import keep_pages, merge_services

HELPER = Path(__file__).parents[2] / "scripts" / "host-services" / "host-services.py"


@pytest.fixture(autouse=True)
def _no_web_probe(monkeypatch):
    async def nothing(services, ip):
        return None

    monkeypatch.setattr(host_services, "_probe_web", nothing)


@pytest.fixture(scope="module")
def helper():
    spec = importlib.util.spec_from_file_location("host_services_helper", HELPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _service(unit, *ports, state="running", program="python3.11", **extra):
    return {
        "unit": unit, "description": f"About {unit}", "state": state, "program": program, "folder": None,
        "ports": [{"port": p, "protocol": "tcp", "local": local} for p, local in ports], **extra,
    }


def _report(*services, sites=()):
    return {
        "format": 1,
        "machine": {"hostname": "pi", "ips": ["10.0.0.5"], "macs": ["02:00:00:00:00:05"]},
        "services": list(services),
        "sites": [{"url": url, "to": to} for url, to in sites],
    }


async def _pi(db, services=None, **fields):
    device = InventoryDevice(ip="10.0.0.5", label="Pi", status="pending", services=services or [], properties=[], **fields)
    db.add(device)
    await db.commit()
    return device


def _named(device, name):
    return next(s for s in device.services if s["service_name"] == name)


# ── folding in ──────────────────────────────────────────────────────────────


async def test_a_local_service_gets_its_web_address_and_name(db_session):
    pi = await _pi(db_session)
    report = _report(_service("tracker-backend.service", (8000, True)), sites=[("https://tracker.home.example", "localhost:8000")])
    assert await apply(db_session, report) == 1
    service = pi.services[0]
    assert (service["service_name"], service["host"], service["state"]) == ("Tracker", "https://tracker.home.example", "running")
    assert service["description"] == "About tracker-backend.service"
    # The same list again changes nothing.
    assert await apply(db_session, report) == 0


async def test_what_the_user_typed_stays(db_session):
    pi = await _pi(db_session)
    report = _report(_service("backrest.service", (9898, False)))
    await apply(db_session, report)
    pi.services = [{**pi.services[0], "service_name": "Backups", "description": "Nightly copies", "host": "https://b.example"}]
    await apply(db_session, _report(_service("backrest.service", (9898, False)), sites=[("https://new.example", "127.0.0.1:9898")]))
    service = pi.services[0]
    assert (service["service_name"], service["description"], service["host"]) == ("Backups", "Nightly copies", "https://b.example")


async def test_a_found_address_follows_caddy(db_session):
    pi = await _pi(db_session)
    unit = _service("app.service", (8000, True))
    await apply(db_session, _report(unit, sites=[("https://one.example", "localhost:8000")]))
    await apply(db_session, _report(unit, sites=[("https://two.example", "localhost:8000")]))
    assert pi.services[0]["host"] == "https://two.example"
    await apply(db_session, _report(unit))
    assert "host" not in pi.services[0]


async def test_a_guess_from_the_port_gives_way_but_a_right_one_stays(db_session):
    guess = scanner.fingerprint_ports([{"port": p, "protocol": "tcp"} for p in (8000, 9090)])
    pi = await _pi(db_session, services=[*guess, {"port": 5000, "protocol": "tcp", "service_name": "My thing"}])
    await apply(
        db_session,
        _report(_service("tracker.service", (8000, False)), _service("cockpit.service", (9090, False)), _service("x.service", (5000, False))),
    )
    assert [s["service_name"] for s in pi.services] == ["Tracker", "Cockpit", "My thing"]


async def test_moves_stops_and_removals(db_session):
    pi = await _pi(db_session)
    await apply(db_session, _report(_service("a.service", (8000, False)), _service("b.service", (8100, False))))
    pi.services = [{**s, "doc_id": s["unit"]} for s in pi.services]
    await apply(db_session, _report(_service("a.service", (8001, False)), _service("b.service", state="failed", program=None)))
    a, b = pi.services
    assert (a["port"], a["doc_id"]) == (8001, "a.service")
    assert (b["port"], b["state"]) == (8100, "failed")
    await apply(db_session, _report(_service("a.service", (8001, False))))
    assert pi.services[1]["state"] == "removed"
    assert len(pi.services) == 2


async def test_services_without_ports_are_listed_and_noise_is_not(db_session):
    pi = await _pi(db_session)
    await apply(
        db_session,
        _report(
            _service("nightly-copy.service", state="scheduled", program=None),
            _service(None, (45000, True), program="node"),
            _service(None, (3000, True), program="node"),
            _service("app.service", (8000, False), (41000, True)),
        ),
    )
    assert [(s["service_name"], s.get("port")) for s in pi.services] == [("Nightly Copy", None), ("App", 8000)]


async def test_a_site_on_another_device_lands_there(db_session):
    await _pi(db_session)
    orange = InventoryDevice(ip="10.0.0.8", label="Orange", status="pending", services=[], properties=[])
    db_session.add(orange)
    await db_session.commit()
    await apply(db_session, _report(sites=[("https://ha.example", "10.0.0.8:8123"), ("https://docs.example", None)]))
    assert orange.services[0]["service_name"] == "Home Assistant"
    assert (orange.services[0]["port"], orange.services[0]["host"]) == (8123, "https://ha.example")


async def test_the_web_server_is_one_line_and_the_directory_is_none(db_session):
    pi = await _pi(db_session, services=[{"port": 443, "protocol": "tcp", "service_name": "HTTPS"}])
    await apply(
        db_session,
        _report(
            _service("caddy.service", (80, False), (443, False), (2019, True), program="caddy"),
            _service("homelable.service", (8001, True)),
            sites=[("https://directory.example", "localhost:8001"), ("https://homelable.example", "localhost:8001")],
        ),
    )
    assert [(s["service_name"], s["port"]) for s in pi.services] == [("Caddy", 443), ("Caddy", 80), ("Homelable", 8001)]
    assert pi.services[2]["host"] == "https://homelable.example"
    assert directory.entries([pi])[0]["name"] == "Homelable" and len(directory.entries([pi])) == 1


async def test_the_machine_is_added_when_unknown_and_found_by_mac(db_session):
    await apply(db_session, _report(_service("a.service", (8000, False))))
    again = _report(_service("a.service", (8000, False)))
    again["machine"]["ips"] = ["10.0.0.99"]
    await apply(db_session, again)
    from sqlalchemy import select

    assert len((await db_session.execute(select(InventoryDevice))).scalars().all()) == 1


def test_names():
    assert friendly("asset-tracker.service") == "Asset Tracker"
    assert friendly("WGDashboard.service") == "WGDashboard"


def test_other_writers_keep_the_page_and_the_description():
    base = [{"port": 80, "protocol": "tcp", "service_name": "Site", "doc_id": "d", "description": "x", "directory": False}]
    scanned = merge_services(base, [{"port": 80, "protocol": "tcp", "service_name": "HTTP"}], discovered=True)
    assert scanned == base
    assert keep_pages(base, [{"port": 80, "protocol": "tcp", "service_name": "Site"}])[0]["doc_id"] == "d"
    assert fold(base, [])[0] == base[0]


# ── asking the helper ───────────────────────────────────────────────────────


async def test_a_real_helper_answers_over_a_socket(tmp_path, monkeypatch):
    path = str(tmp_path / "h.sock")

    async def serve(reader, writer):
        process = await asyncio.create_subprocess_exec(sys.executable, "-I", str(HELPER), stdout=asyncio.subprocess.PIPE)
        out, _ = await process.communicate()
        writer.write(out)
        writer.close()

    monkeypatch.setattr(host_services.settings, "host_services_socket", path)
    with socket.socket() as listening:
        listening.bind(("0.0.0.0", 0))
        listening.listen()
        port = listening.getsockname()[1]
        server = await asyncio.start_unix_server(serve, path)
        try:
            report = await host_services.ask()
        finally:
            server.close()
    mine = [p for s in report["services"] for p in s["ports"] if p["port"] == port]
    assert mine == [{"port": port, "protocol": "tcp", "local": False}]
    assert report["machine"]["hostname"]


@pytest.mark.parametrize("reply", [b"", b"not json", json.dumps({"format": 99}).encode()])
async def test_a_bad_answer_is_reported(tmp_path, monkeypatch, reply, client, headers):
    path = str(tmp_path / "h.sock")

    async def serve(reader, writer):
        writer.write(reply)
        writer.close()

    monkeypatch.setattr(host_services.settings, "host_services_socket", path)
    assert (await client.post("/api/v1/directory/refresh", headers=headers)).json()["available"] is False
    server = await asyncio.start_unix_server(serve, path)
    try:
        body = (await client.post("/api/v1/directory/refresh", headers=headers)).json()
    finally:
        server.close()
    assert body["available"] and body["error"]
    assert (await client.post("/api/v1/directory/refresh")).status_code == 401


def test_the_helper_reads_caddy_without_its_secrets(helper):
    servers = {
        "s": {
            "listen": [":443"],
            "routes": [
                {
                    "match": [{"host": ["*.home.example"]}],
                    "handle": [
                        {
                            "handler": "subroute",
                            "routes": [
                                {
                                    "match": [{"host": ["lab.home.example"]}],
                                    "handle": [
                                        {
                                            "handler": "subroute",
                                            "routes": [
                                                {
                                                    "match": [{"path": ["/api/*"]}],
                                                    "handle": [{"handler": "reverse_proxy", "upstreams": [{"dial": "localhost:8001"}],
                                                                "headers": {"request": {"set": {"X-Key": ["SECRET"]}}}}],
                                                },
                                                {"handle": [{"handler": "file_server"}]},
                                            ],
                                        }
                                    ],
                                },
                                {"match": [{"host": ["files.home.example"]}], "handle": [{"handler": "file_server"}]},
                            ],
                        }
                    ],
                }
            ],
        },
        "odd": {
            "listen": [":3380"],
            "automatic_https": {"skip": ["lan.example"]},
            "routes": [{"match": [{"host": ["lan.example"]}], "handle": [{"handler": "file_server"}]}],
        },
        "plain": {
            "listen": [":80"],
            "routes": [{"match": [{"host": ["old.example"]}], "handle": [{"handler": "reverse_proxy", "upstreams": [{"dial": "10.0.0.8:80"}]}]}],
        },
    }
    assert helper.caddy_sites(servers) == [
        {"url": "https://lab.home.example", "to": "localhost:8001"},
        {"url": "https://files.home.example", "to": None},
        {"url": "http://lan.example:3380", "to": None},
        {"url": "http://old.example", "to": "10.0.0.8:80"},
    ]


def test_the_helper_reads_addresses(helper):
    assert helper.address("0100007F").is_loopback
    assert not helper.address("00000000").is_loopback
    assert helper.address("00000000000000000000000001000000").is_loopback


def test_the_helper_cannot_change_anything():
    source = HELPER.read_text()
    assert '"show"' in source
    for word in ("shell=True", "os.system", "os.remove", "os.kill", '"w"', "sys.stdin", '"start"', '"stop"', "os.environ"):
        assert word not in source


# ── the directory ───────────────────────────────────────────────────────────


async def test_the_directory_needs_no_login_and_shows_only_links(client, db_session, monkeypatch):
    await _pi(
        db_session,
        mac="02:00:00:00:00:05",
        notes="private note",
        services=[
            {"port": 8000, "protocol": "tcp", "service_name": "Tracker <b>", "host": "https://t.example", "description": "Things & stuff", "unit": "t.service", "folder": "/home/me"},
            {"port": 8001, "protocol": "tcp", "service_name": "Inside only", "local": True, "directory": True},
            {"port": 10000, "protocol": "tcp", "service_name": "Webmin", "unit": "webmin.service", "web": True, "scheme": "https"},
            {"port": 5355, "protocol": "tcp", "service_name": "Resolver", "unit": "r.service"},
            {"port": 80, "protocol": "tcp", "service_name": "HTTP", "category": "web"},
            {"port": 8123, "protocol": "tcp", "service_name": "Home Assistant", "category": "automation"},
            {"port": 3000, "protocol": "tcp", "service_name": "Hidden", "host": "h.example", "directory": False},
            {"port": 3001, "protocol": "tcp", "service_name": "Gone", "host": "g.example", "state": "removed"},
        ],
    )
    db_session.add(InventoryDevice(ip="10.0.0.6", label="Secret box", status="hidden", services=[{"service_name": "S", "host": "s.example"}]))
    await db_session.commit()
    reply = await client.get("/api/v1/directory")
    page = reply.text
    assert reply.status_code == 200
    names = [item["name"] for item in directory.entries((await db_session.execute(_all())).scalars())]
    assert names == ["Home Assistant", "Tracker <b>", "Webmin"]
    assert "Tracker &lt;b&gt;" in page and "Things &amp; stuff" in page and 'href="https://10.0.0.5:10000"' in page
    for private in ("private note", "/home/me", "t.service", "02:00", "Secret box", "Inside only"):
        assert private not in page
    assert "default-src 'none'" in reply.headers["content-security-policy"]
    monkeypatch.setattr(directory.settings, "directory_enabled", False)
    assert (await client.get("/api/v1/directory")).status_code == 404


def _all():
    from sqlalchemy import select

    return select(InventoryDevice)


def test_links():
    assert service_url({"service_name": "x", "unit": "nightly.service"}, "10.0.0.5") is None
    assert service_url({"port": 8001, "service_name": "x", "local": True}, "10.0.0.5") is None
    assert service_url({"port": 9090, "service_name": "Cockpit", "scheme": "https"}, "10.0.0.5") == "https://10.0.0.5:9090"


# ── service pages ───────────────────────────────────────────────────────────


async def test_a_service_page_is_live_and_named_after_its_service(client, headers, db_session):
    service = {"port": 9898, "protocol": "tcp", "service_name": "Backrest", "unit": "backrest.service", "state": "running"}
    pi = await _pi(db_session, services=[service])
    ask = {"device_id": pi.id, "port": 9898, "protocol": "tcp", "service_name": "Backrest"}
    page = (await client.post("/api/v1/documents/for-service", json=ask, headers=headers)).json()
    assert (page["title"], page["live"], page["facts_device_id"]) == ("Backrest", True, pi.id)
    assert "sudo systemctl restart backrest" in page["live_blocks"]["service-commands"]
    assert "| Status | Running |" in page["live_blocks"]["service"]
    folder = await db_session.get(Document, page["parent_id"])
    assert (folder.kind, folder.title) == ("folder", "Services")
    # Asking again opens the same page.
    assert (await client.post("/api/v1/documents/for-service", json=ask, headers=headers)).json()["id"] == page["id"]

    # An edit from a screen that knows nothing of pages renames it and keeps the link.
    edited = [{**service, "service_name": "Backups", "description": "Nightly"}]
    await client.patch(f"/api/v1/scan/pending/{pi.id}", json={"services": edited}, headers=headers)
    page = (await client.get(f"/api/v1/documents/{page['id']}", headers=headers)).json()
    assert page["title"] == "Backups"
    assert "| What it is | Nightly |" in page["live_blocks"]["service"]
    refused = await client.patch(f"/api/v1/documents/{page['id']}", json={"title": "Other"}, headers=headers)
    assert refused.status_code == 400
    found = (await client.get("/api/v1/documents/search?q=nightly", headers=headers)).json()["hits"]
    assert [hit["doc_id"] for hit in found] == [page["id"]]

    # The device's page links to it; files that leave the app carry no app-only links.
    device_page = (
        await client.post("/api/v1/documents", json={"kind": "device", "title": "Pi", "device_id": pi.id}, headers=headers)
    ).json()
    assert f"[Backups](#doc={page['id']})" in device_page["live_blocks"]["services"]
    from app.services.doc_live import expand

    assert "#doc=" not in expand(device_page["body"], device_page["live_blocks"])

    # Rewriting it keeps it a service page.
    again = (await client.post(f"/api/v1/documents/{page['id']}/regenerate", headers=headers)).json()
    assert "service" in again["live_blocks"]

    # The page outlives the service.
    await client.delete(f"/api/v1/scan/pending/{pi.id}", headers=headers)
    page = (await client.get(f"/api/v1/documents/{page['id']}", headers=headers)).json()
    assert "No longer in the inventory" in page["live_blocks"]["service"]
    assert "Nightly" in page["live_blocks"]["service"]


async def test_a_service_page_needs_a_known_service(client, headers, db_session):
    pi = await _pi(db_session)
    ask = {"device_id": pi.id, "port": 1, "protocol": "tcp", "service_name": "x"}
    assert (await client.post("/api/v1/documents/for-service", json=ask, headers=headers)).status_code == 404
    assert (await client.post("/api/v1/documents/for-service", json={**ask, "device_id": "no"}, headers=headers)).status_code == 404
