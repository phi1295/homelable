"""Clear document links when the thing a document describes is deleted.

The schema declares `ON DELETE SET NULL` on `documents.device_id`, `node_id` and
`design_id`, but SQLite runs here with foreign keys off (see
`api/routes/scan.py::delete_pending`), so nothing enforces it. Without this the
column would keep naming a row that no longer exists and the document would look
linked while resolving to nothing.

Clearing rather than deleting is deliberate: the inventory outlives the canvas,
and what the user wrote outlives both. The document survives as an orphan,
keeping its denormalized `title`, and can be re-linked or filed into the Library.
"""

from collections.abc import Sequence

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Document
from app.services.doc_live import freeze, is_live


async def unlink_documents(
    db: AsyncSession,
    *,
    device_ids: Sequence[str] | None = None,
    node_ids: Sequence[str] | None = None,
    design_ids: Sequence[str] | None = None,
) -> None:
    """Orphan every document pointing at any of the given rows.

    Caller commits — this is meant to run inside the same transaction as the
    delete it accompanies.
    """
    if device_ids:
        await freeze_live_documents(db, device_ids)
    for column, ids in (
        (Document.device_id, device_ids),
        (Document.node_id, node_ids),
        (Document.design_id, design_ids),
    ):
        if ids:
            await db.execute(update(Document).where(column.in_(list(ids))).values({column: None}))


async def freeze_live_documents(db: AsyncSession, device_ids: Sequence[str]) -> None:
    """Write the last facts into the pages of devices about to go.

    A live page reads its facts from the device, so without this the page would
    outlive the device with empty panels. Call it while the rows still exist.
    """
    # Here, not at the top: the routes import this module.
    from app.api.routes.documents import live_blocks_for
    from app.services.doc_search import index_document

    docs = [
        doc
        for doc in (
            await db.execute(select(Document).where(Document.device_id.in_(list(device_ids))))
        ).scalars().all()
        if is_live(doc.body)
    ]
    blocks = await live_blocks_for(db, docs)
    for doc in docs:
        doc.body = freeze(doc.body or "", blocks.get(doc.id, {}))
        await db.flush()
        await index_document(db, doc)
