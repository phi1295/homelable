"""The directory page (open to the network), and arranging it (signed in)."""

import asyncio
import time
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.routes.documents import live_blocks_for
from app.core.config import settings
from app.db.database import get_db
from app.db.models import Document
from app.schemas.directory import DirectoryDraft
from app.services import directory, directory_layout, doc_guides, host_services
from app.services.directory_layout import Card, Page

router = APIRouter()

# How old the list of running services may be before opening the page asks for a new one.
_FRESH_SECONDS = 300
_last_asked = -float(_FRESH_SECONDS)


@router.get("/", response_class=HTMLResponse, include_in_schema=False)
@router.get("", response_class=HTMLResponse)
async def directory_page(background: BackgroundTasks, db: AsyncSession = Depends(get_db)) -> HTMLResponse:
    """Everything people can open or use. No sign-in."""
    if not settings.directory_enabled:
        raise HTTPException(404, "The directory is turned off")
    html, policy = await _draw(db)
    global _last_asked
    if time.monotonic() - _last_asked > _FRESH_SECONDS:
        # Once per few minutes however many people open it, and nobody waits for the answer.
        _last_asked = time.monotonic()
        background.add_task(host_services.refresh_quietly)
    return _shown(html, policy)


def _shown(html: str, policy: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(
        html,
        status_code=status,
        headers={
            "Content-Security-Policy": policy,
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        },
    )


@router.get("/guide/{slug}", response_class=HTMLResponse)
async def guide_page(slug: str, db: AsyncSession = Depends(get_db)) -> HTMLResponse:
    """One guide. No sign-in. Any other page is answered as if it did not exist."""
    if not settings.directory_enabled:
        raise HTTPException(404, "The directory is turned off")
    guides = (await db.execute(select(Document).where(Document.is_guide.is_(True)))).scalars().all()
    doc = next((guide for guide in guides if guide.guide_slug == slug), None)
    if doc is None:
        words = "<p>This guide is not here any more. It may have moved or been taken down.</p>"
        return _shown(*doc_guides.page_html("Guide not found", words), status=404)
    addresses = {key: str(guide.guide_slug) for guide in guides for key in (guide.id, guide.title.strip().lower())}
    blocks = (await live_blocks_for(db, [doc])).get(doc.id, {})
    content = doc_guides.content_html(doc.title, doc.body or "", blocks, addresses)
    changed = doc.edited_at or doc.created_at
    return _shown(*doc_guides.page_html(doc.title, content, updated=f"Last changed {changed:%-d %B %Y}"))


async def _draw(db: AsyncSession, layout: dict[str, Any] | None = None) -> tuple[str, str]:
    page, found, state = await directory_layout.load_page(db, layout)
    rows = directory_layout.details(page, found)
    if layout is None:
        await asyncio.to_thread(directory_layout.write_snapshot, rows)
    return directory.render(
        page, rows, checked_at=(state.facts or {}).get("checked_at"), edit=directory.edit_url(found)
    )


def _card(card: Card) -> dict[str, Any]:
    found = card.found
    return {
        "id": card.id,
        "kind": found.kind,
        "name": found.name,
        "description": found.description,
        "url": found.url or "",
        "auto_url": found.auto_url or "",
        "usage": card.usage,
        "icon": card.icon,
        "pinned": card.pinned,
        "hidden": card.hidden,
        "device": found.device,
        "note": card.note,
        "reason": None if card.hidden else found.reason,
        "guides": [title for _, title in card.guides],
    }


def _arranged(page: Page, state: Any) -> dict[str, Any]:
    return {
        "version": directory_layout.version(state),
        "title": page.title,
        "welcome": page.welcome,
        "arranged": page.arranged,
        "can_undo": bool(state.previous),
        "groups": [
            {
                "id": g.id,
                "name": g.name,
                "collapsed": g.collapsed,
                "hidden": g.hidden,
                "cards": [_card(c) for c in g.cards],
            }
            for g in page.groups
        ],
        "off": [_card(card) for card in page.off],
        "icons": directory.ICONS,
    }


@router.get("/layout")
async def get_layout(db: AsyncSession = Depends(get_db), _: str = Depends(get_current_user)) -> dict[str, Any]:
    page, _found, state = await directory_layout.load_page(db)
    return _arranged(page, state)


@router.put("/layout")
async def save_layout(
    draft: DirectoryDraft, db: AsyncSession = Depends(get_db), _: str = Depends(get_current_user)
) -> dict[str, Any]:
    """Save the arranged page. A draft begun before someone else's save is refused, not merged."""
    state = await directory_layout.load_state(db)
    if draft.version != directory_layout.version(state):
        raise HTTPException(409, "The directory was changed somewhere else since you opened it")
    await _apply(db, draft)
    await db.commit()
    page, found, state = await directory_layout.load_page(db)
    await asyncio.to_thread(directory_layout.write_snapshot, directory_layout.details(page, found))
    return _arranged(page, state)


async def _apply(db: AsyncSession, draft: DirectoryDraft) -> None:
    try:
        await directory_layout.save(db, draft.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    await db.flush()


@router.post("/preview", response_class=HTMLResponse)
async def preview_layout(
    draft: DirectoryDraft, db: AsyncSession = Depends(get_db), _: str = Depends(get_current_user)
) -> HTMLResponse:
    """The page as visitors would see this draft. Nothing is kept."""
    try:
        await _apply(db, draft)
        page, found, state = await directory_layout.load_page(db)
        rows = directory_layout.details(page, found)
        html, _policy = directory.render(page, rows, checked_at=(state.facts or {}).get("checked_at"))
    finally:
        await db.rollback()
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})


@router.post("/undo")
async def undo_layout(db: AsyncSession = Depends(get_db), _: str = Depends(get_current_user)) -> dict[str, Any]:
    if not await directory_layout.undo_save(db):
        raise HTTPException(409, "There is nothing to undo")
    await db.commit()
    page, _found, state = await directory_layout.load_page(db)
    return _arranged(page, state)


@router.post("/refresh")
async def refresh_host_services(_: str = Depends(get_current_user)) -> dict[str, int | bool | str | None]:
    """Ask this machine what runs on it now."""
    if not host_services.installed():
        return {"available": False, "changed": 0, "error": None}
    try:
        return {"available": True, "changed": await host_services.refresh(), "error": None}
    except host_services.HelperUnavailable as exc:
        return {"available": True, "changed": 0, "error": str(exc)}
