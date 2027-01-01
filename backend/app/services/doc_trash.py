"""Deleting a page puts it in the Trash, with its history, and it can come back.

A trashed page is not a page with a flag: it leaves the documents table. So
nothing that lists, searches, links, exports or publishes pages has to remember
to leave it out.
"""

import uuid
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any

from sqlalchemy import DateTime, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import Base
from app.db.models import (
    Design,
    Document,
    DocumentProposal,
    DocumentRevision,
    InventoryDevice,
    Node,
    TrashedDocument,
)
from app.services import doc_search
from app.services.doc_live import collapse, freeze, is_live
from app.services.doc_tree import subtree_ids, unique_slug


def to_json(row: Base) -> dict[str, Any]:
    return {
        column.key: value.isoformat() if isinstance(value := getattr(row, column.key), datetime | date) else value
        for column in row.__table__.columns
    }


def from_json(model: type[Base], row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        column.key: datetime.fromisoformat(row[column.key])
        if isinstance(column.type, DateTime) and isinstance(row[column.key], str)
        else row[column.key]
        for column in model.__table__.columns
        if column.key in row
    }


async def discard(db: AsyncSession, doc: Document, *, by: str, with_children: bool = True) -> TrashedDocument:
    """Move a page, and what is filed under it, to the Trash. Does not commit."""
    from app.api.routes.documents import live_blocks_for  # the routes import this module

    ids = await subtree_ids(db, doc.id) if with_children else [doc.id]
    docs = [found for doc_id in ids if (found := await db.get(Document, doc_id)) is not None]
    blocks = await live_blocks_for(db, docs)
    batch = str(uuid.uuid4())
    root: TrashedDocument | None = None
    for page in docs:
        history = (
            (await db.execute(select(DocumentRevision).where(DocumentRevision.document_id == page.id))).scalars().all()
        )
        row = TrashedDocument(
            id=batch if page is docs[0] else str(uuid.uuid4()),
            document_id=page.id,
            batch=batch,
            title=page.title,
            kind=page.kind,
            deleted_by=by,
            document=to_json(page),
            revisions=[to_json(revision) for revision in history],
            frozen=freeze(page.body or "", blocks.get(page.id, {})) if is_live(page.body) else None,
        )
        db.add(row)
        root = root or row
    # Foreign keys are off: the subtree goes by hand, deepest first.
    for page in reversed(docs):
        await db.execute(delete(DocumentRevision).where(DocumentRevision.document_id == page.id))
        await doc_search.unindex_document(db, page.id)
        await db.delete(page)
    await db.flush()
    assert root is not None
    return root


async def batches(db: AsyncSession) -> list[dict[str, Any]]:
    """What is in the Trash, one entry per deletion, newest first."""
    columns = (
        TrashedDocument.id,
        TrashedDocument.batch,
        TrashedDocument.title,
        TrashedDocument.kind,
        TrashedDocument.deleted_by,
        TrashedDocument.deleted_at,
    )
    rows = (await db.execute(select(*columns).order_by(TrashedDocument.deleted_at.desc()))).all()
    inside: dict[str, list[str]] = {}
    for row in rows:
        if row.id != row.batch:
            inside.setdefault(row.batch, []).append(row.title)
    return [
        {
            "id": row.batch,
            "title": row.title,
            "kind": row.kind,
            "deleted_by": row.deleted_by,
            "deleted_at": row.deleted_at,
            "inside": sorted(inside.get(row.batch, []), key=str.lower),
        }
        for row in rows
        if row.id == row.batch
    ]


async def _rows(db: AsyncSession, batch: str) -> Sequence[TrashedDocument]:
    return (await db.execute(select(TrashedDocument).where(TrashedDocument.batch == batch))).scalars().all()


async def bring_back(db: AsyncSession, batch: str) -> list[Document]:
    """Put a deletion back where it was, as far as that place still exists. Does not commit.

    A guide comes back private: turning it on is always a decision of its own.
    """
    rows = {row.document_id: row for row in await _rows(db, batch)}
    for doc_id in rows:
        if await db.get(Document, doc_id) is not None:
            raise ValueError("That page already exists again, so there is nothing to put back.")
    restored: list[Document] = []
    waiting = dict(rows)
    while waiting:
        # Folders before what is in them.
        ready = [row for row in waiting.values() if row.document.get("parent_id") not in waiting]
        for row in ready or list(waiting.values()):
            waiting.pop(row.document_id)
            restored.append(await _restore(db, row))
    return restored


async def _restore(db: AsyncSession, row: TrashedDocument) -> Document:
    values = from_json(Document, row.document)
    values.update(is_guide=False)
    parent = await db.get(Document, values["parent_id"]) if values.get("parent_id") else None
    values["parent_id"] = parent.id if parent is not None and parent.kind == "folder" else None
    for key, model in (("device_id", InventoryDevice), ("node_id", Node), ("design_id", Design)):
        ref = values.get(key)
        if not ref:
            continue
        taken = select(Document.id).where(getattr(Document, key) == ref)
        if await db.get(model, ref) is None or (await db.execute(taken)).first():
            values[key] = None
            if key == "device_id" and row.frozen is not None:
                values["body"] = collapse(row.frozen)
    homepage = select(Document.id).where(Document.is_homepage.is_(True))
    if values.get("is_homepage") and (await db.execute(homepage)).first():
        values["is_homepage"] = False
    slug = values.get("guide_slug")
    if slug and (await db.execute(select(Document.id).where(Document.guide_slug == slug))).first():
        values["guide_slug"] = None
    values["slug"] = await unique_slug(db, values["title"], parent_id=values["parent_id"])
    doc = Document(**values)
    db.add(doc)
    await db.flush()
    db.add_all(DocumentRevision(**from_json(DocumentRevision, revision)) for revision in row.revisions or [])
    await db.delete(row)
    await db.flush()
    await doc_search.index_document(db, doc)
    return doc


async def empty(db: AsyncSession, batch: str | None = None) -> int:
    """Delete for good: one deletion, or everything. Does not commit."""
    query = select(TrashedDocument)
    if batch is not None:
        query = query.where(TrashedDocument.batch == batch)
    rows = (await db.execute(query)).scalars().all()
    alive = set((await db.execute(select(Document.id))).scalars())
    for row in rows:
        if row.document_id not in alive:
            await db.execute(delete(DocumentProposal).where(DocumentProposal.document_id == row.document_id))
        await db.delete(row)
    return len(rows)
