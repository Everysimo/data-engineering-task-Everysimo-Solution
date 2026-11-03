from fastapi import FastAPI

from converter.api.routes.converter import router as converter_router
from converter.api.routes.health import router as health_router

app = FastAPI(
    title="CSV to JSON Hierarchy Converter",
    description=(
        "Converts flat CSV data into a nested hierarchical JSON structure.\n\n"
        "## Usage\n"
        "Send raw CSV content in the request body to `POST /` "
        "with `Content-Type: text/csv`.\n\n"
        "## Endpoints\n"
        "| Method | Path | Description |\n"
        "|--------|------|-------------|\n"
        "| POST | `/` | Converts flat CSV into hierarchical JSON tree |\n"
        "| GET | `/health` | Service health check |"
    ),
    version="1.0.0",
)

app.include_router(converter_router)
app.include_router(health_router)
