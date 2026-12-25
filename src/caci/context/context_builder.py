"""Build bounded, ranked context bundles from repository relationship graphs."""

from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path

from caci.context.call_graph_builder import build_call_graph
from caci.context.context_ranker import ContextRanker
from caci.context.dependency_analyzer import analyze_dependencies
from caci.context.graph.graph_builder import GraphBuilder
from caci.context.graph.graph_exporter import graph_to_dict
from caci.context.import_analyzer import analyze_imports
from caci.context.models import CodeContext, RepositoryGraph, SourceLocation, Symbol
from caci.context.symbol_indexer import SymbolIndex, build_symbol_index
from caci.parsing.repository_parser import parse_repository

CONTEXT_SYMBOL_KINDS = frozenset(
    {"class", "interface", "type", "enum", "function", "method", "nested_function"}
)


@dataclass(frozen=True)
class ContextAnalysisResult:
    graph: RepositoryGraph
    index: SymbolIndex
    contexts: tuple[CodeContext, ...]
    statistics: dict[str, int]


class ContextBuilder:
    """Select a bounded structural neighborhood for one symbol or source line."""

    def __init__(self, ranker: ContextRanker | None = None) -> None:
        self.ranker = ranker or ContextRanker()

    def build_context(
        self,
        graph: RepositoryGraph,
        target: str | SourceLocation,
        depth: int = 2,
    ) -> CodeContext:
        if depth < 0:
            raise ValueError("depth must be non-negative.")
        target_symbol = self._resolve_target(graph, target)
        distances = self._distances(graph, target_symbol.symbol_id, depth)
        candidates = tuple(
            graph.nodes[symbol_id]
            for symbol_id in sorted(distances)
            if graph.nodes[symbol_id].kind in CONTEXT_SYMBOL_KINDS
        )
        ranked_symbols = self.ranker.rank(
            graph,
            target_symbol,
            candidates,
            distances,
        )
        neighborhood_ids = set(distances)
        included_files = {graph.nodes[symbol_id].file_path for symbol_id in neighborhood_ids}
        imports = tuple(
            dependency for dependency in graph.imports if dependency.source_file in included_files
        )
        relationships = tuple(
            edge
            for edge in graph.edges
            if edge.source_id in neighborhood_ids and edge.target_id in neighborhood_ids
        )
        return CodeContext(
            target_symbol_id=target_symbol.symbol_id,
            depth=depth,
            ranked_symbols=ranked_symbols,
            imports=imports,
            relationships=relationships,
        )

    @staticmethod
    def _resolve_target(
        graph: RepositoryGraph,
        target: str | SourceLocation,
    ) -> Symbol:
        if isinstance(target, str):
            symbol = graph.lookup_symbol(target)
            if symbol is None:
                raise KeyError(f"Target symbol is missing or ambiguous: {target}")
            return symbol

        file_path = target.file_path.replace("\\", "/")
        source_path = Path(file_path)
        if source_path.is_absolute():
            try:
                file_path = (
                    source_path.resolve()
                    .relative_to(Path(graph.repository_path).resolve())
                    .as_posix()
                )
            except ValueError:
                pass
        matches = [
            symbol
            for symbol in graph.nodes.values()
            if symbol.file_path == file_path
            and symbol.kind in CONTEXT_SYMBOL_KINDS
            and symbol.location is not None
            and symbol.location.start_line <= target.start_line <= symbol.location.end_line
        ]
        if not matches:
            raise KeyError(f"No indexed symbol contains {file_path}:{target.start_line}.")
        return min(
            matches,
            key=lambda symbol: (
                symbol.location.end_line - symbol.location.start_line,
                symbol.location.start_line,
                symbol.symbol_id,
            ),
        )

    @staticmethod
    def _distances(
        graph: RepositoryGraph,
        start_id: str,
        depth: int,
    ) -> dict[str, int]:
        adjacency: dict[str, set[str]] = {symbol_id: set() for symbol_id in graph.nodes}
        for edge in graph.edges:
            adjacency[edge.source_id].add(edge.target_id)
            adjacency[edge.target_id].add(edge.source_id)

        distances = {start_id: 0}
        pending = deque((start_id,))
        while pending:
            current = pending.popleft()
            current_distance = distances[current]
            if current_distance >= depth:
                continue
            for neighbor in sorted(adjacency[current]):
                if neighbor in graph.nodes and neighbor not in distances:
                    distances[neighbor] = current_distance + 1
                    pending.append(neighbor)
        return distances


def analyze_repository(
    repository_path: str | Path,
    depth: int = 2,
    max_context_targets: int | None = None,
    parsed_report: dict[str, object] | None = None,
) -> ContextAnalysisResult:
    """Run ingestion-backed parsing, indexing, relationship analysis, and ranking."""
    root = Path(repository_path).expanduser().resolve()
    if depth < 0:
        raise ValueError("depth must be non-negative.")
    if max_context_targets is not None and max_context_targets < 0:
        raise ValueError("max_context_targets must be non-negative.")
    parsed = parsed_report if parsed_report is not None else parse_repository(root)
    index = build_symbol_index(parsed, root)
    import_analysis = analyze_imports(parsed, index)
    call_analysis = build_call_graph(parsed, root, index, import_analysis)
    dependency_analysis = analyze_dependencies(index, import_analysis, call_analysis)

    graph_builder = GraphBuilder(root)
    graph_builder.add_nodes(index.symbols.values())
    graph_builder.add_nodes(import_analysis.synthetic_modules)
    graph_builder.add_nodes(call_analysis.unresolved_symbols)
    graph_builder.add_nodes(dependency_analysis.unresolved_symbols)
    graph_builder.add_edges(dependency_analysis.dependencies)
    graph_builder.add_imports(import_analysis.dependencies)
    graph_builder.add_calls(call_analysis.calls)
    graph_builder.add_references(dependency_analysis.references)
    graph = graph_builder.build()

    context_builder = ContextBuilder()
    targets = tuple(
        symbol
        for symbol in graph.nodes.values()
        if symbol.kind in {"function", "method", "nested_function"}
    )
    targets = tuple(sorted(targets, key=lambda symbol: symbol.symbol_id))
    if max_context_targets is not None:
        targets = targets[:max_context_targets]
    contexts = tuple(
        context_builder.build_context(graph, target.symbol_id, depth) for target in targets
    )
    symbol_count = sum(symbol.kind in CONTEXT_SYMBOL_KINDS for symbol in graph.nodes.values())
    statistics = {
        "files_analyzed": len(index.files),
        "symbols_discovered": symbol_count,
        "imports_discovered": len(graph.imports),
        "resolved_dependencies": sum(
            edge.resolution_status.value == "resolved" for edge in graph.edges
        ),
        "external_relationships": sum(
            edge.resolution_status.value == "external" for edge in graph.edges
        )
        + sum(call.resolution_status.value == "external" for call in graph.calls),
        "unresolved_relationships": sum(
            edge.resolution_status.value in {"unresolved", "ambiguous"} for edge in graph.edges
        )
        + sum(call.resolution_status.value in {"unresolved", "ambiguous"} for call in graph.calls),
        "graph_nodes": len(graph.nodes),
        "graph_edges": len(graph.edges),
    }
    return ContextAnalysisResult(
        graph=graph,
        index=index,
        contexts=contexts,
        statistics=statistics,
    )


def context_analysis_to_dict(result: ContextAnalysisResult) -> dict[str, object]:
    """Serialize graph and per-symbol ranked contexts into one JSON report."""
    return {
        "repository_path": result.graph.repository_path,
        "statistics": result.statistics,
        "graph": graph_to_dict(result.graph),
        "contexts": [
            {
                "target_symbol_id": context.target_symbol_id,
                "depth": context.depth,
                "ranked_symbols": [
                    asdict(ranked_symbol) for ranked_symbol in context.ranked_symbols
                ],
                "import_source_files": sorted(
                    {dependency.source_file for dependency in context.imports}
                ),
                "relationship_count": len(context.relationships),
            }
            for context in result.contexts
        ],
    }


def write_context_report(
    result: ContextAnalysisResult,
    output_path: str | Path,
) -> Path:
    """Write the full context analysis as stable JSON."""
    import json

    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(
            context_analysis_to_dict(result),
            indent=2,
            ensure_ascii=False,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    return destination
