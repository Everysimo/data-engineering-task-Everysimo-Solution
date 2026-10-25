from typing import Any

from fastapi import APIRouter, Body, HTTPException, status
from fastapi.responses import RedirectResponse

from converter.core.service import InvalidHierarchyError, parse_csv_to_json_tree

router = APIRouter(tags=["converter"])


@router.get(
    "/",
    include_in_schema=False,
    summary="Redirect to interactive API documentation",
)
def redirect_to_docs() -> RedirectResponse:
    """Redirect web browser visits at / to /docs."""
    return RedirectResponse(url="/docs", status_code=status.HTTP_307_TEMPORARY_REDIRECT)


@router.post(
    "/",
    status_code=status.HTTP_200_OK,
    summary="Convert CSV to JSON hierarchy",
    response_description="Nested JSON hierarchy tree",
)
def convert_csv(
    csv_text: str = Body(
        "",
        media_type="text/csv",
        description="Raw CSV payload with hierarchy levels and item_id.",
    ),
) -> dict[str, Any]:
    """Parse raw CSV input and convert it into a nested JSON tree structure.
    """
    try:
        return parse_csv_to_json_tree(csv_text)
    except InvalidHierarchyError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
