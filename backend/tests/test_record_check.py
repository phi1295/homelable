"""The services nobody has written down yet, and the records that are not finished."""

import pytest

from app.db.models import DirectoryState, InventoryDevice
from app.services.doc_template import render_library_document
from app.services.record_check import gaps

CHECK = "/api/v1/documents/record-check"
DOCS = "/api/v1/documents"


@pytest.fixture
async def pi(db_session):
    def unit(name, port, shown, **extra):
        return {"unit": f"{name}.service", "port": port, "protocol": "tcp", "service_name": shown, **extra}

    device = InventoryDevice(
        ip="10.0.0.5",
        label="pi",
        type="server",
        services=[
            unit("photo-frame", 8100, "Photo frame", description="Shows photos", web=True),
            unit("photo-frame", 8101, "Photo frame"),
            unit("lamp-api", 8200, "Lamp"),
            unit("ssh", 22, "SSH"),
            {"service_name": "Family site", "host": "http://family.home.example"},
        ],
    )
    other = InventoryDevice(ip="10.0.0.6", label="nas", services=[{"port": 80, "service_name": "NAS", "web": True}])
    db_session.add_all([device, other])
    await db_session.flush()
    db_session.add(DirectoryState(id=1, facts={"device_id": device.id, "patterns": []}))
    await db_session.commit()
    return device


async def look(client, headers):
    data = (await client.get(CHECK, headers=headers)).json()
    return {row["key"]: row for row in data["services"]}, data["unfinished"]


async def test_each_service_is_listed_once_and_the_system_needs_no_record(client, headers, pi):
    services, unfinished = await look(client, headers)
    assert set(services) == {"photo-frame.service", "lamp-api.service", "ssh.service", "familysite"}
    assert sorted(services["photo-frame.service"]["ports"]) == [8100, 8101]
    assert {key for key, row in services.items() if row["skip"]} == {"ssh.service"}
    assert services["lamp-api.service"]["what"] == "" and unfinished == []


async def test_a_record_with_its_name_counts_and_another_page_does_not(client, headers, pi):
    await client.post(DOCS, json={"title": "Lamp", "body": "Notes"}, headers=headers)
    await client.post(DOCS, json={"title": "The photo-frame project", "template_id": "record"}, headers=headers)
    services, unfinished = await look(client, headers)
    assert [r["title"] for r in services["photo-frame.service"]["records"]] == ["The photo-frame project"]
    assert services["lamp-api.service"]["records"] == []
    assert len(unfinished[0]["gaps"]) == 9


async def test_the_owners_answers_are_kept(client, headers, pi, monkeypatch):
    doc = (await client.post(DOCS, json={"title": "Bedroom", "body": "x"}, headers=headers)).json()
    key = {"key": "lamp-api.service"}
    await client.put(CHECK, json={**key, "document_id": doc["id"]}, headers=headers)
    await client.put(CHECK, json={**key, "description": " Turns the lamp on "}, headers=headers)
    row = (await look(client, headers))[0]["lamp-api.service"]
    assert row["linked"] and row["records"][0]["id"] == doc["id"] and row["what"] == "Turns the lamp on"
    await client.put(CHECK, json={"key": "ssh.service", "skip": False}, headers=headers)
    assert (await look(client, headers))[0]["ssh.service"]["skip"] is False
    # A deleted page records nothing. Back from the Trash, it does again.
    await client.delete(f"{DOCS}/{doc['id']}", headers=headers)
    assert (await look(client, headers))[0]["lamp-api.service"]["records"] == []
    entry = (await client.get(f"{DOCS}/trash", headers=headers)).json()[0]
    await client.post(f"{DOCS}/trash/{entry['id']}/restore", headers=headers)
    assert (await look(client, headers))[0]["lamp-api.service"]["linked"] is True
    assert (await client.put(CHECK, json={"key": "gone"}, headers=headers)).status_code == 404
    assert (await client.put(CHECK, json={**key, "document_id": "gone"}, headers=headers)).status_code == 404


async def test_only_the_owner_sees_or_answers(client, pi):
    assert (await client.get(CHECK)).status_code == 401
    assert (await client.put(CHECK, json={"key": "ssh.service"})).status_code == 401


def test_sections_that_say_nothing():
    assert len(gaps(render_library_document("record", "Lamp"))) == 9
    body = """# Lamp
## What it is
A lamp.
## what was asked for
- Unknown.
## How it was built
```sh
# Decisions
true
```
## Data and backup
### Where
On the Pi
## Known problems
None
"""
    missing = gaps(body)
    assert "What it is" not in missing and "How it was built" not in missing and "Data and backup" not in missing
    assert {"What was asked for", "Decisions", "Change log"} <= set(missing) and "Known problems" not in missing
