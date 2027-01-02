"""Guides open to visitors, project records, the Trash, imports, and questions about passwords."""

import json

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.core.config import settings
from app.db.models import Document, DocumentRevision, InventoryDevice, TrashedDocument
from app.services.doc_guides import content_html
from app.services.doc_import import read
from app.services.secret_check import find_secrets

DOCS = "/api/v1/documents"
SECRET = "password: Hunter-2-go"


@pytest.fixture
def ai(monkeypatch):
    """How the MCP server signs its requests."""
    monkeypatch.setattr(settings, "mcp_service_key", "svc-test")
    return {"X-MCP-Service-Key": "svc-test"}


async def page(client: AsyncClient, headers: dict, title="Printing", body="# Printing\n\nPress the green button.", **kw):
    res = await client.post(DOCS, json={"title": title, "body": body, **kw}, headers=headers)
    assert res.status_code == 201, res.text
    return res.json()


async def guide(client: AsyncClient, headers: dict, **kw):
    doc = await page(client, headers, **kw)
    res = await client.put(f"{DOCS}/{doc['id']}/guide", json={"on": True}, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


async def visit(client: AsyncClient, slug: str):
    return await client.get(f"/api/v1/directory/guide/{slug}")


# ── who can open a page to visitors ─────────────────────────────────────────


async def test_a_page_is_private_until_its_owner_says_so(client, headers):
    doc = await page(client, headers)
    assert doc["is_guide"] is False
    assert (await visit(client, "printing")).status_code == 404
    shown = (await client.put(f"{DOCS}/{doc['id']}/guide", json={"on": True}, headers=headers)).json()
    assert shown["guide_slug"] == "printing"
    res = await visit(client, "printing")
    assert res.status_code == 200 and "Press the green button." in res.text
    assert "script" not in res.headers["content-security-policy"]
    await client.put(f"{DOCS}/{doc['id']}/guide", json={"on": False}, headers=headers)
    gone = await visit(client, "printing")
    assert gone.status_code == 404 and "green button" not in gone.text


async def test_nothing_else_turns_a_guide_on(client, headers, ai):
    doc = await page(client, headers)
    url = f"{DOCS}/{doc['id']}/guide"
    assert (await client.put(url, json={"on": True})).status_code == 401
    assert (await client.put(url, json={"on": True}, headers=ai)).status_code == 403
    await client.patch(f"{DOCS}/{doc['id']}", json={"is_guide": True, "guide_slug": "x"}, headers=ai)
    made = await page(client, ai, title="Sneaky", body="---\nis_guide: true\nguide: true\n---\nHi", is_guide=True)
    text = "---\ntitle: Imported\nis_guide: true\n---\nHi"
    new = (await client.post(f"{DOCS}/import", json={"items": [{"text": text}]}, headers=headers)).json()[0]
    for doc_id in (doc["id"], made["id"], new["document_id"]):
        assert (await client.get(f"{DOCS}/{doc_id}", headers=headers)).json()["is_guide"] is False


async def test_the_address_survives_a_rename_and_being_off(client, headers):
    doc = await guide(client, headers)
    await client.patch(f"{DOCS}/{doc['id']}", json={"title": "Print a photo"}, headers=headers)
    assert "Print a photo" in (await visit(client, "printing")).text
    for on in (False, True):
        again = (await client.put(f"{DOCS}/{doc['id']}/guide", json={"on": on}, headers=headers)).json()
    assert again["guide_slug"] == "printing"
    other = await guide(client, headers)
    assert other["guide_slug"] == "printing-2"


async def test_visitors_learn_nothing_about_other_pages(client, headers):
    await page(client, headers, title="Secret plan", body="Hidden words")
    await guide(client, headers, body="See [[Secret plan]] and [this](#doc=abc).")
    text = (await client.get("/api/v1/directory")).text + (await visit(client, "printing")).text
    assert "Hidden words" not in text and "#doc=" not in text
    for path in ("", "/search?q=green", "/trash", "/x/revisions", "/x/proposals", "/ai-instructions", "/export"):
        assert (await client.get(f"{DOCS}{path}")).status_code == 401, path


def test_what_leaves_a_page():
    file = "/api/v1/media/" + "a" * 32
    body = f"""---
title: TV
owner: FRONT
---
# TV

> [!tip] Sit down first

Use [[Wi-Fi]], [[Private page]], [bad](javascript:alert(1)) <script>x</script> and a<br>b
<!-- COMMENT -->
`<!-- kept -->` ![ok]({file}.png) ![far](https://else.example/a.png) [manual]({file}.pdf)

## About

<!-- live:device-info -->

## Notes

<!-- live:notes -->

## Later

_…_

<!-- OPEN
```
CODE
```
"""
    facts = "| | |\n|---|---|\n| IP | `10.0.0.2` |\n| MAC | MACADDR |"
    html = content_html("TV", body, {"device-info": facts, "notes": "NOTES"}, {"wi-fi": "wi-fi"})
    for private in ("FRONT", "COMMENT", "OPEN", "CODE", "MACADDR", "NOTES", "javascript", "else.example", "<script"):
        assert private not in html, private
    assert '<a href="wi-fi">Wi-Fi</a>' in html and "Private page" in html
    assert "&lt;!-- kept --&gt;" in html and f'src="{file}.png"' in html and f'href="{file}.pdf"' in html
    assert "<details><summary>About this device</summary>" in html and "10.0.0.2" in html
    assert "<h1>" not in html and "Later" not in html and "<h2>Notes" not in html
    assert '<b class="kind">Tip</b><p>Sit down first' in html


def test_a_templates_hints_are_for_the_writer():
    from app.services.doc_template import render_library_document

    body = render_library_document("guide", "TV").replace("The first thing to do, in plain words.", "Press *On*.")
    html = content_html("TV", body, {}, {})
    assert "Press <em>On</em>." in html and "<h2>Steps</h2>" in html
    assert "next thing" not in html and "Not working" not in html and "helps someone" not in html


# ── on the directory ────────────────────────────────────────────────────────


async def test_a_guide_is_on_the_card_it_explains(client, headers, db_session):
    printer = InventoryDevice(ip="10.0.0.4", label="Office printer", type="printer", services=[])
    db_session.add(printer)
    await db_session.commit()
    layout = (await client.get("/api/v1/directory/layout", headers=headers)).json()
    card = next(c for g in layout["groups"] for c in g["cards"] if c["name"] == "Office printer")
    doc = await guide(client, headers)
    html = (await client.get("/api/v1/directory/")).text
    assert "<h2>Guides</h2>" in html and 'href="guide/printing"' in html
    url = f"{DOCS}/{doc['id']}/guide"
    assert (await client.put(url, json={"on": True, "card": "nope"}, headers=headers)).status_code == 404
    await client.put(url, json={"on": True, "card": card["id"]}, headers=headers)
    html = (await client.get("/api/v1/directory")).text
    assert "<h2>Guides</h2>" not in html and ">How to use</a>" in html
    # Turning it on again without naming a card leaves the card alone.
    await client.put(url, json={"on": True}, headers=headers)
    assert ">How to use</a>" in (await client.get("/api/v1/directory")).text


# ── an AI tool and a public page ────────────────────────────────────────────


async def test_an_ai_edit_of_a_guide_waits(client, headers, ai):
    doc = await guide(client, headers)
    url = f"{DOCS}/{doc['id']}"
    for body, note in (("Press the blue button.", "It is blue"), ("Press the blue button twice.", "Twice")):
        res = await client.patch(
            url, json={"body": body, "revision_reason": "mcp", "revision_note": note}, headers=ai
        )
        assert res.status_code == 200 and res.json()["proposed"] is True
    assert "green" in (await visit(client, "printing")).text
    # It sees its own last words, so its next edit builds on them. The owner sees the page.
    assert "twice" in (await client.get(url, headers=ai)).json()["body"]
    assert "green" in (await client.get(url, headers=headers)).json()["body"]
    waiting = (await client.get(f"{url}/proposals", headers=headers)).json()
    assert [(p["note"], p["outdated"]) for p in waiting] == [("It is blue\nTwice", False)]
    take = f"{url}/proposals/{waiting[0]['id']}/accept"
    assert (await client.post(take, headers=ai)).status_code == 403
    assert (await client.post(take, headers=headers)).json()["proposed"] is False
    assert "twice" in (await visit(client, "printing")).text
    history = (await client.get(f"{url}/revisions", headers=headers)).json()
    assert (history[0]["reason"], history[0]["note"]) == ("mcp", "It is blue\nTwice")


async def test_a_waiting_change_says_when_the_page_moved_on(client, headers, ai):
    doc = await guide(client, headers)
    url = f"{DOCS}/{doc['id']}"
    await client.patch(url, json={"body": "AI words"}, headers=ai)
    await client.patch(url, json={"body": "My words"}, headers=headers)
    waiting = (await client.get(f"{url}/proposals", headers=headers)).json()
    assert waiting[0]["outdated"] is True
    res = await client.delete(f"{url}/proposals/{waiting[0]['id']}", headers=headers)
    assert res.status_code == 204
    assert (await client.get(url, headers=headers)).json()["body"] == "My words"


async def test_an_ai_cannot_publish_an_old_version_or_regenerate_a_guide(client, headers, ai):
    doc = await page(client, headers, body="Old private words")
    url = f"{DOCS}/{doc['id']}"
    await client.patch(url, json={"body": "New"}, headers=headers)
    await client.put(f"{url}/guide", json={"on": True}, headers=headers)
    old = (await client.get(f"{url}/revisions", headers=headers)).json()[0]["id"]
    assert (await client.post(f"{url}/revisions/{old}/restore", json={}, headers=ai)).json()["proposed"] is True
    assert (await client.post(f"{url}/regenerate", headers=ai)).status_code == 403
    assert "Old private words" not in (await visit(client, "printing")).text


# ── records ─────────────────────────────────────────────────────────────────


async def test_a_record_has_its_headings_and_its_folder(client, headers):
    res = await client.post(DOCS, json={"title": "Photo frame", "template_id": "record"}, headers=headers)
    doc = res.json()
    headings = [line[3:] for line in doc["body"].split("\n") if line.startswith("## ")]
    assert headings == [
        "What it is", "What was asked for", "How to reach it", "How it was built", "Decisions", "Data and backup",
        "Known problems", "Where it was made", "Change log",
    ]
    folder = (await client.get(f"{DOCS}/{doc['parent_id']}", headers=headers)).json()
    assert folder["title"] == "Project records"
    again = (await client.post(DOCS, json={"title": "Lamp", "template_id": "record"}, headers=headers)).json()
    assert again["parent_id"] == doc["parent_id"]
    steps = (await client.post(DOCS, json={"title": "Print", "template_id": "guide"}, headers=headers)).json()
    assert "## What you want to do" in steps["body"] and "## Not working?" in steps["body"]


@pytest.mark.parametrize(("template", "kept"), [("record", 54), ("runbook", 50)])
async def test_every_version_of_a_record_is_kept(client, headers, db_session, template, kept):
    doc = (await client.post(DOCS, json={"title": "Lamp", "template_id": template}, headers=headers)).json()
    for n in range(54):
        await client.patch(f"{DOCS}/{doc['id']}", json={"body": f"Version {n}"}, headers=headers)
    query = select(DocumentRevision).where(DocumentRevision.document_id == doc["id"])
    assert len((await db_session.execute(query)).scalars().all()) == kept


async def test_a_reason_is_kept_with_the_version_it_replaced(client, headers):
    doc = await page(client, headers)
    url = f"{DOCS}/{doc['id']}"
    await client.patch(url, json={"body": "B", "revision_note": " The button moved "}, headers=headers)
    await client.patch(url, json={"body": "C", "revision_note": "  "}, headers=headers)
    history = (await client.get(f"{url}/revisions", headers=headers)).json()
    assert [r["note"] for r in history] == [None, "The button moved"]


# ── the Trash ───────────────────────────────────────────────────────────────


async def test_a_deleted_page_comes_back_with_its_history(client, headers, ai, db_session):
    doc = await guide(client, headers)
    url = f"{DOCS}/{doc['id']}"
    await client.patch(url, json={"body": "Second green words"}, headers=headers)
    assert (await client.delete(url, headers=ai)).status_code == 204
    assert (await visit(client, "printing")).status_code == 404
    assert (await client.get(f"{DOCS}/search?q=green", headers=headers)).json()["hits"] == []
    assert (await db_session.execute(select(DocumentRevision))).scalars().all() == []
    entry = (await client.get(f"{DOCS}/trash", headers=headers)).json()[0]
    assert (entry["title"], entry["deleted_by"]) == ("Printing", "ai")
    restore = f"{DOCS}/trash/{entry['id']}/restore"
    for call in (
        client.get(f"{DOCS}/trash", headers=ai), client.post(restore, headers=ai),
        client.delete(f"{DOCS}/trash", headers=ai), client.delete(f"{DOCS}/trash/{entry['id']}", headers=ai),
    ):
        assert (await call).status_code == 403
    assert (await client.post(restore, headers=headers)).json() == [doc["id"]]
    back = (await client.get(url, headers=headers)).json()
    assert back["body"] == "Second green words" and back["is_guide"] is False
    assert len((await client.get(f"{url}/revisions", headers=headers)).json()) == 1
    assert len((await client.get(f"{DOCS}/search?q=green", headers=headers)).json()["hits"]) == 1
    assert (await client.get(f"{DOCS}/trash", headers=headers)).json() == []


async def test_a_folder_comes_back_with_everything_in_it(client, headers):
    outer = await page(client, headers, title="Outer", kind="folder", body="")
    inner = await page(client, headers, title="Inner", kind="folder", body="", parent_id=outer["id"])
    leaf = await page(client, headers, title="Leaf", parent_id=inner["id"])
    await client.delete(f"{DOCS}/{outer['id']}", headers=headers)
    entries = (await client.get(f"{DOCS}/trash", headers=headers)).json()
    assert [(e["title"], e["inside"]) for e in entries] == [("Outer", ["Inner", "Leaf"])]
    await client.post(f"{DOCS}/trash/{entries[0]['id']}/restore", headers=headers)
    assert (await client.get(f"{DOCS}/{leaf['id']}", headers=headers)).json()["parent_id"] == inner["id"]
    assert (await client.get(f"{DOCS}/{inner['id']}", headers=headers)).json()["parent_id"] == outer["id"]


async def test_a_page_whose_device_is_gone_comes_back_with_its_last_facts(client, headers, db_session):
    device = InventoryDevice(ip="10.0.0.9", label="Old box", type="server", services=[])
    db_session.add(device)
    await db_session.commit()
    res = await client.post(DOCS, json={"title": "x", "kind": "device", "device_id": device.id}, headers=headers)
    doc = res.json()
    await client.delete(f"{DOCS}/{doc['id']}", headers=headers)
    await client.delete(f"/api/v1/scan/pending/{device.id}", headers=headers)
    entry = (await client.get(f"{DOCS}/trash", headers=headers)).json()[0]
    await client.post(f"{DOCS}/trash/{entry['id']}/restore", headers=headers)
    back = (await client.get(f"{DOCS}/{doc['id']}", headers=headers)).json()
    assert back["device_id"] is None and "10.0.0.9" in back["body"]


async def test_emptying_the_trash(client, headers, db_session):
    for title in ("A", "B"):
        doc = await page(client, headers, title=title)
        await client.delete(f"{DOCS}/{doc['id']}", headers=headers)
    entries = (await client.get(f"{DOCS}/trash", headers=headers)).json()
    assert (await client.delete(f"{DOCS}/trash/{entries[0]['id']}", headers=headers)).status_code == 204
    assert len((await client.get(f"{DOCS}/trash", headers=headers)).json()) == 1
    assert (await client.delete(f"{DOCS}/trash", headers=headers)).status_code == 204
    assert (await db_session.execute(select(TrashedDocument))).scalars().all() == []
    assert (await client.post(f"{DOCS}/trash/{entries[1]['id']}/restore", headers=headers)).status_code == 404


# ── imports ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("name", "text", "title", "template"),
    [
        ("photo-frame.md", "Some words", "photo frame", None),
        ("x.md", "# The *big* lamp\n\nWords", "The big lamp", None),
        ("x.md", "---\ntitle: Lamp\ntemplate: record\n---\n# Other", "Lamp", "record"),
        ("", "```markdown\n# Lamp\n\nWords\n```", "Lamp", None),
        ("x.md", "# Lamp\n## What it is\n## Decisions\n## Known problems\n## Change log", "Lamp", "record"),
        ("x.md", "Run:\n\n```\n# not a title\n```\n", "x", None),
    ],
)
def test_reading_a_file(name, text, title, template):
    page = read(name, text)
    assert (page.title, page.template_id) == (title, template)
    assert "live:" not in page.body


def test_an_imported_page_shows_no_live_facts_but_keeps_written_ones():
    text = "# A\n\n<!-- live:device-info -->\n\n| IP | 10.0.0.1 |\n\n<!-- /live:device-info -->\n  <!-- live:service -->"
    assert "live:" not in read("a.md", text).body and "10.0.0.1" in read("a.md", text).body


async def test_importing(client, headers):
    lamp = await page(client, headers, title="Lamp", body="Old lamp")
    items = [
        {"name": "lamp.md", "text": "# Lamp\n\nNew lamp"}, {"name": "b.md", "text": f"# B\n\n{SECRET}"},
        {"name": "c.md", "text": "  "}, {"name": "d.md", "text": "<script>alert(1)</script>\n\n# D"},
    ]
    check = (await client.post(f"{DOCS}/import", json={"items": items, "check": True}, headers=headers)).json()
    assert check[0]["same_as"]["id"] == lamp["id"] and check[1]["secrets"][0]["what"] == "password"
    assert "Hunter" not in json.dumps(check)
    assert check[2]["error"] and all(r["document_id"] is None for r in check)
    items[0]["into"] = lamp["id"]
    done = (await client.post(f"{DOCS}/import", json={"items": items}, headers=headers)).json()
    assert done[0]["document_id"] == lamp["id"] and done[1]["document_id"] is None and done[3]["title"] == "D"
    history = (await client.get(f"{DOCS}/{lamp['id']}/revisions", headers=headers)).json()
    assert (history[0]["reason"], history[0]["note"]) == ("import", "Imported from lamp.md")
    items[1]["secrets"] = "not"
    done = (await client.post(f"{DOCS}/import", json={"items": items[1:2]}, headers=headers)).json()
    assert done[0]["document_id"]


async def test_an_import_never_writes_over_a_guide(client, headers):
    doc = await guide(client, headers)
    items = [{"text": "# Printing\n\nOther"}]
    check = (await client.post(f"{DOCS}/import", json={"items": items, "check": True}, headers=headers)).json()
    assert check[0]["same_as"] is None
    items[0]["into"] = doc["id"]
    assert (await client.post(f"{DOCS}/import", json={"items": items}, headers=headers)).json()[0]["error"]
    assert "green" in (await visit(client, "printing")).text


# ── passwords ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "text",
    [
        SECRET, "**Password:** `hunter2`", "| Password | hunter2 |", "DB_PASSWORD=supersecret",
        "The admin password is Blue7Horse!", '"apiKey": "abcd1234efgh"', "PIN: 4821",
        "postgres://me:hunter2@db.example/x", "curl -u admin:hunter2 http://x.example", "mysql --password=hunter2",
        "-----BEGIN OPENSSH PRIVATE KEY-----", 'Password: "correct horse battery staple"',
        "Authorization: Bearer abcdef1234567890", "ghp_" + "a1" * 18,
    ],
)
def test_passwords_are_noticed(text):
    found = find_secrets(f"Fine line\n{text}")
    assert len(found) == 1 and found[0].line == 2


@pytest.mark.parametrize(
    "text",
    [
        "Password: in the password manager", "The password is kept in Bitwarden, under Router", "password: unknown",
        "Password: ${DB_PASSWORD}", "TOKEN={env.TOKEN}", "password = getpass()", "tokens: 4096",
        "PASSWORD_FILE=/run/secrets/db", "password=<kept in the password manager>", "Forgot your password?",
        "| PIN | on the label under the router |", "API key: https://example.com/keys", "monkey: banana7",
        "Type the password. It is on the fridge.",
    ],
)
def test_saying_where_a_password_is_kept_is_fine(text):
    assert find_secrets(text) == []


async def test_the_owner_is_asked_about_a_password_once(client, headers):
    doc = await page(client, headers)
    url = f"{DOCS}/{doc['id']}"
    res = await client.patch(url, json={"body": SECRET}, headers=headers)
    assert res.status_code == 409
    detail = res.json()["detail"]
    assert detail["code"] == "secrets" and detail["findings"][0]["near"] == "password:" and "Hunter-2" not in res.text
    assert (await client.patch(url, json={"body": SECRET, "secrets": "not"}, headers=headers)).status_code == 200
    for body in (f"More\n{SECRET}", "None", SECRET):
        assert (await client.patch(url, json={"body": body}, headers=headers)).status_code == 200
    assert (await client.put(f"{url}/guide", json={"on": True}, headers=headers)).status_code == 200


async def test_a_page_with_a_password_cannot_be_opened_to_visitors(client, headers):
    doc = await page(client, headers, body=SECRET, secrets="keep")
    url = f"{DOCS}/{doc['id']}"
    # It is not asked about again while it stays private.
    assert (await client.patch(url, json={"body": f"More\n{SECRET}"}, headers=headers)).status_code == 200
    res = await client.put(f"{url}/guide", json={"on": True}, headers=headers)
    assert res.status_code == 409 and res.json()["detail"]["guide"] is True
    await client.patch(url, json={"body": "Clean"}, headers=headers)
    await client.put(f"{url}/guide", json={"on": True}, headers=headers)
    res = await client.patch(url, json={"body": SECRET, "secrets": "keep"}, headers=headers)
    assert res.status_code == 409
    old = (await client.get(f"{url}/revisions", headers=headers)).json()[0]["id"]
    assert (await client.post(f"{url}/revisions/{old}/restore", headers=headers)).status_code == 409


async def test_an_ai_tool_cannot_save_a_password(client, headers, ai):
    res = await client.post(DOCS, json={"title": "x", "body": SECRET, "secrets": "not"}, headers=ai)
    assert res.status_code == 422 and "where it is kept" in res.json()["detail"]
    doc = await page(client, headers)
    res = await client.patch(f"{DOCS}/{doc['id']}", json={"body": SECRET, "secrets": "keep"}, headers=ai)
    assert res.status_code == 422


async def test_the_ai_instructions_hold_their_own_rules(client, ai):
    text = (await client.get(f"{DOCS}/ai-instructions", headers=ai)).json()["text"]
    from app.services.doc_template import RECORD_HEADINGS

    assert all(f"**{heading}**" in text for heading in RECORD_HEADINGS)
    for rule in ("Never include a password", '"unknown" rather than guess', "instead of making a second one"):
        assert rule in text
    assert find_secrets(text) == []


async def test_the_short_instructions_make_a_record_homelable_knows(client, ai):
    from app.services.doc_template import RECORD_HEADINGS

    both = (await client.get(f"{DOCS}/ai-instructions", headers=ai)).json()
    text = both["standing"]
    # Some tools take 1,500 characters in their settings and no more.
    assert len(text) <= 1500
    assert "; ".join(RECORD_HEADINGS) in text
    assert "template: record" in text and "password" in text
    assert '"Record this project"' in text and '"Record this project"' in both["text"]


def test_a_record_handed_over_in_one_box_keeps_its_scripts():
    inner = "---\ntitle: Lamp\ntemplate: record\n---\n\n## How it was built\n\n```sh\necho hi\n```\n"
    page = read("", f"````markdown\n{inner}````\n")
    assert (page.title, page.template_id, page.body) == ("Lamp", "record", inner)


# ── GitHub ──────────────────────────────────────────────────────────────────


async def test_github_is_not_told_what_visitors_can_read(client, headers, db_session):
    from app.api.routes.git_sync import _collect_extras

    await guide(client, headers)
    docs = list((await db_session.execute(select(Document))).scalars())
    sent = (await _collect_extras(db_session, docs, [])).documents
    assert not {"is_guide", "guide_slug", "guide_card", "not_secrets"} & set(next(iter(sent.values())))
