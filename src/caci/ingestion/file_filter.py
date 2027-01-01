from pathlib import Path

from caci.ingestion.language_detector import is_source_file

EXCLUDED_DIRECTORIES = {
    ".git",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "__pycache__",
    ".idea",
    ".next",
    "dist",
    "build",
    "coverage",
}

MAX_FILE_SIZE_BYTES = 1_000_000


def should_exclude_directory(directory_name: str) -> bool:
    """Check whether a directory should be excluded."""
    return directory_name in EXCLUDED_DIRECTORIES


def should_include_file(file_path: Path) -> bool:
    """Check whether a file is eligible for ingestion."""
    if not is_source_file(file_path):
        return False

    try:
        if not file_path.is_file():
            return False

        if file_path.stat().st_size > MAX_FILE_SIZE_BYTES:
            return False

    except OSError:
        return False

    return True
