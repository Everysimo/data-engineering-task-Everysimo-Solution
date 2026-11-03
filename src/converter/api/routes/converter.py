from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import JSONResponse, RedirectResponse

from converter.core.service import (
    InvalidHierarchyError,
    parse_csv_stream_to_json_tree,
)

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
    openapi_extra={
        "requestBody": {
            "content": {
                "text/csv": {
                    "schema": {
                        "type": "string",
                        "description": "Raw CSV payload with hierarchy levels and item_id.",
                    }
                }
            }
        }
    },
)
async def convert_csv(request: Request) -> JSONResponse:
    """Stream raw CSV input in 128 KB blocks and convert it into a single nested JSON tree."""
    try:
        return JSONResponse(content=await parse_csv_stream_to_json_tree(request.stream()))
    except InvalidHierarchyError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
