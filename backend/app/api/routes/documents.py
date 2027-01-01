"""Documents — the markdown documentation space.

The device-document tree is pivoted client-side (zone, subnet, type…). The
generated header is written once; the only flow that rewrites a body is
update-from-device, through the three-way merge of `doc_reconcile`.
"""

import re
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, get_auth_context, get_current_user
from app.db.database import get_db
from app.db.models import Design, Document, DocumentRevision, Edge, InventoryDevice, Node, Rack, RackDevice
from app.schemas.documents import (
    BacklinkHit,
    CoverageResponse,
    DocumentCreate,
    DocumentResponse,
    DocumentSummary,
    DocumentUpdate,
    MakeLiveResponse,
    ReconcileChange,
    ResolutionItem,
    RevisionResponse,
    RevisionSummary,
    ScaffoldRequest,
    ScaffoldResponse,
    SearchHit,
    SearchResponse,
    SecretsRequest,
    ServicePageRequest,
    UpdateApplyRequest,
    UpdatePreviewRequest,
    UpdatePreviewResponse,
)
from app.services import doc_backlinks, doc_proposals, doc_search, doc_trash
from app.services.design_order import LIST_ORDER
from app.services.doc_export import ExportDoc, build_zip
from app.services.doc_live import (
    collapse,
    expand,
    is_live,
    is_service_page,
    make_live,
    render_live_blocks,
    render_live_document,
    render_service_document,
)
from app.services.doc_reconcile import (
    Resolution,
    Result,
    preview_id,
    reconcile,
)
from app.services.doc_template import (
    BLOCKS,
    TEMPLATE_DEVICE,
    TEMPLATE_GUIDE,
    TEMPLATE_HOMEPAGE,
    TEMPLATE_RECORD,
    device_name,
    facts_snapshot,
    render_block,
    render_device_document,
    render_homepage_document,
    render_library_document,
)
from app.services.doc_tree import (
    REVISION_LIMIT,
    TREE_KINDS,
    is_ancestor,
    keeps_every_version,
    parse_frontmatter,
    tags_from,
    unique_slug,
)
from app.services.inventory_sync import _service_identity_key

router = APIRouter()

TEMPLATE_SERVICE = "service"
SERVICES_FOLDER = "Services"

# Furniture a device can sit *in* — not `text`, a caption rather than a place.
_ZONE_TYPES = {"group", "groupRect"}

_INTERVAL = re.compile(r"^\s*(\d+)\s*([dwmy])\s*$", re.IGNORECASE)
_INTERVAL_DAYS = {"d": 1, "w": 7, "m": 30, "y": 365}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    """SQLite hands back naive datetimes; compare them as UTC."""
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _parse_interval(raw: Any) -> timedelta | None:
    """`review_every: 6m` → 180 days. Anything unparseable means "never due"."""
    match = _INTERVAL.match(str(raw or ""))
    if not match:
        return None
    return timedelta(days=int(match.group(1)) * _INTERVAL_DAYS[match.group(2).lower()])


def _apply_body(doc: Document, body: str) -> None:
    """Store a body and refresh the frontmatter/tags cache derived from it."""
    body = collapse(body)
    doc.body = body
    frontmatter = parse_frontmatter(body)
    doc.frontmatter = frontmatter
    doc.tags = tags_from(frontmatter)
    if frontmatter.get("template") == TEMPLATE_RECORD and not doc.device_id:
        doc.template_id = TEMPLATE_RECORD  # from here on, every version is kept


async def _adopt_frontmatter_title(db: AsyncSession, doc: Document) -> None:
    """Take the title from the frontmatter, the only place a document is named."""
    front = doc.frontmatter if isinstance(doc.frontmatter, dict) else {}
    title = front.get("title")
    if is_service_page(doc.body) or (doc.device_id and is_live(doc.body)):
        return  # named by its service or device
    if not isinstance(title, str) or not title.strip() or title.strip() == doc.title:
        return
    doc.title = title.strip()
    doc.slug = await unique_slug(db, doc.title, parent_id=doc.parent_id, exclude_id=doc.id)


async def _record_revision(db: AsyncSession, doc: Document, reason: str, note: str | None = None) -> None:
    """Snapshot the current body, then prune the document's oldest history."""
    note = (note or "").strip() or None
    db.add(DocumentRevision(document_id=doc.id, title=doc.title, body=doc.body or "", reason=reason, note=note))
    await db.flush()
    if keeps_every_version(doc):
        return
    stale = (
        await db.execute(
            select(DocumentRevision)
            .where(DocumentRevision.document_id == doc.id)
            .order_by(DocumentRevision.saved_at.desc(), DocumentRevision.id.desc())
            .offset(REVISION_LIMIT)
        )
    ).scalars().all()
    for revision in stale:
        await db.delete(revision)


async def _device_contexts(db: AsyncSession, device_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Zone, rack placement and canvas neighbours (each optional) for a batch of devices.

    Queries scale with zone nesting depth, not with the number of devices.
    """
    contexts: dict[str, dict[str, Any]] = {
        device_id: {"zone_label": None, "rack": None, "connections": []} for device_id in device_ids
    }
    if not contexts:
        return contexts

    # A device placed on several canvases is described by its oldest node.
    node_of: dict[str, Node] = {}
    for node in (
        await db.execute(select(Node).where(Node.device_id.in_(contexts)).order_by(Node.created_at))
    ).scalars():
        if node.device_id is not None:
            node_of.setdefault(node.device_id, node)

    # One query per nesting level, until each chain meets a zone, ends or loops.
    known: dict[str, Node] = {}
    cursor = {device_id: node.parent_id for device_id, node in node_of.items() if node.parent_id}
    seen: dict[str, set[str]] = {device_id: set() for device_id in cursor}
    while cursor:
        missing = {parent_id for parent_id in cursor.values() if parent_id not in known}
        if missing:
            for found in (await db.execute(select(Node).where(Node.id.in_(missing)))).scalars():
                known[found.id] = found
        following: dict[str, str] = {}
        for device_id, parent_id in cursor.items():
            seen[device_id].add(parent_id)
            parent = known.get(parent_id)
            if parent is None:
                continue
            if parent.type in _ZONE_TYPES:
                contexts[device_id]["zone_label"] = parent.label
            elif parent.parent_id and parent.parent_id not in seen[device_id]:
                following[device_id] = parent.parent_id
        cursor = following

    device_of_node = {node.id: device_id for device_id, node in node_of.items()}
    if device_of_node:
        peers_of: dict[str, set[str]] = {device_id: set() for device_id in node_of}
        edges = (
            await db.execute(
                select(Edge).where(Edge.source.in_(device_of_node) | Edge.target.in_(device_of_node))
            )
        ).scalars().all()
        for edge in edges:
            if edge.source in device_of_node:
                peers_of[device_of_node[edge.source]].add(edge.target)
            if edge.target in device_of_node:
                peers_of[device_of_node[edge.target]].add(edge.source)
        peer_ids = set().union(*peers_of.values())
        if peer_ids:
            labels = dict(
                (await db.execute(select(Node.id, Node.label).where(Node.id.in_(peer_ids)))).tuples().all()
            )
            for device_id, peers in peers_of.items():
                contexts[device_id]["connections"] = sorted(
                    {labels[peer] for peer in peers if labels.get(peer)}
                )

    mounts: dict[str, RackDevice] = {}
    for mount in (
        await db.execute(select(RackDevice).where(RackDevice.device_id.in_(contexts)))
    ).scalars():
        if mount.device_id is not None:
            mounts.setdefault(mount.device_id, mount)
    if mounts:
        racks = {
            rack.id: rack
            for rack in (
                await db.execute(select(Rack).where(Rack.id.in_({m.rack_id for m in mounts.values()})))
            ).scalars()
        }
        for device_id, mount in mounts.items():
            rack = racks.get(mount.rack_id)
            contexts[device_id]["rack"] = {
                "name": rack.name if rack else None,
                "u_start": mount.u_start,
                "u_height": mount.u_height,
                "col_span": mount.col_span,
            }
    return contexts


async def _device_context(db: AsyncSession, device_id: str) -> dict[str, Any]:
    """Zone, rack placement and canvas neighbours for one device."""
    return (await _device_contexts(db, [device_id]))[device_id]


async def _scaffold_body(db: AsyncSession, doc: Document, template_id: str | None) -> None:
    """Generate this document's initial body. Called once, at creation."""
    if doc.device_id:
        device = await db.get(InventoryDevice, doc.device_id)
        if device is not None:
            _apply_body(doc, render_live_document(device, created=_now().date().isoformat()))
            doc.title = device_name(device)
            doc.slug = await unique_slug(db, doc.title, parent_id=doc.parent_id, exclude_id=doc.id)
            doc.baseline_body = None
            doc.facts_snapshot = facts_snapshot(device)
            doc.facts_synced_at = _now()
            doc.template_id = TEMPLATE_DEVICE
            return
    if template_id == TEMPLATE_SERVICE:
        service = (await _services_of_pages(db, [doc])).get(doc.id, (None, doc.facts_snapshot or {}))[1]
        _apply_body(doc, render_service_document(service, created=_now().date().isoformat()))
        doc.template_id = TEMPLATE_SERVICE
        return
    if template_id == TEMPLATE_HOMEPAGE:
        designs = (await db.execute(select(Design).order_by(*LIST_ORDER))).scalars().all()
        # Not in SQL: an unflushed document has no id, and `id != NULL` matches nothing.
        docs = [d for d in (await db.execute(select(Document))).scalars().all() if d is not doc]
        devices = (
            await db.execute(select(InventoryDevice).where(InventoryDevice.status != "hidden"))
        ).scalars().all()
        _apply_body(
            doc,
            render_homepage_document(doc.title, designs=list(designs), docs=docs, devices=list(devices)),
        )
        doc.template_id = TEMPLATE_HOMEPAGE
        return
    _apply_body(doc, render_library_document(template_id or "blank", doc.title))
    doc.template_id = template_id or "blank"


async def _drifted_ids(
    db: AsyncSession, pairs: list[tuple[Document, InventoryDevice | None]]
) -> set[str]:
    """The documents whose device has moved on in a way the body does not show yet.

    A changed snapshot only makes a candidate; the merge decides, since the body
    may already say what the device says now.
    """
    candidates = [
        (doc, device)
        for doc, device in pairs
        if doc.device_id and doc.facts_snapshot and device is not None and not is_live(doc.body)
        and doc.facts_snapshot != facts_snapshot(device)
    ]
    contexts = await _device_contexts(db, [device.id for _, device in candidates])
    drifted: set[str] = set()
    for doc, device in candidates:
        generated = render_device_document(device, **contexts[device.id])
        result = await _reconcile_document(doc, [], generated=generated, snapshot=_sync_snapshot(doc))
        if result.auto or result.conflicts:
            drifted.add(doc.id)
    return drifted


async def _devices_for(db: AsyncSession, docs: list[Document]) -> dict[str, InventoryDevice]:
    """The devices a batch of documents describes, in one query."""
    wanted = {d.device_id for d in docs if d.device_id and d.facts_snapshot}
    if not wanted:
        return {}
    rows = (
        await db.execute(select(InventoryDevice).where(InventoryDevice.id.in_(wanted)))
    ).scalars().all()
    return {device.id: device for device in rows}


_FILED_UNDER = {TEMPLATE_RECORD: "Project records", TEMPLATE_GUIDE: "Guides", TEMPLATE_SERVICE: SERVICES_FOLDER}


async def folder_named(db: AsyncSession, title: str) -> Document:
    """The top folder of that name, made when there is none."""
    query = select(Document).where(
        Document.kind == "folder", Document.title == title, Document.parent_id.is_(None)
    )
    folder = (await db.execute(query)).scalars().first()
    if folder is None:
        folder = Document(kind="folder", title=title, slug=await unique_slug(db, title, parent_id=None))
        db.add(folder)
        await db.flush()
    return folder


async def _home_for(db: AsyncSession, body: DocumentCreate) -> str | None:
    """Where a new page goes: where it was asked for, or with its own kind."""
    if body.parent_id or body.kind != "page" or body.template_id not in (TEMPLATE_RECORD, TEMPLATE_GUIDE):
        return body.parent_id
    return (await folder_named(db, _FILED_UNDER[body.template_id])).id


def _summary(doc: Document, drifted: bool) -> DocumentSummary:
    payload = DocumentSummary.model_validate(doc)
    payload.drifted = drifted
    payload.live = is_live(doc.body)
    return payload


async def _response(db: AsyncSession, doc: Document) -> DocumentResponse:
    """One document, with the drift flag resolved against the live device."""
    payload = DocumentResponse.model_validate(doc)
    device = await db.get(InventoryDevice, doc.device_id) if doc.device_id else None
    payload.drifted = doc.id in await _drifted_ids(db, [(doc, device)])
    payload.live = is_live(doc.body)
    payload.proposed = doc.id in await doc_proposals.waiting(db)
    payload.live_blocks = (await live_blocks_for(db, [doc])).get(doc.id, {})
    if is_service_page(doc.body):
        found = (await _services_of_pages(db, [doc])).get(doc.id)
        payload.facts_device_id = found[0].id if found else None
    return payload


async def live_blocks_for(db: AsyncSession, docs: Sequence[Document]) -> dict[str, dict[str, str]]:
    """The current facts behind each document's live markers, by document id."""
    service_pages = [doc for doc in docs if not doc.device_id and is_service_page(doc.body)]
    wanted = {doc.device_id: doc for doc in docs if doc.device_id and is_live(doc.body)}
    if not wanted and not service_pages:
        return {}
    page_ids = set((await db.execute(select(Document.id))).scalars())
    devices = (
        await db.execute(select(InventoryDevice).where(InventoryDevice.id.in_(wanted)))
    ).scalars().all()
    contexts = await _device_contexts(db, [device.id for device in devices])
    out = {
        wanted[device.id].id: render_live_blocks(
            wanted[device.id].body or "", device, {**contexts[device.id], "pages": page_ids}
        )
        for device in devices
    }
    if service_pages:
        found = await _services_of_pages(db, service_pages)
        linked = select(Document.device_id, Document.id).where(Document.device_id.is_not(None))
        page_of = dict((await db.execute(linked)).tuples().all())
        for doc in service_pages:
            owner, service = found.get(doc.id, (None, doc.facts_snapshot or {}))
            out[doc.id] = render_live_blocks(doc.body or "", owner, {"service": service, "pages": page_of})
    return out


async def _services_of_pages(
    db: AsyncSession, docs: Sequence[Document]
) -> dict[str, tuple[InventoryDevice, dict[str, Any]]]:
    """The service each page is about, with its device. The service names its page, not the reverse."""
    ids = {doc.id for doc in docs}
    return {
        service["doc_id"]: (device, service)
        for device in (await db.execute(select(InventoryDevice))).scalars()
        for service in device.services or []
        if isinstance(service, dict) and service.get("doc_id") in ids
    }


def _sync_snapshot(doc: Document) -> dict[str, Any] | None:
    """The facts the document's baseline was computed against, if it has one."""
    return doc.facts_snapshot if isinstance(doc.facts_snapshot, dict) else None


async def _reconcile_document(
    doc: Document,
    resolutions: list[ResolutionItem],
    *,
    generated: str,
    snapshot: dict[str, Any] | None,
) -> Result:
    """The three-way merge of the live body against ``generated``, the body later saved as baseline."""
    return reconcile(
        current=doc.body or "",
        new=generated,
        baseline_body=doc.baseline_body,
        snapshot=snapshot,
        resolutions=[Resolution(r.id, r.choice, r.custom) for r in resolutions],
    )


async def _generated_body(db: AsyncSession, device: InventoryDevice) -> tuple[dict[str, Any], str]:
    """A device's render context and generated body, fetched once for both preview and baseline."""
    context = await _device_context(db, device.id)
    return context, render_device_document(device, **context)


def _live_binding(device: InventoryDevice, context: dict[str, Any], generated: str) -> dict[str, Any]:
    """The live inputs a proposal was computed from, generated body included."""
    return {"facts": facts_snapshot(device), "context": context, "generated": generated}


def _preview_payload(doc: Document, result: Result, live: dict[str, Any]) -> UpdatePreviewResponse:
    """A merge result on the wire; its preview id binds every input, so a save matches its preview exactly."""
    return UpdatePreviewResponse(
        preview_id=preview_id(
            doc.updated_at.isoformat(),
            _sync_snapshot(doc),
            doc.body or "",
            baseline_body=doc.baseline_body,
            live=live,
        ),
        changes=[ReconcileChange.model_validate(change) for change in result.changes],
        proposed_body=result.proposed_body,
        summary=result.summary,
        unresolved=[change.id for change in result.unresolved],
    )




@router.get("", response_model=list[DocumentSummary])
async def list_documents(
    kind: str | None = Query(None, description="Filter to one document kind"),
    parent_id: str | None = Query(None, description="Library children of this folder"),
    device_id: str | None = Query(None, description="The document describing this device"),
    tag: str | None = Query(None, description="Documents carrying this frontmatter tag"),
    orphaned: bool = Query(
        False, description="Only device/node/design documents whose subject was deleted (link now null)"
    ),
    db: AsyncSession = Depends(get_db),
    _: str = Depends(get_current_user),
) -> list[DocumentSummary]:
    query = select(Document)
    if orphaned:
        query = query.where(
            or_(
                and_(Document.kind == "device", Document.device_id.is_(None)),
                and_(Document.kind == "node", Document.node_id.is_(None)),
                and_(Document.kind == "design", Document.design_id.is_(None)),
            )
        )
    if kind:
        query = query.where(Document.kind == kind)
    if parent_id:
        query = query.where(Document.parent_id == parent_id)
    if device_id:
        query = query.where(Document.device_id == device_id)
    docs = (await db.execute(query.order_by(Document.sort_order, Document.title))).scalars().all()
    if tag:
        wanted = tag.lower()
        docs = [d for d in docs if any(str(t).lower() == wanted for t in (d.tags or []))]
    devices = await _devices_for(db, list(docs))
    drifted = await _drifted_ids(db, [(d, devices.get(d.device_id or "")) for d in docs])
    waiting = await doc_proposals.waiting(db)
    return [_summary(d, d.id in drifted).model_copy(update={"proposed": d.id in waiting}) for d in docs]


@router.get("/coverage", response_model=CoverageResponse)
async def coverage(
    db: AsyncSession = Depends(get_db),
    _: str = Depends(get_current_user),
) -> CoverageResponse:
    """How much of the homelab is actually written down."""
    devices = (
        await db.execute(select(InventoryDevice).where(InventoryDevice.status != "hidden"))
    ).scalars().all()
    docs = (await db.execute(select(Document))).scalars().all()
    by_device = {d.device_id: d for d in docs if d.device_id}

    drifted_ids = await _drifted_ids(
        db, [(by_device[device.id], device) for device in devices if device.id in by_device]
    )
    header_only = drifted = overdue = 0
    now = _now()
    for device in devices:
        doc = by_device.get(device.id)
        if doc is None:
            continue
        if doc.edited_at is None and doc.reviewed_at is None:
            header_only += 1
        if doc.id in drifted_ids:
            drifted += 1
        interval = _parse_interval((doc.frontmatter or {}).get("review_every"))
        since = _aware(doc.reviewed_at) or _aware(doc.created_at)
        if interval and since and now - since > interval:
            overdue += 1

    documented = sum(1 for device in devices if device.id in by_device)
    return CoverageResponse(
        devices=len(devices),
        documented=documented,
        header_only=header_only,
        missing=len(devices) - documented,
        drifted=drifted,
        overdue=overdue,
        notes_unmigrated=sum(
            1 for device in devices if (device.notes or "").strip() and device.id not in by_device
        ),
        library_pages=sum(1 for d in docs if d.kind in TREE_KINDS),
    )


@router.get("/search", response_model=SearchResponse)
async def search_documents(
    q: str = Query(..., description="Full-text query"),
    limit: int = Query(25, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    _: str = Depends(get_current_user),
) -> SearchResponse:
    engine, rows = await doc_search.search(db, q, limit)
    docs = {
        d.id: d
        for d in (
            await db.execute(select(Document).where(Document.id.in_([r["doc_id"] for r in rows])))
        ).scalars().all()
    }
    hits = [
        SearchHit(
            doc_id=row["doc_id"],
            title=docs[row["doc_id"]].title,
            kind=docs[row["doc_id"]].kind,
            snippet=row["snippet"] or "",
            device_id=docs[row["doc_id"]].device_id,
        )
        for row in rows
        if row["doc_id"] in docs
    ]
    hits += await _fact_hits(db, q, {hit.doc_id for hit in hits}, limit - len(hits))
    return SearchResponse(engine=engine, hits=hits)


async def _fact_hits(db: AsyncSession, q: str, seen: set[str], room: int) -> list[SearchHit]:
    """Live pages whose *facts* match: those are shown on the page but not stored in it."""
    terms = [term.strip('"').lower() for term in q.split() if term.strip('"')]
    if room <= 0 or not terms:
        return []
    docs = [
        doc
        for doc in (
            await db.execute(select(Document).order_by(Document.title))
        ).scalars().all()
        if doc.id not in seen and is_live(doc.body)
    ]
    blocks = await live_blocks_for(db, docs)
    hits: list[SearchHit] = []
    for doc in docs:
        lines = [line for text in blocks.get(doc.id, {}).values() for line in text.splitlines()]
        if not all(term in "\n".join(lines).lower() for term in terms):
            continue
        line = next(line for line in lines if terms[0] in line.lower())
        snippet = " · ".join(part.strip() for part in line.strip("| ").split("|") if part.strip())
        hits.append(SearchHit(doc_id=doc.id, title=doc.title, kind=doc.kind, snippet=snippet, device_id=doc.device_id))
    return hits[:room]


@router.get("/blocks", response_model=dict)
async def generated_block(
    block: str = Query(..., description=f"One of {sorted(BLOCKS)}"),
    device_id: str = Query(..., description="Device to read the facts from"),
    db: AsyncSession = Depends(get_db),
    _: str = Depends(get_current_user),
) -> dict[str, str]:
    """Render one generated section, for the editor's `/` insert menu."""
    if block not in BLOCKS:
        raise HTTPException(400, f"block must be one of {sorted(BLOCKS)}")
    device = await db.get(InventoryDevice, device_id)
    if not device:
        raise HTTPException(404, "Device not found")
    context = await _device_context(db, device_id) if block in {"rack", "network"} else {}
    return {"block": block, "markdown": render_block(block, device, **context)}


@router.get("/export")
async def export_documents(
    db: AsyncSession = Depends(get_db),
    _: str = Depends(get_current_user),
) -> Response:
    """Every document as a zip of `.md` files mirroring the tree.

    Declared above `/{document_id}` so "export" is not read as an id.
    """
    docs = (await db.execute(select(Document))).scalars().all()
    blocks = await live_blocks_for(db, docs)
    archive = build_zip(
        [
            ExportDoc(
                id=doc.id,
                kind=doc.kind,
                title=doc.title,
                slug=doc.slug,
                parent_id=doc.parent_id,
                body=expand(doc.body or "", blocks.get(doc.id, {})),
            )
            for doc in docs
        ]
    )
    filename = f"homelable-documentation-{_now():%Y%m%d}.zip"
    return Response(
        content=archive,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )


@router.get("/{document_id}", response_model=DocumentResponse)
async def get_document(
    document_id: str,
    db: AsyncSession = Depends(get_db),
    auth: AuthContext = Depends(get_auth_context),
) -> DocumentResponse:
    doc = await db.get(Document, document_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    payload = await _response(db, doc)
    if auth.auth_method == "mcp":
        # It goes on from its own last change, so a second edit does not drop the first.
        mine = await doc_proposals.current(db, doc)
        if mine is not None:
            payload.title, payload.body = mine.title, mine.body
    return payload


@router.get("/{document_id}/revisions", response_model=list[RevisionSummary])
async def list_revisions(
    document_id: str,
    db: AsyncSession = Depends(get_db),
    _: str = Depends(get_current_user),
) -> list[RevisionSummary]:
    doc = await db.get(Document, document_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    revisions = (
        await db.execute(
            select(DocumentRevision)
            .where(DocumentRevision.document_id == document_id)
            .order_by(DocumentRevision.saved_at.desc(), DocumentRevision.id.desc())
        )
    ).scalars().all()
    return [
        RevisionSummary(
            id=r.id,
            document_id=r.document_id,
            title=r.title,
            reason=r.reason,
            note=r.note,
            saved_at=r.saved_at,
            size=len(r.body or ""),
        )
        for r in revisions
    ]


@router.get("/{document_id}/backlinks", response_model=list[BacklinkHit])
async def list_backlinks(
    document_id: str,
    db: AsyncSession = Depends(get_db),
    _: str = Depends(get_current_user),
) -> list[BacklinkHit]:
    """The documents whose body links here (the client holds no bodies)."""
    doc = await db.get(Document, document_id)
    if not doc:
        raise HTTPException(404, "Document not found")

    # Every document is a possible target (`[[VLAN plan]]` resolves by title).
    docs = list(
        (
            await db.execute(select(Document).order_by(Document.sort_order, Document.title))
        ).scalars().all()
    )
    devices = (
        list((await db.execute(select(InventoryDevice))).scalars().all())
        if doc_backlinks.has_device_link(docs)
        else []
    )

    titles = {d.id: d for d in docs}
    return [
        BacklinkHit(
            doc_id=hit.doc_id,
            title=titles[hit.doc_id].title,
            kind=titles[hit.doc_id].kind,
            device_id=titles[hit.doc_id].device_id,
            label=hit.label,
            context=hit.context,
            count=hit.count,
        )
        for hit in doc_backlinks.backlinks_for(document_id, docs, devices)
        if hit.doc_id in titles
    ]


@router.get("/revisions/{revision_id}", response_model=RevisionResponse)
async def get_revision(
    revision_id: str,
    db: AsyncSession = Depends(get_db),
    _: str = Depends(get_current_user),
) -> RevisionResponse:
    revision = await db.get(DocumentRevision, revision_id)
    if not revision:
        raise HTTPException(404, "Revision not found")
    return RevisionResponse(
        id=revision.id,
        document_id=revision.document_id,
        title=revision.title,
        reason=revision.reason,
        note=revision.note,
        saved_at=revision.saved_at,
        size=len(revision.body or ""),
        body=revision.body or "",
    )




@router.post("", response_model=DocumentResponse, status_code=201)
async def create_document(
    body: DocumentCreate,
    db: AsyncSession = Depends(get_db),
    auth: AuthContext = Depends(get_auth_context),
) -> DocumentResponse:
    links = [body.device_id, body.node_id, body.design_id]
    if sum(1 for link in links if link) > 1:
        raise HTTPException(400, "A document describes at most one device, node or design")
    if body.kind in TREE_KINDS and any(links):
        raise HTTPException(400, "A page or folder cannot also describe a device, node or design")
    if body.kind not in TREE_KINDS and not any(links):
        raise HTTPException(400, f"A '{body.kind}' document must name what it describes")
    if body.parent_id and body.kind not in TREE_KINDS:
        raise HTTPException(400, "Only pages and folders live in the Library tree")

    for link, model, what in (
        (body.device_id, InventoryDevice, "Device"),
        (body.node_id, Node, "Node"),
        (body.design_id, Design, "Design"),
    ):
        if link and not await db.get(model, link):
            raise HTTPException(404, f"{what} not found")
    if body.parent_id and not await db.get(Document, body.parent_id):
        raise HTTPException(404, "Parent folder not found")

    for column, value in (
        (Document.device_id, body.device_id),
        (Document.node_id, body.node_id),
        (Document.design_id, body.design_id),
    ):
        if value and (await db.execute(select(Document).where(column == value))).scalars().first():
            raise HTTPException(409, "That already has a document")

    parent_id = await _home_for(db, body)
    doc = Document(
        kind=body.kind,
        title=body.title,
        slug=await unique_slug(db, body.title, parent_id=parent_id),
        icon=body.icon,
        parent_id=parent_id,
        device_id=body.device_id,
        node_id=body.node_id,
        design_id=body.design_id,
    )
    if body.body is not None:
        doc_proposals.ask_about_secrets(doc, body.body, answer=body.secrets, by=auth.auth_method)
        doc.template_id = body.template_id
        _apply_body(doc, body.body)
    else:
        await _scaffold_body(db, doc, body.template_id)

    db.add(doc)
    await db.flush()
    await doc_search.index_document(db, doc)
    await db.commit()
    await db.refresh(doc)
    return await _response(db, doc)


@router.post("/for-service", response_model=DocumentResponse)
async def open_service_page(
    body: ServicePageRequest,
    db: AsyncSession = Depends(get_db),
    _: str = Depends(get_current_user),
) -> DocumentResponse:
    """The page of one service, written now if it has none. It is filed under Services."""
    device = await db.get(InventoryDevice, body.device_id)
    if not device:
        raise HTTPException(404, "Device not found")
    services = [dict(s) if isinstance(s, dict) else s for s in device.services or []]
    asked = _service_identity_key(body.model_dump())
    service = next((s for s in services if isinstance(s, dict) and _service_identity_key(s) == asked), None)
    if service is None:
        raise HTTPException(404, "That service is no longer on this device")
    existing = await db.get(Document, service["doc_id"]) if service.get("doc_id") else None
    if existing is not None:
        return await _response(db, existing)

    folder = await folder_named(db, SERVICES_FOLDER)
    title = service.get("service_name") or "Service"
    doc = Document(
        kind="page",
        title=title,
        slug=await unique_slug(db, title, parent_id=folder.id),
        parent_id=folder.id,
        template_id=TEMPLATE_SERVICE,
        facts_snapshot={**service, "_device": device_name(device), "_ip": device.ip},
    )
    _apply_body(doc, render_service_document(service, created=_now().date().isoformat()))
    db.add(doc)
    await db.flush()
    service["doc_id"] = doc.id
    device.services = services
    await doc_search.index_document(db, doc)
    await db.commit()
    await db.refresh(doc)
    return await _response(db, doc)


@router.patch("/{document_id}", response_model=DocumentResponse)
async def update_document(
    document_id: str,
    body: DocumentUpdate,
    db: AsyncSession = Depends(get_db),
    auth: AuthContext = Depends(get_auth_context),
) -> DocumentResponse:
    doc = await db.get(Document, document_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    sent = body.model_dump(exclude_unset=True)
    if auth.auth_method == "mcp" and doc.is_guide and (sent.get("body") is not None or sent.get("title")):
        # Visitors read this page, so an AI tool's words wait for the owner.
        text = sent["body"] if sent.get("body") is not None else doc.body or ""
        doc_proposals.ask_about_secrets(doc, text, answer=None, by="mcp")
        await doc_proposals.propose(db, doc, title=sent.get("title"), body=text, note=sent.get("revision_note"))
        await db.commit()
        await db.refresh(doc)
        return await _response(db, doc)

    if "parent_id" in sent:
        parent_id = sent["parent_id"]
        if doc.kind not in TREE_KINDS:
            raise HTTPException(400, "Only pages and folders live in the Library tree")
        if parent_id:
            parent = await db.get(Document, parent_id)
            if not parent:
                raise HTTPException(404, "Parent folder not found")
            if parent.kind != "folder":
                raise HTTPException(400, "A document can only be filed under a folder")
            if await is_ancestor(db, document_id, parent_id):
                raise HTTPException(400, "A folder cannot be moved inside itself")
        doc.parent_id = parent_id
        doc.slug = await unique_slug(db, doc.title, parent_id=parent_id, exclude_id=doc.id)

    if "body" in sent and sent["body"] is not None and sent["body"] != doc.body:
        doc_proposals.ask_about_secrets(doc, sent["body"], answer=sent.get("secrets"), by=auth.auth_method)
        await _record_revision(db, doc, sent.get("revision_reason") or "edit", sent.get("revision_note"))
        _apply_body(doc, sent["body"])
        doc.edited_at = _now()
        # An explicit title in the same request still wins: it is applied below.
        await _adopt_frontmatter_title(db, doc)

    if sent.get("title") and doc.device_id and is_live(doc.body) and sent["title"] != doc.title:
        raise HTTPException(400, "This page is named after its device — rename the device instead")
    if sent.get("title") and is_service_page(doc.body) and sent["title"] != doc.title:
        raise HTTPException(400, "This page is named after its service — rename the service instead")
    if "title" in sent and sent["title"]:
        doc.title = sent["title"]
        doc.slug = await unique_slug(db, doc.title, parent_id=doc.parent_id, exclude_id=doc.id)
    if "icon" in sent:
        doc.icon = sent["icon"]
    if "sort_order" in sent and sent["sort_order"] is not None:
        doc.sort_order = sent["sort_order"]
    if "starred" in sent and sent["starred"] is not None:
        doc.starred = sent["starred"]
    if "is_homepage" in sent and sent["is_homepage"] is not None:
        if sent["is_homepage"] and doc.kind != "page":
            raise HTTPException(400, "Only a page can be the homepage")
        if sent["is_homepage"] and not doc.is_homepage:
            # Flushed first: the unique index refuses two homepages even briefly.
            await db.execute(
                update(Document).where(Document.is_homepage.is_(True)).values(is_homepage=False)
            )
            await db.flush()
        doc.is_homepage = sent["is_homepage"]
    if sent.get("reviewed"):
        doc.reviewed_at = _now()
    if sent.get("resync_facts") and doc.device_id:
        device = await db.get(InventoryDevice, doc.device_id)
        if device is not None:
            context = await _device_context(db, doc.device_id)
            # The baseline moves too, so the next merge has a truthful ancestor.
            doc.baseline_body = render_device_document(device, **context)
            doc.facts_snapshot = facts_snapshot(device)
            doc.facts_synced_at = _now()

    await db.flush()
    await doc_search.index_document(db, doc)
    await db.commit()
    await db.refresh(doc)
    return await _response(db, doc)


async def _make_live(db: AsyncSession, doc: Document, device: InventoryDevice) -> None:
    """Swap a page's copied facts for live ones. The page as it was goes to history."""
    _, generated = await _generated_body(db, device)
    body = make_live(
        doc.body or "", baseline=doc.baseline_body, generated=generated, title=doc.title, notes=device.notes
    )
    await _record_revision(db, doc, "sync")
    _apply_body(doc, body)
    if doc.title != device_name(device):
        doc.title = device_name(device)
        doc.slug = await unique_slug(db, doc.title, parent_id=doc.parent_id, exclude_id=doc.id)
    doc.baseline_body = None
    doc.facts_snapshot = facts_snapshot(device)
    doc.facts_synced_at = _now()
    await db.flush()
    await doc_search.index_document(db, doc)


@router.post("/make-live", response_model=MakeLiveResponse)
async def make_all_live(
    db: AsyncSession = Depends(get_db),
    _: str = Depends(get_current_user),
) -> MakeLiveResponse:
    """Convert every device page that still holds a copy of its device's facts."""
    rows = (
        await db.execute(
            select(Document, InventoryDevice).join(InventoryDevice, Document.device_id == InventoryDevice.id)
        )
    ).tuples().all()
    pending = [(doc, device) for doc, device in rows if not is_live(doc.body)]
    for doc, device in pending:
        await _make_live(db, doc, device)
    await db.commit()
    return MakeLiveResponse(converted=len(pending))


@router.post("/{document_id}/make-live", response_model=DocumentResponse)
async def make_document_live(
    document_id: str,
    db: AsyncSession = Depends(get_db),
    auth: AuthContext = Depends(get_auth_context),
) -> DocumentResponse:
    doc = await db.get(Document, document_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    doc_proposals.owner_only_if_public(doc, auth.auth_method)
    device = await db.get(InventoryDevice, doc.device_id) if doc.device_id else None
    if device is None:
        raise HTTPException(400, "This document has no device to read facts from")
    if not is_live(doc.body):
        await _make_live(db, doc, device)
        await db.commit()
        await db.refresh(doc)
    return await _response(db, doc)


@router.post("/{document_id}/revisions/{revision_id}/restore", response_model=DocumentResponse)
async def restore_revision(
    document_id: str,
    revision_id: str,
    body: SecretsRequest | None = None,
    db: AsyncSession = Depends(get_db),
    auth: AuthContext = Depends(get_auth_context),
) -> DocumentResponse:
    doc = await db.get(Document, document_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    revision = await db.get(DocumentRevision, revision_id)
    if not revision or revision.document_id != document_id:
        raise HTTPException(404, "Revision not found")
    if doc.is_guide:
        # An old version was private when it was written; now it would be read by visitors.
        text = collapse(revision.body or "")
        answer = body.secrets if body else None
        doc_proposals.ask_about_secrets(doc, text, answer=answer, by=auth.auth_method)
        if auth.auth_method == "mcp":
            await doc_proposals.propose(db, doc, title=None, body=text, note="Goes back to an earlier version")
            await db.commit()
            await db.refresh(doc)
            return await _response(db, doc)
    # The body being replaced becomes history too, so a restore is undoable.
    await _record_revision(db, doc, "restore")
    _apply_body(doc, revision.body or "")
    # A restored body brings its own title back with it.
    await _adopt_frontmatter_title(db, doc)
    await db.flush()
    await doc_search.index_document(db, doc)
    await db.commit()
    await db.refresh(doc)
    return await _response(db, doc)


@router.post("/{document_id}/regenerate", response_model=DocumentResponse)
async def regenerate_document(
    document_id: str,
    db: AsyncSession = Depends(get_db),
    auth: AuthContext = Depends(get_auth_context),
) -> DocumentResponse:
    """Re-scaffold the body from the database; the old body goes to history first."""
    doc = await db.get(Document, document_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    doc_proposals.owner_only_if_public(doc, auth.auth_method)
    if doc.kind == "folder":
        raise HTTPException(400, "A folder has no body to regenerate")
    if doc.device_id and not await db.get(InventoryDevice, doc.device_id):
        raise HTTPException(404, "Device not found")

    await _record_revision(db, doc, "regenerate")
    await _scaffold_body(db, doc, doc.template_id)
    doc.edited_at = None
    await db.flush()
    await doc_search.index_document(db, doc)
    await db.commit()
    await db.refresh(doc)
    return await _response(db, doc)


@router.post("/{document_id}/update-preview", response_model=UpdatePreviewResponse)
async def preview_device_update(
    document_id: str,
    body: UpdatePreviewRequest,
    db: AsyncSession = Depends(get_db),
    _: str = Depends(get_current_user),
) -> UpdatePreviewResponse:
    """Preview an update-from-device (read-only): automatic changes, conflicts, and the merged body."""
    doc = await db.get(Document, document_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    if doc.kind == "folder":
        raise HTTPException(400, "A folder has no body to update from a device")
    device = await db.get(InventoryDevice, doc.device_id) if doc.device_id else None
    if device is None:
        raise HTTPException(400, "This document has no device to update from")
    if is_live(doc.body):
        raise HTTPException(400, "This page already shows the device's live facts")
    context, generated = await _generated_body(db, device)
    result = await _reconcile_document(
        doc, body.resolutions, generated=generated, snapshot=_sync_snapshot(doc)
    )
    return _preview_payload(doc, result, _live_binding(device, context, generated))


@router.post("/{document_id}/update-from-device", response_model=DocumentResponse)
async def apply_device_update(
    document_id: str,
    body: UpdateApplyRequest,
    db: AsyncSession = Depends(get_db),
    auth: AuthContext = Depends(get_auth_context),
) -> DocumentResponse:
    """Apply a reviewed preview, recomputed with the given resolutions.

    409 when anything moved since the preview (the id no longer matches) or a
    conflict is unresolved. The baseline becomes the freshly generated body, so
    a value the user kept surfaces again on the next device change.
    """
    doc = await db.get(Document, document_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    doc_proposals.owner_only_if_public(doc, auth.auth_method)
    if doc.kind == "folder":
        raise HTTPException(400, "A folder has no body to update from a device")
    device = await db.get(InventoryDevice, doc.device_id) if doc.device_id else None
    if device is None:
        raise HTTPException(400, "This document has no device to update from")
    if is_live(doc.body):
        raise HTTPException(400, "This page already shows the device's live facts")

    context, generated = await _generated_body(db, device)
    expected = preview_id(
        doc.updated_at.isoformat(),
        _sync_snapshot(doc),
        doc.body or "",
        baseline_body=doc.baseline_body,
        live=_live_binding(device, context, generated),
    )
    if body.preview_id != expected:
        raise HTTPException(
            409,
            "The document or device changed while the preview was open — review it again",
        )

    result = await _reconcile_document(
        doc, body.resolutions, generated=generated, snapshot=_sync_snapshot(doc)
    )
    if result.unresolved:
        raise HTTPException(
            400,
            f"Resolve every conflict first: {', '.join(c.name for c in result.unresolved)}",
        )

    # No change and no decision: an acknowledgement, recorded without a revision.
    if body.resolutions or result.proposed_body != (doc.body or ""):
        await _record_revision(db, doc, "sync")
        _apply_body(doc, result.proposed_body)
    doc.baseline_body = generated
    doc.facts_snapshot = facts_snapshot(device)
    doc.facts_synced_at = _now()
    await _adopt_frontmatter_title(db, doc)
    await db.flush()
    await doc_search.index_document(db, doc)
    await db.commit()
    await db.refresh(doc)
    return await _response(db, doc)


@router.post("/scaffold", response_model=ScaffoldResponse)
async def scaffold_documents(
    body: ScaffoldRequest,
    db: AsyncSession = Depends(get_db),
    _: str = Depends(get_current_user),
) -> ScaffoldResponse:
    """Create the missing device documents, with any `notes` appended under `## Notes` (column untouched)."""
    query = select(InventoryDevice).where(InventoryDevice.status != "hidden")
    if body.device_ids:
        query = query.where(InventoryDevice.id.in_(body.device_ids))
    devices = (await db.execute(query.order_by(InventoryDevice.discovered_at))).scalars().all()
    existing = {
        doc_id
        for doc_id in (
            await db.execute(select(Document.device_id).where(Document.device_id.is_not(None)))
        ).scalars().all()
    }

    created: list[Document] = []
    skipped = 0
    for device in devices:
        if device.id in existing:
            skipped += 1
            continue
        if body.only_with_notes and not (device.notes or "").strip():
            skipped += 1
            continue
        generated = render_live_document(device, created=_now().date().isoformat())
        doc = Document(
            kind="device",
            title=device.label or device.friendly_name or device.hostname or device.ip or "device",
            slug="",
            device_id=device.id,
            template_id=TEMPLATE_DEVICE,
            facts_snapshot=facts_snapshot(device),
            facts_synced_at=_now(),
        )
        doc.slug = await unique_slug(db, doc.title, parent_id=None)
        _apply_body(doc, generated)
        db.add(doc)
        await db.flush()
        db.add(
            DocumentRevision(
                document_id=doc.id,
                title=doc.title,
                body=doc.body,
                reason="migrate" if (device.notes or "").strip() else "scaffold",
            )
        )
        await doc_search.index_document(db, doc)
        created.append(doc)

    await db.commit()
    for doc in created:
        await db.refresh(doc)
    return ScaffoldResponse(created=[_summary(d, False) for d in created], skipped=skipped)


@router.delete("/{document_id}", status_code=204)
async def delete_document(
    document_id: str,
    db: AsyncSession = Depends(get_db),
    auth: AuthContext = Depends(get_auth_context),
) -> None:
    """Move a page, and what is filed under it, to the Trash."""
    doc = await db.get(Document, document_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    await doc_trash.discard(db, doc, by="ai" if auth.auth_method == "mcp" else "you")
    await db.commit()
