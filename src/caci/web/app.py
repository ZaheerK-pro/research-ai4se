"""FastAPI application for browser-based public GitHub repository analysis."""

from __future__ import annotations

import hmac
import os
import threading
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import FastAPI, Header, HTTPException, Response
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

from caci.web.github import GitHubRepositoryError, fetch_public_repository
from caci.web.report import build_analysis_report

_UI_PATH = Path(__file__).with_name("static") / "index.html"
_FAVICON_PATH = Path(__file__).with_name("static") / "favicon.svg"
_ANALYSIS_SLOTS = threading.BoundedSemaphore(value=2)
_API_KEY = os.environ.get("CACI_API_KEY")


class AnalysisRequest(BaseModel):
    """Bounded input accepted by the analysis endpoint."""

    repository_url: str = Field(min_length=1, max_length=2048)
    depth: int = Field(default=2, ge=0, le=3)


app = FastAPI(
    title="CACI Repository Analyzer",
    description="Read-only structural analysis of public GitHub repositories.",
    version="0.1.0",
)


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def home() -> HTMLResponse:
    """Serve the single-page repository analysis UI."""
    return HTMLResponse(_UI_PATH.read_text(encoding="utf-8"))


@app.get("/favicon.svg", include_in_schema=False)
def favicon() -> FileResponse:
    """Serve the CACI browser icon."""
    return FileResponse(_FAVICON_PATH, media_type="image/svg+xml")


@app.get("/api/health")
def health() -> dict[str, str]:
    """Lightweight health check for local and container deployments."""
    return {"status": "ok"}


@app.post("/api/analyze")
def analyze(
    request: AnalysisRequest,
    response: Response,
    x_api_key: str | None = Header(default=None),
) -> dict[str, object]:
    """Analyze a public GitHub repository and return a bounded JSON report."""
    response.headers["Cache-Control"] = "no-store"
    if _API_KEY and not hmac.compare_digest(x_api_key or "", _API_KEY):
        raise HTTPException(status_code=401, detail="A valid API key is required.")
    if not _ANALYSIS_SLOTS.acquire(blocking=False):
        raise HTTPException(
            status_code=429,
            detail="The analyzer is busy. Please retry in a few moments.",
        )

    try:
        with TemporaryDirectory(prefix="caci-analysis-") as working_directory:
            repository_path = Path(working_directory) / "source"
            repository = fetch_public_repository(request.repository_url, repository_path)
            return build_analysis_report(repository_path, repository, request.depth)
    except GitHubRepositoryError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    except TimeoutError as error:
        raise HTTPException(status_code=504, detail="GitHub request timed out.") from error
    finally:
        _ANALYSIS_SLOTS.release()


def run() -> None:
    """Run the web service for local use."""
    import uvicorn

    uvicorn.run(
        "caci.web.app:app",
        host=os.environ.get("CACI_HOST", "127.0.0.1"),
        port=int(os.environ.get("CACI_PORT", "8000")),
    )
