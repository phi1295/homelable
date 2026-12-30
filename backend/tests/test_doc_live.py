"""Live facts: the page never holds a copy, and nothing the user wrote is lost."""

import io
import zipfile

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.db.models import Document, InventoryDevice
from app.services.doc_live import collapse, expand, freeze, is_live, live_names, make_live, marker, render_live_document
from app.services.doc_template import render_device_document

API = "/api/v1/documents"


def _device(**over):
    values = {
        "id": "dev-1", "label": "sandbox", "hostname": "sandbox", "ip": "10.0.0.5", "mac": "aa:bb:cc:dd:ee:ff",
        "status": "approved", "os": "Debian 12",
        "services": [
            {"port": 80, "protocol": "tcp", "service_name": "web", "category": "web"},
            {"port": 9090, "protocol": "tcp", "service_name": "cockpit"},
        ],
        "properties": [{"key": "RAM", "value": "8 GB", "visible": True}],
    }
    return InventoryDevice(**{**values, **over})


# ── markers ─────────────────────────────────────────────────────────────────


def test_expand_and_collapse_round_trip():
    body = f"# Mine\n\n{marker('services')}\n\ntext\n\n{marker('rack')}\n"
    full = expand(body, {"services": "| a |\n|---|", "rack": ""})
    assert "| a |" in full and "_Nothing recorded._" in full
    assert collapse(full) == body
    assert collapse(collapse(full)) == body
    assert expand(full, {"services": "new", "rack": "x"}).count("live:services") == 2


def test_unclosed_marker_keeps_the_text_after_it():
    body = f"{marker('services')}\n\nmy words\n\n{marker('rack')}\nfacts\n<!-- /live:rack -->\nmore"
    assert collapse(body) == f"{marker('services')}\n\nmy words\n\n{marker('rack')}\nmore"


def test_marker_in_a_code_fence_or_unknown_is_text():
    body = f"```\n{marker('services')}\n```\n<!-- live:nope -->"
    assert not is_live(body)
    assert collapse(body) == body
    assert live_names(f"{marker('rack')}\n{marker('rack')}") == ["rack"]


def test_freeze_leaves_plain_text_with_the_facts_in_it():
    body = f"a\n\n{marker('rack')}\n\nb\n\n{marker('services')}\n"
    assert freeze(body, {"rack": "Shelf", "services": ""}) == "a\n\nShelf\n\nb\n\n_Nothing recorded._\n"


# ── conversion ──────────────────────────────────────────────────────────────


def test_untouched_page_becomes_all_live():
    device = _device(notes="keep me")
    body = render_device_document(device)
    live = make_live(body, baseline=body, generated=body, title="sandbox")
    assert live_names(live) == ["device-info", "hardware", "properties", "services", "network"]
    for copied in ("10.0.0.5", "Debian 12", "8 GB", "cockpit", "title:", "# sandbox"):
        assert copied not in live, copied
    assert "keep me" in live and "## Troubleshooting" in live and "**DNS names**" in live
    assert "earlier changes" not in live


def test_user_text_in_generated_sections_survives():
    device = _device()
    base = render_device_document(device)
    body = (
        base.replace("| Hostname | sandbox |", "| Hostname | my-own-name |")
        .replace("### cockpit — `9090/tcp`\n", "### cockpit — `9090/tcp`\n\nLog in as the admin user.\n")
        .replace("- **DNS names** — _…_", "- **DNS names** — box.example")
        .replace("## Network\n", "A loose thought about services.\n\n## Network\n")
    )
    assert body != base
    live = make_live(body, baseline=base, generated=base, title="sandbox")
    for written in ("- **Hostname** — my-own-name", "### cockpit", "Log in as the admin user.", "box.example",
                    "A loose thought about services."):
        assert written in live, written
    assert "### web" not in live
    assert "- **IP**" not in live


def test_code_blocks_are_untouched():
    device = _device()
    base = render_device_document(device)
    code = "```bash\n# a comment\n\n\n\necho '| not | a table |'\n```"
    body = base.replace("## Operations\n", f"## Operations\n\n{code}\n")
    assert code in make_live(body, baseline=base, generated=base, title="sandbox")


def test_every_written_line_is_kept_without_a_baseline():
    """A page from before baselines: the stale fact is kept rather than guessed away."""
    old = render_device_document(_device(ip="10.0.0.99"))
    live = make_live(old, baseline=None, generated=render_device_document(_device()), title="sandbox")
    assert "- **IP** — 10.0.0.99" in live


def test_page_without_generated_sections_gets_facts_and_keeps_its_text():
    live = make_live("# sandbox\n\nJust prose.\n", baseline=None, generated="", title="sandbox")
    assert live_names(live) == ["device-info", "services"]
    assert "Just prose." in live


# ── API ─────────────────────────────────────────────────────────────────────


@pytest.fixture
async def device(db_session):
    row = _device()
    db_session.add(row)
    await db_session.commit()
    return row


async def _create(client: AsyncClient, headers, **over):
    payload = {"kind": "device", "title": "ignored", "device_id": "dev-1", **over}
    res = await client.post(API, json=payload, headers=headers)
    assert res.status_code == 201, res.text
    return res.json()


async def test_edit_in_the_inventory_shows_in_the_page_at_once(client, headers, device):
    doc = await _create(client, headers)
    assert doc["live"] and doc["title"] == "sandbox"
    assert "10.0.0.5" not in doc["body"] and "10.0.0.5" in doc["live_blocks"]["device-info"]

    res = await client.patch("/api/v1/scan/pending/dev-1", json={"ip": "10.0.0.77", "label": "renamed"}, headers=headers)
    assert res.status_code == 200, res.text
    after = (await client.get(f"{API}/{doc['id']}", headers=headers)).json()
    assert "10.0.0.77" in after["live_blocks"]["device-info"] and "10.0.0.5 " not in str(after["live_blocks"])
    assert after["title"] == "renamed" and after["slug"] == "renamed"
    assert after["drifted"] is False and after["body"] == doc["body"]


async def test_live_page_cannot_be_renamed_away_from_its_device(client, headers, device):
    doc = await _create(client, headers)
    res = await client.patch(f"{API}/{doc['id']}", json={"title": "other"}, headers=headers)
    assert res.status_code == 400
    res = await client.patch(f"{API}/{doc['id']}", json={"body": f"---\ntitle: other\n---\n{marker('rack')}"}, headers=headers)
    assert res.json()["title"] == "sandbox"


async def test_search_finds_a_fact_that_is_not_stored_in_the_page(client, headers, device):
    doc = await _create(client, headers)
    for query in ("10.0.0.5", "cockpit"):
        hits = (await client.get(f"{API}/search", params={"q": query}, headers=headers)).json()["hits"]
        assert [h["doc_id"] for h in hits] == [doc["id"]], query
    assert (await client.get(f"{API}/search", params={"q": "zzz"}, headers=headers)).json()["hits"] == []


async def test_export_is_self_contained_and_importing_it_stores_no_copy(client, headers, device):
    doc = await _create(client, headers)
    res = await client.get(f"{API}/export", headers=headers)
    with zipfile.ZipFile(io.BytesIO(res.content)) as archive:
        text = archive.read("devices/sandbox.md").decode()
    assert "10.0.0.5" in text and "<!-- /live:services -->" in text
    res = await client.patch(f"{API}/{doc['id']}", json={"body": text}, headers=headers)
    assert res.json()["body"] == doc["body"]


async def test_convert_one_keeps_the_old_page_in_history(client, headers, device):
    old = render_device_document(device) + "\nMy own words.\n"
    doc = await _create(client, headers, body=old, title="sandbox")
    assert doc["live"] is False
    res = (await client.post(f"{API}/{doc['id']}/make-live", headers=headers)).json()
    assert res["live"] and "My own words." in res["body"] and "10.0.0.5" in res["live_blocks"]["device-info"]
    revisions = (await client.get(f"{API}/{doc['id']}/revisions", headers=headers)).json()
    previous = (await client.get(f"{API}/revisions/{revisions[0]['id']}", headers=headers)).json()
    assert previous["body"] == old
    again = (await client.post(f"{API}/{doc['id']}/make-live", headers=headers)).json()
    assert again["body"] == res["body"]


async def test_convert_all(client, headers, device, db_session):
    db_session.add(_device(id="dev-2", label="two", mac="aa:bb:cc:dd:ee:02", ip="10.0.0.6"))
    await db_session.commit()
    await _create(client, headers)
    await _create(client, headers, device_id="dev-2", body="# two\n\nprose")
    assert (await client.post(f"{API}/make-live", headers=headers)).json() == {"converted": 1}
    docs = (await client.get(API, headers=headers)).json()
    assert [d["live"] for d in docs] == [True, True]
    assert (await client.post(f"{API}/make-live", headers=headers)).json() == {"converted": 0}


async def test_convert_needs_a_device(client, headers):
    page = (await client.post(API, json={"title": "p"}, headers=headers)).json()
    assert (await client.post(f"{API}/{page['id']}/make-live", headers=headers)).status_code == 400
    assert (await client.post(f"{API}/nope/make-live", headers=headers)).status_code == 404


async def test_rename_to_a_taken_name_keeps_slugs_unique(client, headers, device, db_session):
    await client.post(API, json={"title": "taken"}, headers=headers)
    await _create(client, headers)
    await client.patch("/api/v1/scan/pending/dev-1", json={"label": "taken"}, headers=headers)
    docs = (await db_session.execute(select(Document))).scalars().all()
    assert sorted(d.slug for d in docs) == ["taken", "taken-2"]


def test_template_has_no_copied_fact():
    body = render_live_document(_device(notes="note"), created="2026-01-01")
    assert "10.0.0.5" not in body and "title:" not in body
    assert "live:notes" in body and "\nnote\n" not in body


def test_notes_go_live_only_while_they_are_the_devices_own():
    device = _device(notes="on the shelf  \nask Sam")
    base = render_device_document(device)
    own = make_live(base, baseline=base, generated=base, title="sandbox", notes=device.notes)
    assert "ask Sam" not in own and "live:notes" in own
    edited = make_live(base + "\nand more", baseline=base, generated=base, title="sandbox", notes=device.notes)
    assert "ask Sam" in edited and "and more" in edited and "live:notes" not in edited


async def test_merging_devices_keeps_every_page_readable(client, headers, device, db_session):
    db_session.add(_device(id="dev-2", label="two", hostname="two", mac="aa:bb:cc:dd:ee:02", ip="10.0.0.6"))
    db_session.add(_device(id="dev-3", label="three", hostname="three", mac="aa:bb:cc:dd:ee:03", ip="10.0.0.7"))
    await db_session.commit()
    second = await _create(client, headers, device_id="dev-2")
    third = await _create(client, headers, device_id="dev-3")
    res = await client.post(
        "/api/v1/scan/pending/merge", json={"winner_id": "dev-1", "loser_ids": ["dev-2", "dev-3"]}, headers=headers
    )
    assert res.status_code == 200, res.text
    pages = [(await client.get(f"{API}/{d['id']}", headers=headers)).json() for d in (second, third)]
    moved, left = sorted(pages, key=lambda d: d["device_id"] is None)
    # One page moves to the survivor and takes its name; the other keeps its last facts.
    assert moved["device_id"] == "dev-1" and moved["title"] == "sandbox" and moved["live"]
    assert left["device_id"] is None and not left["live"]
    assert ("10.0.0.6" in left["body"]) or ("10.0.0.7" in left["body"])


async def test_clearing_pending_devices_keeps_the_facts_in_their_pages(client, headers, db_session):
    db_session.add(_device(status="pending"))
    await db_session.commit()
    doc = await _create(client, headers)
    assert (await client.delete("/api/v1/scan/pending", headers=headers)).status_code == 200
    after = (await client.get(f"{API}/{doc['id']}", headers=headers)).json()
    assert after["device_id"] is None and "10.0.0.5" in after["body"]
