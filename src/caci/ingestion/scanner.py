import os
from pathlib import Path

from caci.ingestion.file_filter import (
    should_exclude_directory,
    should_include_file,
)
from caci.ingestion.language_detector import detect_language


def scan_repository(repository_path: str) -> dict:
    """Scan a repository and collect source-file metadata."""
    root = Path(repository_path).expanduser().resolve()

    if not root.exists():
        raise FileNotFoundError(f"Repository does not exist: {root}")

    if not root.is_dir():
        raise NotADirectoryError(f"Expected a directory: {root}")

    files = []
    language_counts = {}

    for current_root, directories, filenames in os.walk(root):
        directories[:] = sorted(
            directory for directory in directories if not should_exclude_directory(directory)
        )

        for filename in sorted(filenames):
            file_path = Path(current_root) / filename

            if not should_include_file(file_path):
                continue

            try:
                relative_path = file_path.relative_to(root)
                size_bytes = file_path.stat().st_size
            except OSError:
                continue

            language = detect_language(file_path)

            files.append(
                {
                    "path": relative_path.as_posix(),
                    "language": language,
                    "size_bytes": size_bytes,
                }
            )

            language_counts[language] = language_counts.get(language, 0) + 1

    return {
        "repository": root.name,
        "repository_path": str(root),
        "total_files": len(files),
        "language_counts": language_counts,
        "files": files,
    }
