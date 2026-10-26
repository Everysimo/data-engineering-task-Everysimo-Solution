from fastapi import FastAPI

from converter.api.routes import converter, health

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
    docs_url="/docs",
    redoc_url="/redoc",
)

app.include_router(converter.router)
app.include_router(health.router)