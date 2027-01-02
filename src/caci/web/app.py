"""FastAPI application for browser-based GitHub repository analysis."""

from __future__ import annotations

import hmac
import os
import secrets
import threading
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import load_dotenv
from fastapi import Cookie, FastAPI, Header, HTTPException, Response
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from caci.web.github import (
    GitHubRepositoryError,
    fetch_public_repository,
    parse_public_github_url,
)
from caci.web.github_app import (
    INSTALLATION_COOKIE,
    INSTALLATION_SESSION_SECONDS,
    STATE_COOKIE,
    GitHubAppError,
    create_installation_access_token,
    github_app_configured,
    installation_url,
    sign_installation_id,
    verify_installation_cookie,
)
from caci.web.report import build_analysis_report

load_dotenv()

_UI_PATH = Path(__file__).with_name("static") / "index.html"
_FAVICON_PATH = Path(__file__).with_name("static") / "favicon.svg"
_ANALYSIS_SLOTS = threading.BoundedSemaphore(value=2)
_API_KEY = os.environ.get("CACI_API_KEY")


class AnalysisRequest(BaseModel):
    """Bounded input accepted by the analysis endpoint."""

    repository_url: str = Field(min_length=1, max_length=2048)
    depth: int = Field(default=2, ge=0, le=3)
    feature_query: str | None = Field(default=None, max_length=120)
    exact_results: bool = True


app = FastAPI(
    title="CACI Repository Analyzer",
    description="Read-only structural analysis of public and authorized private GitHub repositories.",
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


def _secure_cookie() -> bool:
    return os.environ.get("CACI_COOKIE_SECURE", "true").casefold() not in {
        "0",
        "false",
        "no",
    }


@app.get("/auth/github/connect", include_in_schema=False)
def connect_github() -> RedirectResponse:
    """Start a least-privilege GitHub App installation flow."""
    state = secrets.token_urlsafe(32)
    try:
        destination = installation_url(state)
    except GitHubAppError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    response = RedirectResponse(destination, status_code=302)
    response.set_cookie(
        STATE_COOKIE,
        state,
        max_age=600,
        httponly=True,
        secure=_secure_cookie(),
        samesite="lax",
        path="/auth/github/callback",
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/auth/github/callback", include_in_schema=False)
def github_callback(
    installation_id: str | None = None,
    setup_action: str | None = None,
    state: str | None = None,
    caci_github_setup_state: str | None = Cookie(default=None, alias=STATE_COOKIE),
) -> RedirectResponse:
    """Validate the installation callback and establish a signed browser session."""
    if (
        not state
        or not caci_github_setup_state
        or not hmac.compare_digest(
            state,
            caci_github_setup_state,
        )
    ):
        raise HTTPException(status_code=400, detail="GitHub authorization could not be verified.")
    if setup_action == "request":
        response = RedirectResponse("/?github=approval-pending", status_code=303)
    else:
        if setup_action not in {"install", "update"} or not installation_id:
            raise HTTPException(status_code=400, detail="GitHub did not complete app installation.")
        try:
            session = sign_installation_id(installation_id)
        except GitHubAppError as error:
            raise HTTPException(status_code=error.status_code, detail=str(error)) from error
        response = RedirectResponse("/?github=connected", status_code=303)
        response.set_cookie(
            INSTALLATION_COOKIE,
            session,
            max_age=INSTALLATION_SESSION_SECONDS,
            httponly=True,
            secure=_secure_cookie(),
            samesite="lax",
            path="/",
        )
    response.delete_cookie(
        STATE_COOKIE,
        path="/auth/github/callback",
        secure=_secure_cookie(),
        httponly=True,
        samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/auth/github/disconnect", include_in_schema=False)
def disconnect_github() -> RedirectResponse:
    """Clear the browser's GitHub App installation session."""
    response = RedirectResponse("/", status_code=303)
    response.delete_cookie(
        INSTALLATION_COOKIE,
        path="/",
        secure=_secure_cookie(),
        httponly=True,
        samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/api/analyze")
def analyze(
    request: AnalysisRequest,
    response: Response,
    x_api_key: str | None = Header(default=None),
    caci_github_installation: str | None = Cookie(default=None, alias=INSTALLATION_COOKIE),
) -> dict[str, object]:
    """Analyze a public or authorized private repository."""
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
            try:
                repository = fetch_public_repository(request.repository_url, repository_path)
            except GitHubRepositoryError as error:
                if error.status_code != 404:
                    raise
                installation_id = verify_installation_cookie(caci_github_installation)
                if installation_id is None:
                    if github_app_configured():
                        raise HTTPException(
                            status_code=403,
                            detail={
                                "code": "github_auth_required",
                                "message": (
                                    "This repository is private or unavailable publicly. "
                                    "Connect GitHub and grant CACI access to this repository."
                                ),
                            },
                        ) from error
                    raise HTTPException(
                        status_code=503,
                        detail={
                            "code": "github_app_not_configured",
                            "message": (
                                "This repository is private or unavailable publicly. "
                                "Private repository access is not configured for this CACI "
                                "server. Ask its administrator to configure the GitHub App."
                            ),
                        },
                    ) from error

                _, repository_name = parse_public_github_url(request.repository_url)
                access_token = create_installation_access_token(
                    installation_id,
                    repositories=(repository_name,),
                )
                try:
                    repository = fetch_public_repository(
                        request.repository_url,
                        repository_path,
                        access_token=access_token,
                    )
                except GitHubRepositoryError as private_error:
                    if private_error.status_code == 404:
                        raise GitHubRepositoryError(
                            "The connected GitHub App cannot access this repository. "
                            "Update its repository selection and try again.",
                            403,
                        ) from private_error
                    raise
            if request.feature_query and request.feature_query.strip():
                return build_analysis_report(
                    repository_path,
                    repository,
                    request.depth,
                    request.feature_query,
                    request.exact_results,
                )
            if request.exact_results:
                return build_analysis_report(repository_path, repository, request.depth)
            else:
                return build_analysis_report(
                    repository_path,
                    repository,
                    request.depth,
                    exact_results=False,
                )
    except GitHubRepositoryError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    except GitHubAppError as error:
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
