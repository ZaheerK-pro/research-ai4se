"""Deterministic JSON serialization for repository graphs."""

import json
from dataclasses import asdict
from enum import Enum
from pathlib import Path
from typing import Any

from caci.context.models import RepositoryGraph

_CALL_EXPRESSION_PREVIEW_LENGTH = 240


def _json_ready(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {key: _json_ready(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_ready(item) for item in value]
    return value


def graph_to_dict(graph: RepositoryGraph) -> dict[str, Any]:
    """Serialize a graph to normalized nodes, edges, imports, and calls."""
    nodes = []
    for symbol_id in sorted(graph.nodes):
        symbol = graph.nodes[symbol_id]
        node = asdict(symbol)
        node["metadata"] = dict(symbol.metadata)
        nodes.append(node)

    edges = []
    for edge in graph.edges:
        serialized = asdict(edge)
        serialized["resolution_status"] = edge.resolution_status.value
        edges.append(serialized)

    imports = []
    for dependency in graph.imports:
        serialized = asdict(dependency)
        serialized["resolution_status"] = dependency.resolution_status.value
        imports.append(serialized)

    calls = []
    for call in graph.calls:
        serialized = asdict(call)
        serialized["resolution_status"] = call.resolution_status.value
        if len(call.expression) > _CALL_EXPRESSION_PREVIEW_LENGTH:
            serialized["expression"] = (
                call.expression[:_CALL_EXPRESSION_PREVIEW_LENGTH].rstrip() + "..."
            )
            serialized["expression_truncated"] = True
        calls.append(serialized)

    references = []
    for reference in graph.references:
        serialized = asdict(reference)
        serialized["resolution_status"] = reference.resolution_status.value
        references.append(serialized)

    return _json_ready(
        {
            "repository_path": graph.repository_path,
            "nodes": nodes,
            "edges": edges,
            "imports": imports,
            "calls": calls,
            "references": references,
        }
    )


def export_graph(graph: RepositoryGraph, output_path: str | Path) -> Path:
    """Write a deterministic, UTF-8 JSON graph export."""
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(graph_to_dict(graph), indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return destination
