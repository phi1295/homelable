"""The directory page (open to the network) and the refresh behind it (signed in)."""

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import settings
from app.db.database import get_db
from app.db.models import InventoryDevice
from app.services import directory, host_services

router = APIRouter()


@router.get("", response_class=HTMLResponse)
async def directory_page(db: AsyncSession = Depends(get_db)) -> HTMLResponse:
    """Every site and service with its link. No sign-in: names and links only."""
    if not settings.directory_enabled:
        raise HTTPException(404, "The directory is turned off")
    devices = (await db.execute(select(InventoryDevice))).scalars().all()
    page, policy = directory.render(directory.entries(devices))
    return HTMLResponse(
        page,
        headers={
            "Content-Security-Policy": policy,
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        },
    )


@router.post("/refresh")
async def refresh_host_services(_: str = Depends(get_current_user)) -> dict[str, int | bool | str | None]:
    """Ask this machine what runs on it now."""
    if not host_services.installed():
        return {"available": False, "changed": 0, "error": None}
    try:
        return {"available": True, "changed": await host_services.refresh(), "error": None}
    except host_services.HelperUnavailable as exc:
        return {"available": True, "changed": 0, "error": str(exc)}
