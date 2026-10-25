"""CLI entry point to launch the FastAPI server."""

import os

import uvicorn

if __name__ == "__main__":
    port = int(os.getenv("PORT", "8080"))
    host = os.getenv("HOST", "0.0.0.0")
    reload = os.getenv("ENV", "development") == "development"

    uvicorn.run(
        "converter.api.main:app",
        host=host,
        port=port,
        reload=reload,
    )
