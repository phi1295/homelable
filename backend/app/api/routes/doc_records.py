"""Guides, waiting changes, the Trash and imports: what only the owner does with pages.

Mounted before the documents routes, whose `/{document_id}` would answer for these paths.
"""

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, get_auth_context, get_current_user, require_owner
from app.api.routes.documents import (
    _FILED_UNDER,
    _adopt_frontmatter_title,
    _apply_body,
    _record_revision,
    _response,
    folder_named,
)
from app.db.database import get_db
from app.db.models import Document, DocumentProposal
from app.schemas.documents import (
    DocumentResponse,
    GuideRequest,
    ImportRequest,
    ImportResult,
    ProposalResponse,
    RecordAnswer,
    SecretsRequest,
    TrashEntry,
)
from app.services import directory_layout, doc_import, doc_proposals, doc_search, doc_trash, record_check
from app.services.doc_tree import slugify, unique_slug
from app.services.secret_check import unsettled

router = APIRouter()

_DATA = Path(__file__).parents[2] / "data"


async def _page(db: AsyncSession, document_id: str) -> Document:
    doc = await db.get(Document, document_id)
    if doc is None:
        raise HTTPException(404, "Document not found")
    return doc


@router.get("/ai-instructions", response_model=dict[str, str])
async def ai_instructions(_: str = Depends(get_current_user)) -> dict[str, str]:
    """What to tell an AI tool: everything, for one chat, and a short form to keep in its settings."""
    return {
        "text": (_DATA / "AI-INSTRUCTIONS.md").read_text(encoding="utf-8"),
        "standing": (_DATA / "AI-STANDING-INSTRUCTIONS.md").read_text(encoding="utf-8"),
    }


# ── what is not written down yet ────────────────────────────────────────────


@router.get("/record-check", response_model=dict[str, Any])
async def check_records(db: AsyncSession = Depends(get_db), _: str = Depends(get_current_user)) -> dict[str, Any]:
    """The services on this machine with the records about them, and the records with empty sections."""
    return await record_check.check(db)


@router.put("/record-check", response_model=dict[str, Any])
async def answer_record_check(
    body: RecordAnswer, db: AsyncSession = Depends(get_db), _: str = Depends(require_owner)
) -> dict[str, Any]:
    changes = body.model_dump(exclude_unset=True)
    if changes.get("document_id"):
        await _page(db, changes["document_id"])
    if not await record_check.answer(db, body.key, changes):
        raise HTTPException(404, "That service is not on this machine any more")
    await db.commit()
    return await record_check.check(db)


# ── guides ──────────────────────────────────────────────────────────────────


async def _guide_address(db: AsyncSession, title: str) -> str:
    base = address = slugify(title)
    taken = set((await db.execute(select(Document.guide_slug).where(Document.guide_slug.is_not(None)))).scalars())
    count = 2
    while address in taken:
        address, count = f"{base}-{count}", count + 1
    return address


@router.put("/{document_id}/guide", response_model=DocumentResponse)
async def set_guide(
    document_id: str,
    body: GuideRequest,
    db: AsyncSession = Depends(get_db),
    _: str = Depends(require_owner),
) -> DocumentResponse:
    """Open a page to visitors, or close it. The only thing that does either."""
    doc = await _page(db, document_id)
    if doc.kind == "folder":
        raise HTTPException(400, "A folder cannot be a guide")
    if body.on:
        found = unsettled(doc.body or "", settled=doc.not_secrets)
        if found and body.secrets != "not":
            detail = {"code": "secrets", "guide": True, "findings": doc_proposals.as_json(found)}
            raise HTTPException(409, detail)
        doc_proposals.settle(doc, found)
        doc.guide_slug = doc.guide_slug or await _guide_address(db, doc.title)
        if "card" in body.model_fields_set:
            doc.guide_card = await _card_ref(db, body.card)
    doc.is_guide = body.on
    await db.commit()
    await db.refresh(doc)
    return await _response(db, doc)


async def _card_ref(db: AsyncSession, card_id: str | None) -> dict[str, object] | None:
    if not card_id:
        return None
    page, _found, _state = await directory_layout.load_page(db)
    cards = [card for group in page.groups for card in group.cards] + page.off
    card = next((card for card in cards if card.id == card_id), None)
    if card is None:
        raise HTTPException(404, "That card is no longer on the directory")
    return {"id": card.id, "kind": card.found.kind, "ref": card.found.ref}


# ── changes waiting for the owner ───────────────────────────────────────────


@router.get("/{document_id}/proposals", response_model=list[ProposalResponse])
async def list_proposals(
    document_id: str, db: AsyncSession = Depends(get_db), _: str = Depends(get_current_user)
) -> list[ProposalResponse]:
    doc = await _page(db, document_id)
    return [
        ProposalResponse.model_validate(proposal).model_copy(
            update={"outdated": doc_proposals.outdated(proposal, doc)}
        )
        for proposal in await doc_proposals.for_page(db, document_id)
    ]


async def _proposal(db: AsyncSession, document_id: str, proposal_id: str) -> DocumentProposal:
    proposal = await db.get(DocumentProposal, proposal_id)
    if proposal is None or proposal.document_id != document_id:
        raise HTTPException(404, "That change is no longer waiting")
    return proposal


@router.post("/{document_id}/proposals/{proposal_id}/accept", response_model=DocumentResponse)
async def accept_proposal(
    document_id: str,
    proposal_id: str,
    body: SecretsRequest | None = None,
    db: AsyncSession = Depends(get_db),
    _: str = Depends(require_owner),
) -> DocumentResponse:
    doc, proposal = await _page(db, document_id), await _proposal(db, document_id, proposal_id)
    doc_proposals.ask_about_secrets(doc, proposal.body, answer=body.secrets if body else None, by="you")
    if proposal.body != doc.body:
        await _record_revision(db, doc, "mcp" if proposal.source == "mcp" else "import", proposal.note)
        _apply_body(doc, proposal.body)
        doc.edited_at = datetime.now(timezone.utc)
        await _adopt_frontmatter_title(db, doc)
    if proposal.title != doc.title and not doc.device_id:
        doc.title = proposal.title
        doc.slug = await unique_slug(db, doc.title, parent_id=doc.parent_id, exclude_id=doc.id)
    await db.delete(proposal)
    await db.flush()
    await doc_search.index_document(db, doc)
    await db.commit()
    await db.refresh(doc)
    return await _response(db, doc)


@router.delete("/{document_id}/proposals/{proposal_id}", status_code=204)
async def refuse_proposal(
    document_id: str, proposal_id: str, db: AsyncSession = Depends(get_db), _: str = Depends(require_owner)
) -> None:
    await db.delete(await _proposal(db, document_id, proposal_id))
    await db.commit()


# ── the Trash ───────────────────────────────────────────────────────────────


@router.get("/trash", response_model=list[TrashEntry])
async def list_trash(db: AsyncSession = Depends(get_db), _: str = Depends(require_owner)) -> list[TrashEntry]:
    return [TrashEntry(**entry) for entry in await doc_trash.batches(db)]


@router.post("/trash/{entry_id}/restore", response_model=list[str])
async def restore_from_trash(
    entry_id: str, db: AsyncSession = Depends(get_db), _: str = Depends(require_owner)
) -> list[str]:
    """Put a deleted page back, with its history and what was filed under it."""
    try:
        restored = await doc_trash.bring_back(db, entry_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if not restored:
        raise HTTPException(404, "That is no longer in the Trash")
    await db.commit()
    return [doc.id for doc in restored]


@router.delete("/trash/{entry_id}", status_code=204)
async def delete_for_good(
    entry_id: str, db: AsyncSession = Depends(get_db), _: str = Depends(require_owner)
) -> None:
    if not await doc_trash.empty(db, entry_id):
        raise HTTPException(404, "That is no longer in the Trash")
    await db.commit()


@router.delete("/trash", status_code=204)
async def empty_trash(db: AsyncSession = Depends(get_db), _: str = Depends(require_owner)) -> None:
    await doc_trash.empty(db)
    await db.commit()


# ── imports ─────────────────────────────────────────────────────────────────


@router.post("/import", response_model=list[ImportResult])
async def import_pages(
    body: ImportRequest,
    db: AsyncSession = Depends(get_db),
    context: AuthContext = Depends(get_auth_context),
) -> list[ImportResult]:
    """Make private pages from text written elsewhere. ``check`` says what would happen and keeps nothing.

    Pages that cannot be made are answered for one by one; the rest are made.
    """
    if not body.items:
        raise HTTPException(400, "There is nothing to import")
    if len(body.items) > doc_import.MAX_FILES:
        raise HTTPException(400, f"Import at most {doc_import.MAX_FILES} files at a time")
    docs = (await db.execute(select(Document).where(Document.kind != "folder"))).scalars().all()
    # A guide is never written over from outside.
    by_title = {doc.title.strip().lower(): doc for doc in docs if not doc.is_guide and not doc.device_id}
    results: list[ImportResult] = []
    for item in body.items:
        result = ImportResult(name=item.name)
        results.append(result)
        try:
            page = doc_import.read(item.name, item.text)
        except ValueError as exc:
            result.error = str(exc)
            continue
        result.title, result.record = page.title, page.template_id == "record"
        twin = by_title.get(page.title.lower())
        result.same_as = {"id": twin.id, "title": twin.title} if twin else None
        target = await db.get(Document, item.into) if item.into else None
        if item.into and (target is None or target.is_guide or target.kind == "folder"):
            result.error = "The page to update is not there any more, or visitors can read it"
            continue
        found = unsettled(
            page.body, settled=target.not_secrets if target else None, before=(target.body or "") if target else ""
        )
        result.secrets = doc_proposals.as_json(found)
        if body.check:
            continue
        if found and (item.secrets is None or context.auth_method == "mcp"):
            result.error = "It looks like it contains a password, key or token"
            continue
        if target is None:
            folder = await folder_named(db, _FILED_UNDER[page.template_id]) if page.template_id else None
            parent_id = folder.id if folder else None
            target = Document(
                kind="page",
                title=page.title,
                slug=await unique_slug(db, page.title, parent_id=parent_id),
                parent_id=parent_id,
                template_id=page.template_id,
            )
            db.add(target)
        elif page.body != target.body:
            await _record_revision(db, target, "import", f"Imported from {item.name}" if item.name else None)
        if item.secrets == "not":
            doc_proposals.settle(target, found)
        _apply_body(target, page.body)
        target.edited_at = datetime.now(timezone.utc)
        await db.flush()
        await doc_search.index_document(db, target)
        result.document_id = target.id
    await db.commit()
    return results
