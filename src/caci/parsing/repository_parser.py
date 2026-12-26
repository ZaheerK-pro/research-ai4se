"""Repository-wide parsing workflow and deterministic JSON reporting."""

import json
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from caci.ingestion.scanner import scan_repository
from caci.parsing.models import (
    CallInfo,
    ClassInfo,
    ExportInfo,
    FunctionInfo,
    ImportInfo,
    ParseResult,
    SourceLocation,
)
from caci.parsing.parser import SourceParser


def _location_dict(location: SourceLocation) -> dict[str, str | int]:
    return asdict(location)


def _structure_dict(
    structure: ClassInfo | FunctionInfo | ImportInfo | ExportInfo | CallInfo,
) -> dict[str, object]:
    return asdict(structure)


def _file_result(result: ParseResult) -> dict[str, object]:
    serialized_errors = [
        {
            "kind": error.kind,
            "message": error.message,
            "location": (_location_dict(error.location) if error.location is not None else None),
        }
        for error in result.errors
    ]
    return {
        "file_path": result.file_path,
        "language": result.language,
        "status": result.status,
        "errors": serialized_errors,
        "syntax_errors": [error for error in serialized_errors if error["kind"] == "syntax"],
    }


def parse_repository(
    repository_path: str | Path,
    parser: SourceParser | None = None,
) -> dict[str, object]:
    """Scan once using ingestion, parse supported files, and aggregate results."""
    root = Path(repository_path).expanduser().resolve()
    ingestion_report = scan_repository(str(root))
    source_parser = parser or SourceParser()
    results: list[ParseResult] = []

    for file_metadata in ingestion_report["files"]:
        file_path = root / file_metadata["path"]
        results.append(
            source_parser.parse_file(
                file_path,
                language=file_metadata["language"],
            )
        )

    language_counts: dict[str, dict[str, int]] = {}
    totals: Counter[str] = Counter()
    for result in results:
        language_counts.setdefault(
            result.language,
            {"discovered": 0, "parsed": 0, "failed": 0, "unsupported": 0},
        )
        language_counts[result.language]["discovered"] += 1
        totals[result.status] += 1
        language_counts[result.language][
            "parsed" if result.status == "parsed" else result.status
        ] += 1

    return {
        "repository_path": str(root),
        "total_discovered_files": len(results),
        "total_parsed_files": totals["parsed"],
        "total_failed_files": totals["failed"],
        "total_unsupported_files": totals["unsupported"],
        "language_counts": {
            language: language_counts[language] for language in sorted(language_counts)
        },
        "classes": [_structure_dict(item) for result in results for item in result.classes],
        "functions": [_structure_dict(item) for result in results for item in result.functions],
        "imports": [_structure_dict(item) for result in results for item in result.imports],
        "exports": [_structure_dict(item) for result in results for item in result.exports],
        "calls": [_structure_dict(item) for result in results for item in result.calls],
        "files": [_file_result(result) for result in results],
    }


def write_parsing_report(report: dict[str, object], output_path: str | Path) -> Path:
    """Write a stable, human-readable UTF-8 JSON parsing report."""
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return destination
