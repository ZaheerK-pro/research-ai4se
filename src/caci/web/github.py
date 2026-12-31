"""Bounded, read-only download of public GitHub repository source archives."""

from __future__ import annotations

import io
import json
import re
import stat
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from caci.ingestion.file_filter import (
    EXCLUDED_DIRECTORIES,
    MAX_FILE_SIZE_BYTES,
)
from caci.ingestion.language_detector import is_source_file
from caci.setup_guide.inventory import (
    MAX_SETUP_BYTES,
    MAX_SETUP_FILES,
    is_setup_asset,
)

MAX_ARCHIVE_BYTES = 20 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 10_000
MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_SOURCE_FILES = 500
MAX_SOURCE_BYTES = 40 * 1024 * 1024
MAX_REPOSITORY_SIZE_KB = 100_000
REQUEST_TIMEOUT_SECONDS = 20
ALLOWED_GITHUB_HOSTS = frozenset({"api.github.com", "codeload.github.com"})
REPOSITORY_PATH = re.compile(r"^/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)(?:\.git)?/?$")


class GitHubRepositoryError(Exception):
    """A safe, user-facing error while obtaining a public repository."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class GitHubRepository:
    owner: str
    name: str
    full_name: str
    url: str
    default_branch: str
    description: str | None
    downloaded_files: int
    skipped_large_files: int
    skipped_file_limit: int
    is_private: bool = False


class _GitHubRedirectHandler(HTTPRedirectHandler):
    """Only follow HTTPS redirects that remain on GitHub's archive/API hosts."""

    def redirect_request(self, request, response, code, message, headers, new_url):
        destination = urlsplit(new_url)
        if destination.scheme != "https" or destination.hostname not in ALLOWED_GITHUB_HOSTS:
            raise HTTPError(
                new_url,
                code,
                "GitHub redirected to an untrusted host.",
                headers,
                response,
            )
        redirected = super().redirect_request(request, response, code, message, headers, new_url)
        if redirected is not None and destination.hostname != "api.github.com":
            redirected.remove_header("Authorization")
            redirected.remove_header("authorization")
        return redirected


def parse_public_github_url(repository_url: str) -> tuple[str, str]:
    """Validate and normalize an HTTPS URL for a public github.com repository."""
    try:
        parsed = urlsplit(repository_url.strip())
        port = parsed.port
    except ValueError as error:
        raise GitHubRepositoryError("Enter a valid HTTPS GitHub repository URL.") from error

    match = REPOSITORY_PATH.fullmatch(parsed.path)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "github.com"
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
        or parsed.query
        or parsed.fragment
        or match is None
    ):
        raise GitHubRepositoryError(
            "Use a public repository URL like https://github.com/owner/repository."
        )

    owner, name = match.groups()
    if owner in {".", ".."} or name in {".", ".."}:
        raise GitHubRepositoryError("The GitHub repository URL is invalid.")
    if name.endswith(".git"):
        name = name[:-4]
    return owner, name


def fetch_public_repository(
    repository_url: str,
    destination: Path,
    access_token: str | None = None,
) -> GitHubRepository:
    """Fetch a bounded repository snapshot, optionally using an installation token."""
    owner, name = parse_public_github_url(repository_url)
    repository_url = f"https://github.com/{owner}/{name}"
    opener = build_opener(_GitHubRedirectHandler())

    metadata = _fetch_json(
        opener,
        f"https://api.github.com/repos/{quote(owner)}/{quote(name)}",
        access_token,
    )
    default_branch = metadata.get("default_branch")
    if not isinstance(default_branch, str) or not default_branch:
        raise GitHubRepositoryError("GitHub did not provide a default branch.", 502)
    if any(part in {"", ".", ".."} for part in default_branch.split("/")) or "\\" in default_branch:
        raise GitHubRepositoryError("The repository has an invalid default branch.", 502)

    repository_size = metadata.get("size")
    if isinstance(repository_size, int) and repository_size > MAX_REPOSITORY_SIZE_KB:
        raise GitHubRepositoryError(
            f"Repository exceeds the {MAX_REPOSITORY_SIZE_KB // 1000} MB analysis limit.",
            413,
        )

    if access_token:
        archive_url = (
            f"https://api.github.com/repos/{quote(owner)}/{quote(name)}/zipball/"
            f"{quote(default_branch, safe='/')}"
        )
    else:
        archive_url = (
            f"https://codeload.github.com/{quote(owner)}/{quote(name)}/zip/refs/heads/"
            f"{quote(default_branch, safe='/')}"
        )
    archive_bytes = _read_url(opener, archive_url, MAX_ARCHIVE_BYTES, access_token)

    try:
        downloaded_files, skipped_large_files, skipped_file_limit = _extract_source_files(
            archive_bytes,
            destination,
        )
    except (zipfile.BadZipFile, RuntimeError, OSError) as error:
        raise GitHubRepositoryError("GitHub returned an unreadable source archive.", 502) from error

    full_name = metadata.get("full_name")
    description = metadata.get("description")
    return GitHubRepository(
        owner=owner,
        name=name,
        full_name=full_name if isinstance(full_name, str) else f"{owner}/{name}",
        url=repository_url,
        default_branch=default_branch,
        description=description if isinstance(description, str) else None,
        downloaded_files=downloaded_files,
        skipped_large_files=skipped_large_files,
        skipped_file_limit=skipped_file_limit,
        is_private=metadata.get("private") is True,
    )


def _fetch_json(opener, url: str, access_token: str | None = None) -> dict[str, object]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "CACI-Repository-Analyzer",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    request = Request(
        url,
        headers=headers,
    )
    try:
        body = _read_response(opener, request, 1024 * 1024)
    except HTTPError as error:
        if error.code == 404:
            raise GitHubRepositoryError(
                "Repository not found or not publicly accessible.", 404
            ) from error
        if access_token and error.code == 403:
            raise GitHubRepositoryError(
                "The GitHub App does not have permission to access this repository.",
                403,
            ) from error
        if error.code in {403, 429}:
            raise GitHubRepositoryError(
                "GitHub rate limit reached. Try again later.", 429
            ) from error
        raise GitHubRepositoryError("GitHub could not provide repository metadata.", 502) from error
    except URLError as error:
        if isinstance(error.reason, TimeoutError):
            raise GitHubRepositoryError("GitHub request timed out.", 504) from error
        raise GitHubRepositoryError("Could not connect to GitHub.", 502) from error

    try:
        metadata = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise GitHubRepositoryError("GitHub returned invalid repository metadata.", 502) from error
    if not isinstance(metadata, dict):
        raise GitHubRepositoryError("GitHub returned invalid repository metadata.", 502)
    return metadata


def _read_url(
    opener,
    url: str,
    maximum_bytes: int,
    access_token: str | None = None,
) -> bytes:
    headers = {"User-Agent": "CACI-Repository-Analyzer"}
    if access_token:
        headers.update(
            {
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {access_token}",
                "X-GitHub-Api-Version": "2022-11-28",
            }
        )
    request = Request(url, headers=headers)
    try:
        return _read_response(opener, request, maximum_bytes)
    except HTTPError as error:
        if error.code == 404:
            raise GitHubRepositoryError(
                "Could not download the repository's default branch.", 404
            ) from error
        if access_token and error.code == 403:
            raise GitHubRepositoryError(
                "The GitHub App does not have permission to download this repository.",
                403,
            ) from error
        if error.code in {403, 429}:
            raise GitHubRepositoryError(
                "GitHub rate limit reached. Try again later.", 429
            ) from error
        raise GitHubRepositoryError("GitHub could not provide the source archive.", 502) from error
    except URLError as error:
        if isinstance(error.reason, TimeoutError):
            raise GitHubRepositoryError("GitHub request timed out.", 504) from error
        raise GitHubRepositoryError("Could not connect to GitHub.", 502) from error


def _read_response(opener, request: Request, maximum_bytes: int) -> bytes:
    with opener.open(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        content_length = response.headers.get("Content-Length")
        if content_length is not None:
            try:
                declared_length = int(content_length)
            except ValueError as error:
                raise GitHubRepositoryError(
                    "GitHub returned an invalid response size.", 502
                ) from error
            if declared_length < 0:
                raise GitHubRepositoryError("GitHub returned an invalid response size.", 502)
            if declared_length > maximum_bytes:
                raise GitHubRepositoryError(
                    "GitHub response exceeds the download size limit.",
                    413,
                )

        data = response.read(maximum_bytes + 1)
        if len(data) > maximum_bytes:
            raise GitHubRepositoryError("GitHub response exceeds the download size limit.", 413)
        return data


def _extract_source_files(archive_bytes: bytes, destination: Path) -> tuple[int, int, int]:
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_ARCHIVE_ENTRIES:
            raise GitHubRepositoryError("Repository archive contains too many entries.", 413)
        if sum(entry.file_size for entry in entries) > MAX_UNCOMPRESSED_BYTES:
            raise GitHubRepositoryError("Repository archive expands beyond the size limit.", 413)

        roots = {
            entry.filename.split("/", 1)[0]
            for entry in entries
            if entry.filename and not entry.is_dir()
        }
        if len(roots) != 1:
            raise GitHubRepositoryError("GitHub returned an invalid repository archive.", 502)
        archive_root = next(iter(roots))

        candidates: list[tuple[zipfile.ZipInfo, PurePosixPath]] = []
        setup_candidates: list[tuple[zipfile.ZipInfo, PurePosixPath]] = []
        seen_paths: set[str] = set()
        for entry in entries:
            filename = entry.filename
            parts = filename.rstrip("/").split("/")
            if (
                not filename
                or filename.startswith("/")
                or "\\" in filename
                or "\x00" in filename
                or any(part in {".", ".."} for part in parts)
            ):
                raise GitHubRepositoryError("Repository archive contains an unsafe path.", 400)
            if entry.is_dir() or parts[0] != archive_root:
                continue

            relative_parts = parts[1:]
            if not relative_parts:
                continue
            relative_path = PurePosixPath(*relative_parts)
            normalized = relative_path.as_posix()
            source_candidate = not (
                any(part.startswith(".") for part in relative_parts[:-1])
                or any(part in EXCLUDED_DIRECTORIES for part in relative_parts[:-1])
                or not is_source_file(Path(relative_parts[-1]))
            )
            setup_candidate = is_setup_asset(normalized) and not any(
                part in EXCLUDED_DIRECTORIES for part in relative_parts[:-1]
            )
            if not source_candidate and not setup_candidate:
                continue

            mode = entry.external_attr >> 16
            if stat.S_ISLNK(mode):
                continue
            if normalized in seen_paths:
                raise GitHubRepositoryError("Repository archive contains duplicate paths.", 400)
            seen_paths.add(normalized)
            if source_candidate:
                candidates.append((entry, relative_path))
            elif setup_candidate:
                setup_candidates.append((entry, relative_path))

        candidates.sort(key=lambda item: item[1].as_posix())
        skipped_file_limit = max(0, len(candidates) - MAX_SOURCE_FILES)
        candidates = candidates[:MAX_SOURCE_FILES]
        setup_candidates.sort(key=lambda item: item[1].as_posix())
        setup_candidates = setup_candidates[:MAX_SETUP_FILES]

        downloaded_files = 0
        skipped_large_files = 0
        total_source_bytes = 0
        total_setup_bytes = 0
        destination.mkdir(parents=True, exist_ok=True)
        root = destination.resolve()

        for entry, relative_path in candidates + setup_candidates:
            is_source = (entry, relative_path) in candidates
            total_bytes = total_source_bytes if is_source else total_setup_bytes
            byte_limit = MAX_SOURCE_BYTES if is_source else MAX_SETUP_BYTES
            if entry.file_size > MAX_FILE_SIZE_BYTES:
                if is_source:
                    skipped_large_files += 1
                continue
            if total_bytes + entry.file_size > byte_limit:
                if is_source:
                    skipped_large_files += 1
                continue

            output_path = (root / Path(*relative_path.parts)).resolve()
            if not output_path.is_relative_to(root):
                raise GitHubRepositoryError("Repository archive contains an unsafe path.", 400)

            with archive.open(entry) as source:
                source_bytes = source.read(MAX_FILE_SIZE_BYTES + 1)
            if len(source_bytes) > MAX_FILE_SIZE_BYTES:
                if is_source:
                    skipped_large_files += 1
                continue

            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_bytes(source_bytes)
            if is_source:
                total_source_bytes += len(source_bytes)
                downloaded_files += 1
            else:
                total_setup_bytes += len(source_bytes)

    return downloaded_files, skipped_large_files, skipped_file_limit
