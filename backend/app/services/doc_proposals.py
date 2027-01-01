"""What stands between a change and a page: questions about passwords, and the owner's approval.

A public guide is read by visitors. An AI tool may suggest new words for one,
and they wait here until the owner takes or refuses them.
"""

from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Document, DocumentProposal
from app.services.doc_live import collapse
from app.services.secret_check import Finding, find_secrets, unsettled


def as_json(findings: list[Finding]) -> list[dict[str, Any]]:
    return [{"line": f.line, "what": f.what, "hint": f.hint, "near": f.near} for f in findings]


def settle(doc: Document, findings: list[Finding]) -> None:
    """Remember the owner said these are not passwords."""
    doc.not_secrets = sorted({*(doc.not_secrets or []), *(finding.digest for finding in findings)})


def ask_about_secrets(doc: Document, text: str, *, answer: str | None, by: str) -> None:
    """Refuse text that seems to hold a password until the owner has answered for it.

    What a private page already held is not asked about again. A guide must be
    clean: there, "keep it anyway" is not an answer.
    """
    before = "" if doc.is_guide else doc.body or ""
    found = unsettled(text, settled=doc.not_secrets, before=before)
    if not found:
        return
    if by == "mcp":
        lines = ", ".join(f"line {finding.line} ({finding.what})" for finding in found[:5])
        raise HTTPException(
            422,
            f"This looks like it contains a password, key or token: {lines}. Nothing was saved. "
            "Write where it is kept instead, never the secret itself.",
        )
    if answer == "not":
        settle(doc, found)
    elif answer != "keep" or doc.is_guide:
        raise HTTPException(409, {"code": "secrets", "guide": bool(doc.is_guide), "findings": as_json(found)})


def owner_only_if_public(doc: Document, by: str) -> None:
    if by == "mcp" and doc.is_guide:
        raise HTTPException(403, "Visitors read this page, so only its owner can do that")


async def waiting(db: AsyncSession) -> set[str]:
    """The pages with a change to look at."""
    return set((await db.execute(select(DocumentProposal.document_id))).scalars())


async def for_page(db: AsyncSession, document_id: str) -> list[DocumentProposal]:
    query = select(DocumentProposal).where(DocumentProposal.document_id == document_id)
    return list((await db.execute(query.order_by(DocumentProposal.created_at))).scalars())


def outdated(proposal: DocumentProposal, doc: Document) -> bool:
    return proposal.base_body != (doc.body or "")


async def current(db: AsyncSession, doc: Document) -> DocumentProposal | None:
    """The waiting change that still fits the page."""
    found = [p for p in await for_page(db, doc.id) if p.source == "mcp" and not outdated(p, doc)]
    return found[-1] if found else None


async def propose(
    db: AsyncSession, doc: Document, *, title: str | None, body: str, note: str | None, source: str = "mcp"
) -> None:
    """Keep a change for the owner to look at. One that builds on the last one takes its place."""
    body, note = collapse(body), (note or "").strip() or None
    earlier = await current(db, doc) if source == "mcp" else None
    if earlier is not None:
        earlier.title, earlier.body = title or earlier.title, body
        earlier.note = "\n".join(dict.fromkeys(line for line in (earlier.note, note) if line)) or None
        return
    if body == (doc.body or "") and (title or doc.title) == doc.title:
        return
    db.add(
        DocumentProposal(
            document_id=doc.id, title=title or doc.title, body=body, base_body=doc.body or "", note=note, source=source
        )
    )


def secrets_in(text: str) -> list[dict[str, Any]]:
    return as_json(find_secrets(text))
