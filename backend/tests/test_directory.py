"""The directory: what gets a card, the link it gets, arranging it, and what visitors can see."""

import importlib.machinery
import importlib.util
import json
import re
import socket
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from app.api.routes import directory as directory_routes
from app.api.routes import scan as scan_routes
from app.core import scheduler as scheduler_module
from app.db.models import DirectoryState, InventoryDevice, ScanRun
from app.services import directory, directory_layout, host_services
from app.services.device_names import announce, recover_typed_names
from app.services.directory_survey import survey
from app.services.host_services import apply

COMMAND = Path(__file__).parents[2] / "scripts" / "host-services" / "directory"
PATTERNS = [
    {"url": "https://{}.home.example", "to": "{}.local", "port": "80", "ports": {"hub": "8123"}, "taken": ["tracker"]}
]


@pytest.fixture(autouse=True)
def _quiet(monkeypatch, tmp_path):
    async def nothing(*_args):
        return None

    monkeypatch.setattr(host_services, "_probe_web", nothing)
    monkeypatch.setattr(host_services, "refresh_quietly", nothing)
    monkeypatch.setattr(directory_layout, "snapshot_path", lambda: tmp_path / "directory.json")


def _web(port=80, name="HTTP", **extra):
    return {"port": port, "protocol": "tcp", "service_name": name, "category": "web", **extra}


def _device(label, ip="10.0.0.9", type_=None, services=(), **fields):
    now = datetime.now(timezone.utc)
    return InventoryDevice(
        **{
            "id": label or ip,
            "ip": ip,
            "label": label,
            "type": type_,
            "services": list(services),
            "status": "pending",
            "properties": [],
            "last_scan": now,
            "discovered_at": now,
            **fields,
        }
    )


def _one(device, facts=None):
    return next(f for f in survey([device], facts or {}) if f.kind == "device")


async def _seed(db, *devices, facts=None):
    db.add_all(devices)
    if facts:
        db.add(DirectoryState(id=1, facts=facts))
    await db.commit()


async def _layout(client, headers):
    return (await client.get("/api/v1/directory/layout", headers=headers)).json()


def _draft(layout, **changes):
    """The layout as the editor sends it back unchanged."""
    hidden = [{"id": c["id"], "kind": c["kind"], "hidden": True} for c in layout["off"] if c["hidden"]]
    groups = [
        {k: g[k] for k in ("id", "name", "collapsed", "hidden")}
        | {
            "cards": [
                {
                    "id": c["id"],
                    "kind": c["kind"],
                    "pinned": c["pinned"],
                    **(
                        {k: c[k] for k in ("name", "description", "usage", "icon", "url")}
                        if c["kind"] == "manual"
                        else {}
                    ),
                }
                for c in g["cards"]
            ]
            + (hidden if g["id"] == "unnamed" else [])
        }
        for g in layout["groups"]
    ]
    return {
        "version": layout["version"],
        "title": layout["title"],
        "welcome": layout["welcome"],
        "groups": groups,
        **changes,
    }


def _names(layout):
    return {g["id"]: [c["name"] for c in g["cards"]] for g in layout["groups"]}


def _card(layout, name):
    return next(c for g in [*layout["groups"], {"cards": layout["off"]}] for c in g["cards"] if c["name"] == name)


# ── which things get a card ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("device", "group", "usage"),
    [
        (_device("Den TV", type_="tv", services=[_web(8008)]), "screens", "Turn it on with its own remote."),
        (_device("Kitchen speaker", type_="iot"), "screens", "Choose it in your music app, or ask it out loud."),
        (_device("Office printer", type_="printer"), "everyday", "Choose it when you print."),
        (_device("thermostat", type_="iot"), "gadgets", "Use its own app or its buttons."),
    ],
)
def test_things_without_a_page_say_how_to_use_them(device, group, usage):
    card = _one(device)
    assert (card.group, card.usage, card.reason, card.url) == (group, usage, None, None)


@pytest.mark.parametrize(
    ("device", "reason"),
    [
        (_device("Sams-Phone", type_="mobile", services=[_web()]), "Someone's own phone or computer"),
        (_device("box", type_="generic"), "Nothing to open or use was found on it"),
    ],
)
def test_what_is_left_off_says_why(device, reason):
    assert _one(device).reason == reason


@pytest.mark.parametrize("label", [None, "ESP_12AB34", "AB1-44155500123"])
def test_a_serial_number_is_not_a_name(label):
    device = _device(label, type_="iot", services=[_web()])
    assert _one(device).group == "unnamed"
    device.friendly_name = "Porch light"
    card = _one(device)
    assert (card.name, card.group) == ("Porch light", "gadgets")


def test_a_page_called_http_is_still_a_page_and_listed_once():
    cards = survey([_device("nas", type_="nas", services=[_web(443, "HTTPS"), _web(80), _web(8080, "HTTP Alt")])], {})
    assert [(c.name, c.url) for c in cards if not c.reason] == [("nas", "http://10.0.0.9")]


def test_the_best_link_wins():
    def url(host=None, found=None, **fields):
        service = _web(**({"host": host} if host else {}), **({"found": {"host": found}} if found else {}))
        device = _device("lab", type_="iot", services=[service], **fields)
        return _one(device, {"patterns": PATTERNS}).url

    named = {"hostname": "lab.local"}
    assert url(host="https://mine.example", found="https://rule.example", **named) == "https://mine.example"
    assert url(host="https://rule.example", found="https://rule.example", **named) == "https://rule.example"
    assert url(**named) == "https://lab.home.example"
    assert url(hostname="lab") == "http://10.0.0.9"  # it never said it answers to a .local name
    assert url(hostname="tracker.local") == "http://10.0.0.9"  # that address already leads elsewhere


def test_a_name_goes_to_the_port_its_rule_gives():
    hub = _device(
        "hub",
        services=[
            _web(80),
            {"port": 8123, "protocol": "tcp", "service_name": "Home Assistant", "category": "automation"},
        ],
        hostname="hub.local",
    )
    cards = {c.name: c for c in survey([hub], {"patterns": PATTERNS})}
    assert cards["Home Assistant"].url == "https://hub.home.example"


def test_only_two_weeks_of_scans_without_it_make_a_device_missing():
    now = datetime.now(timezone.utc)
    other = _device("here", "10.0.0.2", "iot")
    off = _device("lamp", type_="iot", last_scan=now - timedelta(days=13), discovered_at=now - timedelta(days=90))
    assert not [c for c in survey([other, off], {}) if c.missing]
    off.last_scan = now - timedelta(days=15)
    assert [c.name for c in survey([other, off], {}) if c.missing] == ["lamp"]
    off.last_seen = now - timedelta(days=1)  # heard joining the network, say
    assert not [c for c in survey([other, off], {}) if c.missing]
    off.last_seen, other.last_scan = None, off.last_scan
    assert not [c for c in survey([other, off], {}) if c.missing]  # nothing has looked since


# ── where the web server leads ──────────────────────────────────────────────


def _report(*services, sites=()):
    return {
        "format": 1,
        "machine": {"hostname": "pi", "ips": ["10.0.0.5"], "macs": []},
        "services": list(services),
        "sites": [{"url": u, "to": t} for u, t in sites],
        "patterns": PATTERNS,
    }


async def test_a_site_found_by_name_moves_to_its_device_with_what_was_set(db_session):
    old = {
        "service_name": "Ha",
        "protocol": "tcp",
        "host": "https://ha.example",
        "directory": False,
        "doc_id": "d1",
        "description": "Lights",
        "found": {"service_name": "Ha", "host": "https://ha.example"},
    }
    pi = _device("pi", "10.0.0.5", services=[old])
    hub = _device("hub", "10.0.0.8", announced_names={"mdns": {"name": "hub.local", "at": ""}})
    await _seed(db_session, pi, hub)
    await apply(db_session, _report(sites=[("https://ha.example", "hub.local:8123")]))
    assert pi.services == []
    row = hub.services[0]
    assert (row["service_name"], row["host"], row["port"]) == ("Home Assistant", "https://ha.example", 8123)
    assert (row["directory"], row["doc_id"], row["description"]) == (False, "d1", "Lights")


async def test_a_site_whose_device_is_unknown_is_still_listed(db_session, monkeypatch):
    async def nobody(*_args):
        return None

    monkeypatch.setattr(host_services, "_device_named", nobody)
    pi = _device("pi", "10.0.0.5")
    await _seed(db_session, pi)
    await apply(db_session, _report(sites=[("https://ha.example", "hub.local:8123")]))
    await db_session.commit()
    page, _, _ = await directory_layout.load_page(db_session)
    assert [c.found.url for g in page.groups for c in g.cards] == ["https://ha.example"]


async def test_old_plain_addresses_lose_to_the_secure_name(db_session):
    pi = _device("pi", "10.0.0.5")
    await _seed(db_session, pi)
    unit = {
        "unit": "tracker.service",
        "state": "running",
        "program": "python3",
        "ports": [{"port": 8000, "protocol": "tcp", "local": True}],
    }
    sites = [
        ("http://10.0.0.5", "127.0.0.1:8000"),
        ("http://pi.local", "127.0.0.1:8000"),
        ("https://tracker.example", "127.0.0.1:8000"),
    ]
    await apply(db_session, _report(unit, sites=sites))
    assert [s["host"] for s in pi.services] == ["https://tracker.example"]


# ── names ───────────────────────────────────────────────────────────────────


async def test_the_device_name_is_the_truth_and_yours_stays_beside_it(db_session):
    device = _device("Bedroom TV")
    await _seed(db_session, device)
    announce(device, "mdns", "tv-1234.local")
    assert (device.label, device.friendly_name) == ("tv-1234", "Bedroom TV")
    announce(device, "bonjour", "Samsung 7")  # its own names replace each other, never yours
    assert (device.label, device.friendly_name) == ("Samsung 7", "Bedroom TV")


async def test_names_typed_before_this_are_brought_back(db_session):
    def entry(old, new, source):
        return {"old": old, "new": new, "source": source, "at": ""}

    typed = _device("dev1", name_history=[entry("Den lamp", "dev1", "dhcp")])
    changed = _device(
        "dev3", "10.0.0.3", name_history=[entry("dev2", "dev3", "mdns"), entry("dev3.lan", "dev2", "mdns")]
    )
    await _seed(db_session, typed, changed)
    assert await recover_typed_names(db_session) == 1
    assert (typed.friendly_name, changed.friendly_name) == ("Den lamp", None)
    assert await recover_typed_names(db_session) == 0


# ── arranging ───────────────────────────────────────────────────────────────


def _home():
    return [
        _device("tv", "10.0.0.2", "tv"),
        _device("printer", "10.0.0.3", "printer", [_web()]),
        _device(
            "pi",
            "10.0.0.5",
            services=[
                {
                    "port": 8000,
                    "protocol": "tcp",
                    "service_name": "Tracker",
                    "unit": "tracker.service",
                    "state": "running",
                    "host": "https://tracker.example",
                    "found": {"service_name": "Tracker", "host": "https://tracker.example"},
                },
                {
                    "port": 9000,
                    "protocol": "tcp",
                    "service_name": "Worker",
                    "unit": "worker.service",
                    "state": "running",
                },
            ],
        ),
    ]


async def test_a_layout_survives_scans_and_new_things_wait(client, headers, db_session):
    await _seed(db_session, *_home(), facts={"device_id": "pi"})
    layout = await _layout(client, headers)
    assert _names(layout) == {
        "everyday": ["printer", "Tracker"],
        "screens": ["tv"],
        "gadgets": [],
        "network": [],
        "unnamed": [],
    }
    draft = _draft(layout)
    by_id = {g["id"]: g for g in draft["groups"]}
    by_id["screens"]["cards"] += by_id["everyday"]["cards"]
    by_id["everyday"]["cards"] = []
    draft["groups"].append({"id": "new", "name": "Kids", "cards": []})
    saved = (await client.put("/api/v1/directory/layout", json=draft, headers=headers)).json()
    assert _names(saved)["screens"] == ["tv", "printer", "Tracker"]

    # The service moves to another port, the printer to another address, and something new turns up.
    pi, printer = await db_session.get(InventoryDevice, "pi"), await db_session.get(InventoryDevice, "printer")
    pi.services = [{**pi.services[0], "port": 8100}, *pi.services[1:]]
    printer.ip = "10.0.0.33"
    db_session.add(_device("lamp", "10.0.0.7", "iot"))
    await db_session.commit()
    after = _names(await _layout(client, headers))
    assert after["screens"] == ["tv", "printer", "Tracker"]
    assert after["unnamed"] == ["lamp"]


async def test_words_go_where_they_belong_and_one_undo_brings_them_back(client, headers, db_session):
    await _seed(db_session, *_home(), facts={"device_id": "pi"})
    layout = await _layout(client, headers)
    draft = _draft(layout, title="Our house", welcome="Hello")
    edits = {
        "Tracker": {"name": "Things we own", "description": "Find anything", "url": "stuff.example", "icon": "package"},
        "tv": {"name": "Den TV", "description": "The big one", "usage": "Grey remote"},
    }
    for name, edit in edits.items():
        next(c for g in draft["groups"] for c in g["cards"] if c["id"] == _card(layout, name)["id"])["edits"] = edit
    saved = (await client.put("/api/v1/directory/layout", json=draft, headers=headers)).json()
    pi, tv = await db_session.get(InventoryDevice, "pi"), await db_session.get(InventoryDevice, "tv")
    await db_session.refresh(pi)
    await db_session.refresh(tv)
    assert (pi.services[0]["service_name"], pi.services[0]["host"]) == ("Things we own", "https://stuff.example")
    assert (tv.label, tv.friendly_name) == ("tv", "Den TV")
    assert _card(saved, "Den TV")["usage"] == "Grey remote"
    page = (await client.get("/api/v1/directory")).text
    assert "Our house" in page and "Grey remote" in page and "https://stuff.example" in page

    # A name the helper finds later does not replace it.
    found = {"unit": "tracker.service", "state": "running", "ports": [{"port": 8000, "protocol": "tcp", "local": True}]}
    await apply(db_session, _report(found, sites=[("https://tracker.example", "localhost:8000")]))
    await db_session.commit()
    assert _card(await _layout(client, headers), "Things we own")["url"] == "https://stuff.example"

    undone = (await client.post("/api/v1/directory/undo", headers=headers)).json()
    assert undone["title"] == "Directory"
    assert _card(undone, "Tracker")["url"] == "https://tracker.example"
    assert _card(undone, "tv")["description"] == ""
    assert (await client.post("/api/v1/directory/undo", headers=headers)).status_code == 409


async def test_hiding_adding_and_cards_by_hand(client, headers, db_session):
    await _seed(db_session, *_home(), facts={"device_id": "pi"})
    layout = await _layout(client, headers)
    worker = _card(layout, "Worker")
    assert worker["reason"] == "Works in the background"
    draft = _draft(layout)
    tracker, tv = _card(layout, "Tracker")["id"], _card(layout, "tv")["id"]
    for group in draft["groups"]:
        for card in group["cards"]:
            card["hidden"] = card["id"] in (tracker, tv)
    draft["groups"][0]["cards"] += [
        {"id": worker["id"], "kind": "service"},
        {"id": "m1", "kind": "manual", "name": "Trash day", "usage": "Bins out on Monday"},
    ]
    saved = (await client.put("/api/v1/directory/layout", json=draft, headers=headers)).json()
    assert _names(saved)["everyday"] == ["printer", "Worker", "Trash day"]
    assert {c["name"] for c in saved["off"] if c["hidden"]} == {"Tracker", "tv"}
    page = (await client.get("/api/v1/directory")).text
    first = page[: page.index('id="details"')]
    assert "Bins out on Monday" in first and "Worker" in first and "Tracker" not in first
    # And back again.
    draft = _draft(saved)
    draft["groups"][-1]["cards"] = [{"id": tracker, "kind": "service"}]
    assert (
        "Tracker"
        in _names((await client.put("/api/v1/directory/layout", json=draft, headers=headers)).json())["unnamed"]
    )


async def test_show_lists_a_service_that_has_no_link(client, headers, db_session):
    pi = _home()[2]
    pi.services = [{**pi.services[1], "directory": True}]
    await _seed(db_session, pi, facts={"device_id": "pi"})
    layout = await _layout(client, headers)
    assert _names(layout)["everyday"] == ["Worker"]
    assert "There is nothing to open." in (await client.get("/api/v1/directory")).text


async def test_a_card_whose_thing_is_gone_stays_for_the_owner_only(client, headers, db_session):
    await _seed(db_session, *_home(), facts={"device_id": "pi"})
    await client.put("/api/v1/directory/layout", json=_draft(await _layout(client, headers)), headers=headers)
    await db_session.delete(await db_session.get(InventoryDevice, "printer"))
    await db_session.commit()
    assert _card(await _layout(client, headers), "printer")["note"].startswith("No longer in Homelable")
    assert "printer" not in (await client.get("/api/v1/directory")).text


@pytest.mark.parametrize("url", ["javascript:alert(1)", "file:///etc/passwd", "data://x"])
async def test_a_link_must_be_a_web_address(client, headers, db_session, url):
    await _seed(db_session, *_home())
    draft = _draft(await _layout(client, headers))
    draft["groups"][0]["cards"].append({"id": "m", "kind": "manual", "name": "x", "url": url})
    assert (await client.put("/api/v1/directory/layout", json=draft, headers=headers)).status_code == 422
    assert (await client.post("/api/v1/directory/preview", json=draft, headers=headers)).status_code == 422


async def test_an_old_editor_cannot_overwrite_a_newer_save(client, headers, db_session):
    await _seed(db_session, *_home())
    draft = _draft(await _layout(client, headers))
    assert (await client.put("/api/v1/directory/layout", json=draft, headers=headers)).status_code == 200
    assert (await client.put("/api/v1/directory/layout", json=draft, headers=headers)).status_code == 409


async def test_a_preview_keeps_nothing(client, headers, db_session):
    await _seed(db_session, *_home())
    layout = await _layout(client, headers)
    draft = _draft(layout, title="Draft title")
    draft["groups"][0]["cards"][0]["edits"] = {"name": "Renamed"}
    preview = await client.post("/api/v1/directory/preview", json=draft, headers=headers)
    assert "Draft title" in preview.text and "Renamed" in preview.text
    assert await _layout(client, headers) == layout


async def test_only_the_page_itself_is_open(client):
    for method, path in (
        ("get", "layout"),
        ("put", "layout"),
        ("post", "preview"),
        ("post", "undo"),
        ("post", "refresh"),
    ):
        assert (
            await client.request(method, f"/api/v1/directory/{path}", json={"groups": [{"id": "a", "name": "a"}]})
        ).status_code == 401


# ── what visitors see ───────────────────────────────────────────────────────


async def test_visitors_see_names_and_links_and_nothing_private(client, db_session, monkeypatch):
    devices = _home()
    devices[2].notes, devices[2].mac = "private note", "02:00:00:00:00:05"
    devices[2].services[0].update(
        service_name="Tracker <b>", description="Things & stuff", folder="/home/me/app", doc_id="doc-secret"
    )
    await _seed(
        db_session,
        *devices,
        _device("Sams-Phone", "10.0.0.20", "mobile"),
        _device(None, "10.0.0.66", "iot", [_web()]),
        _device("Secret box", "10.0.0.21", "iot", status="hidden"),
        facts={"device_id": "pi", "checked_at": datetime.now(timezone.utc).isoformat()},
    )
    reply = await client.get("/api/v1/directory")
    page = reply.text
    assert "Tracker &lt;b&gt;" in page and "Things &amp; stuff" in page and "Checked just now." in page
    for private in (
        "private note",
        "/home/me",
        "02:00",
        "doc-secret",
        "Secret box",
        "Sams-Phone",
        "10.0.0.66",
        "Needs a name",
    ):
        assert private not in page
    first, second = page.split('id="details"')
    words = re.sub(r"<(script|style).*?</\1>|<[^>]*>", " ", first, flags=re.DOTALL)
    assert "8000" not in words and "10.0.0" not in words  # no ports or addresses to remember
    assert "8000" in second and "Worker" in second
    assert "default-src 'none'" in reply.headers["content-security-policy"]
    monkeypatch.setattr(directory.settings, "directory_enabled", False)
    assert (await client.get("/api/v1/directory")).status_code == 404


async def test_closed_hidden_and_pinned(client, headers, db_session):
    await _seed(db_session, *_home(), facts={"device_id": "pi"})
    draft = _draft(await _layout(client, headers))
    draft["groups"][0]["collapsed"], draft["groups"][1]["hidden"] = True, True
    draft["groups"][0]["cards"][1]["pinned"] = True
    await client.put("/api/v1/directory/layout", json=draft, headers=headers)
    page = (await client.get("/api/v1/directory")).text.split('id="details"')[0]
    assert "<details><summary><h2>Everyday" in page
    assert "TVs and speakers" not in page
    assert page.index("Pinned") < page.index("<strong>Tracker") < page.index("<h2>Everyday")
    assert page.count("<strong>Tracker") == 1


async def test_opening_the_page_asks_for_news_now_and_then(client, db_session, monkeypatch):
    asked = []

    async def refresh():
        asked.append(1)

    monkeypatch.setattr(host_services, "refresh_quietly", refresh)
    monkeypatch.setattr(directory_routes, "_last_asked", -1000.0)
    for _ in range(3):
        await client.get("/api/v1/directory")
    assert len(asked) == 1


def test_pictures_are_built_in_or_uploaded():
    assert "<svg" in directory.icon_html("tv") and "<svg" in directory.icon_html("no-such")
    assert directory.icon_html("/api/v1/media/" + "a" * 32 + ".png").startswith("<img src=")
    assert "<img" not in directory.icon_html("https://tracker.example/x.png")


# ── the command ─────────────────────────────────────────────────────────────


@pytest.fixture
def command(tmp_path, monkeypatch):
    loader = importlib.machinery.SourceFileLoader("directory_command", str(COMMAND))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("directory_command", loader))
    loader.exec_module(module)
    monkeypatch.setenv("DIRECTORY_SAVED", str(tmp_path / "directory.json"))
    monkeypatch.setenv("DIRECTORY_SOCKET", str(tmp_path / "helper.sock"))
    return module


def _answer(path, report):
    server = socket.socket(socket.AF_UNIX)
    server.bind(str(path))
    server.listen()

    def serve():
        link, _ = server.accept()
        link.sendall(json.dumps(report).encode())
        link.close()
        server.close()

    threading.Thread(target=serve, daemon=True).start()


async def test_the_command_says_what_the_page_says(client, db_session, command, tmp_path, capsys):
    await _seed(db_session, *_home(), facts={"device_id": "pi"})
    await client.get("/api/v1/directory")  # saves the names
    unit = {"unit": "tracker.service", "state": "failed", "ports": [], "program": None, "description": "x"}
    new = {
        "unit": "new.service",
        "state": "running",
        "ports": [{"port": 7000, "protocol": "tcp", "local": True}],
        "description": "Fresh \x1b[31m",
    }
    _answer(tmp_path / "helper.sock", {"services": [unit, new]})
    assert command.main([]) == 0
    out = capsys.readouterr().out
    assert "Tracker  [FAILED]" in out and "https://tracker.example" in out
    assert "new  [Running]" in out and "7000 (this machine only)" in out and "\x1b" not in out


async def test_the_command_works_with_everything_else_down(client, db_session, command, capsys):
    await _seed(db_session, *_home(), facts={"device_id": "pi"})
    await client.get("/api/v1/directory")
    assert command.main(["track"]) == 0
    out = capsys.readouterr().out
    assert "last saved list" in out and "Tracker" in out and "Worker" not in out
    assert command.main(["printer"]) == 0
    assert "[device]" in capsys.readouterr().out
    assert command.main(["nonsense"]) == 1


# ── the nightly scan ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "clock"), [("02:00", (2, 0)), ("23:59", (23, 59)), ("", None), ("2am", None), ("25:00", None)]
)
def test_the_time_of_the_nightly_scan(text, clock):
    assert scheduler_module._clock(text) == clock


async def test_the_nightly_scan_is_the_same_scan_as_the_button(client, headers, db_session, monkeypatch):
    calls = []

    async def scan(run_id, ranges, deep_scan):
        calls.append((ranges, deep_scan))

    class Session:
        async def __aenter__(self):
            return db_session

        async def __aexit__(self, *_):
            return None

    monkeypatch.setattr(scan_routes, "_background_scan", scan)
    monkeypatch.setattr(scan_routes, "AsyncSessionLocal", Session)
    monkeypatch.setattr(scan_routes.settings, "scanner_ranges", ["10.0.0.0/24"])
    await client.post("/api/v1/scan/trigger", headers=headers)
    run = (await db_session.execute(select(ScanRun))).scalars().one()
    assert await scan_routes.start_saved_scan() is None  # one at a time
    run.status = "done"
    await db_session.commit()
    assert await scan_routes.start_saved_scan()
    assert calls[0] == calls[1]
