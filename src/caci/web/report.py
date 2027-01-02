"""Detailed, bounded reports for browser-based repository analysis."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from caci.analysis.code_practices import analyze_code_practices
from caci.context.context_builder import analyze_repository, context_analysis_to_dict
from caci.parsing.language_registry import LanguageRegistry
from caci.parsing.repository_parser import parse_repository
from caci.setup_guide.exact import exact_setup_guide
from caci.setup_guide.generator import build_setup_guide
from caci.setup_guide.markdown import setup_guide_to_dict, setup_guide_to_markdown
from caci.web.feature_discovery import discover_feature
from caci.web.github import GitHubRepository

MAX_DETAIL_ITEMS = 200
MAX_ERROR_ITEMS = 300
MAX_RELATIONSHIP_ITEMS = 200
MAX_TREE_NODES = 1000
MAX_CONTEXT_ITEMS = 100


def build_analysis_report(
    repository_path: Path,
    repository: GitHubRepository,
    depth: int,
    feature_query: str | None = None,
    exact_results: bool = True,
) -> dict[str, Any]:
    """Run parsing and graph analysis, returning a human-oriented JSON report."""
    repository_path = repository_path.resolve()
    parsed_report = parse_repository(repository_path)
    parsed = _make_paths_relative(parsed_report, repository_path)
    setup_guide = build_setup_guide(
        repository_path,
        parsed_report,
        repository.full_name,
    )
    if exact_results:
        setup_guide = exact_setup_guide(setup_guide)
    context_result = analyze_repository(
        repository_path,
        depth=depth,
        max_context_targets=MAX_CONTEXT_ITEMS,
        parsed_report=parsed_report,
    )
    context = _make_paths_relative(
        context_analysis_to_dict(context_result),
        repository_path,
    )
    improvements = analyze_code_practices(repository_path, parsed_report)
    graph = context["graph"]
    file_nodes = [node for node in graph["nodes"] if node["kind"] == "file"]
    symbol_nodes = [node for node in graph["nodes"] if node["kind"] not in {"file", "module"}]
    tree_nodes = file_nodes + symbol_nodes

    classes = parsed["classes"]
    functions = parsed["functions"]
    imports = parsed["imports"]
    exports = parsed["exports"]
    calls = parsed["calls"]
    files = parsed["files"]
    errors = [
        {
            "file_path": file_result["file_path"],
            "language": file_result["language"],
            **error,
        }
        for file_result in files
        for error in file_result["errors"]
    ]
    function_target_count = sum(
        symbol.kind in {"function", "method", "nested_function"}
        for symbol in context_result.graph.nodes.values()
    )

    report = {
        "schema_version": 1,
        "exact_results": exact_results,
        "generated_at": datetime.now(UTC).isoformat(),
        "repository": {
            "name": repository.full_name,
            "url": repository.url,
            "default_branch": repository.default_branch,
            "description": repository.description,
            "visibility": "private" if repository.is_private else "public",
        },
        "summary": {
            "files_discovered": parsed["total_discovered_files"],
            "files_parsed": parsed["total_parsed_files"],
            "files_failed": parsed["total_failed_files"],
            "files_unsupported": parsed["total_unsupported_files"],
            "classes": len(classes),
            "functions": len(functions),
            "imports": len(imports),
            "exports": len(exports),
            "calls": len(calls),
            "improvement_suggestions": improvements["total"],
            "high_priority_suggestions": improvements["by_priority"]["high"],
            "graph_nodes": context_result.statistics["graph_nodes"],
            "graph_edges": context_result.statistics["graph_edges"],
            "resolved_dependencies": context_result.statistics["resolved_dependencies"],
            "unresolved_relationships": context_result.statistics["unresolved_relationships"],
            "external_relationships": context_result.statistics["external_relationships"],
            "contexts_included": len(context_result.contexts),
            "contexts_omitted": max(0, function_target_count - len(context_result.contexts)),
            "source_files_skipped_large": repository.skipped_large_files,
            "source_files_skipped_limit": repository.skipped_file_limit,
        },
        "languages": parsed["language_counts"],
        "supported_grammars": list(LanguageRegistry().languages),
        "files": files,
        "errors": {
            "total": len(errors),
            "included": min(len(errors), MAX_ERROR_ITEMS),
            "items": errors[:MAX_ERROR_ITEMS],
            "truncated": len(errors) > MAX_ERROR_ITEMS,
        },
        "improvements": improvements,
        "setup_guide": setup_guide_to_dict(setup_guide),
        "setup_guide_markdown": setup_guide_to_markdown(
            setup_guide,
            exact_results=exact_results,
        ),
        "details": {
            "classes": _bounded_list(classes),
            "functions": _bounded_list(functions),
            "imports": _bounded_list(imports),
            "exports": _bounded_list(exports),
            "calls": _bounded_list(calls),
            "relationships": {
                "nodes": _bounded_list(tree_nodes, MAX_TREE_NODES),
                "edges": _bounded_list(graph["edges"], MAX_RELATIONSHIP_ITEMS),
                "imports": _bounded_list(graph["imports"], MAX_RELATIONSHIP_ITEMS),
                "calls": _bounded_list(graph["calls"], MAX_RELATIONSHIP_ITEMS),
                "references": _bounded_list(graph["references"], MAX_RELATIONSHIP_ITEMS),
            },
            "contexts": _bounded_list(context["contexts"], MAX_CONTEXT_ITEMS),
        },
        "notes": [
            "This report describes parsed source structure and inferred relationships; it is not a defect or security audit.",
            "Code improvement suggestions cover Python, TypeScript, and TSX source using deterministic heuristics; review them in context.",
            "The dependency tree shows inferred static imports and resolved calls, not runtime data flow.",
            "Language detection uses Pygments filename lexers for many source formats. Tree-sitter symbol extraction currently supports Python, TypeScript, and TSX; other detected languages remain visible and are marked unsupported.",
            "Source files larger than 1 MB, more than 500 source files, and detail lists over their display limit are omitted.",
            "Context bundles are limited to the first 100 discovered function targets to bound analysis time.",
        ],
    }
    if feature_query and feature_query.strip():
        report["feature_discovery"] = discover_feature(
            repository_path,
            context_result.graph,
            feature_query,
            exact_only=exact_results,
        )
    return report


def _bounded_list(items: list[Any], limit: int = MAX_DETAIL_ITEMS) -> dict[str, Any]:
    return {
        "total": len(items),
        "included": min(len(items), limit),
        "items": items[:limit],
        "truncated": len(items) > limit,
    }


def _make_paths_relative(value: Any, repository_path: Path) -> Any:
    if isinstance(value, dict):
        return {
            key: (
                _relative_path(item, repository_path)
                if key in {"file_path", "source_file", "target_file"} and isinstance(item, str)
                else _make_paths_relative(item, repository_path)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_make_paths_relative(item, repository_path) for item in value]
    return value


def _relative_path(file_path: str, repository_path: Path) -> str:
    path = Path(file_path)
    if not path.is_absolute():
        return file_path
    try:
        return path.resolve().relative_to(repository_path).as_posix()
    except ValueError:
        return path.name
