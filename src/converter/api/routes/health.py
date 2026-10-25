from fastapi import APIRouter

router = APIRouter(tags=["health"])


@router.get("/health", summary="Health check")
async def healthcheck() -> dict[str, str]:
    """Check service health and confirm server availability."""
    return {"status": "ok"}

