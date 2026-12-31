"""GitHub App installation authentication for private repository access."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import jwt

_INSTALLATION_ID_PATTERN = re.compile(r"^[1-9][0-9]{0,19}$")
_MAX_RESPONSE_BYTES = 1024 * 1024
INSTALLATION_COOKIE = "caci_github_installation"
STATE_COOKIE = "caci_github_setup_state"
INSTALLATION_SESSION_SECONDS = 8 * 60 * 60


class GitHubAppError(Exception):
    """A safe, user-facing GitHub App configuration or authorization error."""

    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


def github_app_configured() -> bool:
    """Return whether the GitHub App and signed-session settings are present."""
    app_id = os.environ.get("CACI_GITHUB_APP_ID", "")
    slug = os.environ.get("CACI_GITHUB_APP_SLUG", "")
    private_key = os.environ.get("CACI_GITHUB_APP_PRIVATE_KEY", "")
    session_secret = os.environ.get("CACI_SESSION_SECRET", "")
    return (
        app_id.isdigit()
        and bool(re.fullmatch(r"[A-Za-z0-9-]+", slug))
        and bool(private_key.strip())
        and len(session_secret.encode("utf-8")) >= 32
    )


def _session_secret() -> bytes:
    secret = os.environ.get("CACI_SESSION_SECRET", "").encode("utf-8")
    if len(secret) < 32:
        raise GitHubAppError(
            "GitHub sign-in is not configured. Set CACI_SESSION_SECRET to a random value of at least 32 characters.",
            503,
        )
    return secret


def installation_url(state: str) -> str:
    """Build the GitHub App install page URL, carrying a one-time state value."""
    slug = os.environ.get("CACI_GITHUB_APP_SLUG", "")
    if not re.fullmatch(r"[A-Za-z0-9-]+", slug):
        raise GitHubAppError("GitHub sign-in is not configured.", 503)
    if not github_app_configured():
        raise GitHubAppError("GitHub sign-in is not configured.", 503)
    return f"https://github.com/apps/{slug}/installations/new?state={state}"


def _app_jwt() -> str:
    app_id = os.environ.get("CACI_GITHUB_APP_ID", "")
    private_key = os.environ.get("CACI_GITHUB_APP_PRIVATE_KEY", "").replace("\\n", "\n")
    if not app_id.isdigit() or not private_key.strip():
        raise GitHubAppError("GitHub App credentials are not configured.", 503)
    now = int(time.time())
    try:
        token = jwt.encode(
            {"iat": now - 60, "exp": now + 9 * 60, "iss": app_id},
            private_key,
            algorithm="RS256",
        )
    except (jwt.PyJWTError, TypeError, ValueError) as error:
        raise GitHubAppError("The configured GitHub App credentials are invalid.", 503) from error
    return token.decode("ascii") if isinstance(token, bytes) else token


def create_installation_access_token(
    installation_id: str,
    repositories: tuple[str, ...] | None = None,
) -> str:
    """Create a short-lived token scoped to the requested installation repositories."""
    if not _INSTALLATION_ID_PATTERN.fullmatch(installation_id):
        raise GitHubAppError("GitHub returned an invalid installation identifier.", 400)
    if repositories is not None and (
        not repositories
        or len(repositories) > 500
        or any(not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", name) for name in repositories)
    ):
        raise GitHubAppError("GitHub repository selection is invalid.", 400)
    request = Request(
        f"https://api.github.com/app/installations/{installation_id}/access_tokens",
        data=json.dumps({"repositories": repositories} if repositories else {}).encode("utf-8"),
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {_app_jwt()}",
            "Content-Type": "application/json",
            "User-Agent": "CACI-Repository-Analyzer",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=20) as response:
            body = response.read(_MAX_RESPONSE_BYTES + 1)
    except HTTPError as error:
        if error.code in {401, 403, 404}:
            raise GitHubAppError(
                "The GitHub App installation is unavailable. Reinstall the app or check its repository access.",
                403,
            ) from error
        if error.code == 429:
            raise GitHubAppError("GitHub rate limit reached. Try again later.", 429) from error
        raise GitHubAppError("GitHub could not authorize this installation.", 502) from error
    except URLError as error:
        if isinstance(error.reason, TimeoutError):
            raise GitHubAppError("GitHub request timed out.", 504) from error
        raise GitHubAppError("Could not connect to GitHub.", 502) from error

    if len(body) > _MAX_RESPONSE_BYTES:
        raise GitHubAppError("GitHub returned an invalid installation response.", 502)
    try:
        response_data = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise GitHubAppError("GitHub returned an invalid installation response.", 502) from error
    access_token = response_data.get("token") if isinstance(response_data, dict) else None
    if not isinstance(access_token, str) or not access_token:
        raise GitHubAppError("GitHub did not provide an installation access token.", 502)
    return access_token


def sign_installation_id(installation_id: str) -> str:
    """Sign an installation ID for a tamper-resistant, browser-held session."""
    if not _INSTALLATION_ID_PATTERN.fullmatch(installation_id):
        raise GitHubAppError("GitHub returned an invalid installation identifier.", 400)
    expires_at = int(time.time()) + INSTALLATION_SESSION_SECONDS
    message = f"{installation_id}.{expires_at}"
    signature = hmac.new(_session_secret(), message.encode("ascii"), hashlib.sha256)
    return f"{message}.{_b64url(signature.digest())}"


def verify_installation_cookie(value: str | None) -> str | None:
    """Return a valid installation ID, or None for an absent/tampered cookie."""
    if not value:
        return None
    try:
        installation_id, expiry_text, supplied_signature = value.split(".", maxsplit=2)
        if (
            not _INSTALLATION_ID_PATTERN.fullmatch(installation_id)
            or not expiry_text.isdigit()
            or int(expiry_text) <= int(time.time())
        ):
            return None
        message = f"{installation_id}.{expiry_text}"
        signature = hmac.new(
            _session_secret(),
            message.encode("ascii"),
            hashlib.sha256,
        )
        expected_signature = _b64url(signature.digest())
    except (ValueError, GitHubAppError):
        return None
    return installation_id if hmac.compare_digest(supplied_signature, expected_signature) else None


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")
