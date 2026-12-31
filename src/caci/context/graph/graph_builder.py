"""Build an in-memory repository graph without coupling to graph storage."""

from collections.abc import Iterable
from pathlib import Path

from caci.context.models import (
    Dependency,
    FunctionCall,
    ImportDependency,
    RepositoryGraph,
    Symbol,
    SymbolReference,
)


class GraphBuilder:
    """Accumulate graph nodes and deduplicated directed relationships."""

    def __init__(self, repository_path: str | Path) -> None:
        self.repository_path = str(Path(repository_path).expanduser().resolve())
        self._nodes: dict[str, Symbol] = {}
        self._edges: dict[tuple[str, str, str, str], Dependency] = {}
        self._imports: list[ImportDependency] = []
        self._calls: list[FunctionCall] = []
        self._references: list[SymbolReference] = []

    def add_node(self, symbol: Symbol) -> None:
        """Add a node; conflicting payloads for a stable ID are rejected."""
        existing = self._nodes.get(symbol.symbol_id)
        if existing is not None and existing != symbol:
            raise ValueError(f"Conflicting graph nodes share ID {symbol.symbol_id}.")
        self._nodes[symbol.symbol_id] = symbol

    def add_nodes(self, symbols: Iterable[Symbol]) -> None:
        for symbol in symbols:
            self.add_node(symbol)

    def add_edge(self, dependency: Dependency) -> None:
        """Add an edge or merge its source locations with an identical edge."""
        key = (
            dependency.source_id,
            dependency.target_id,
            dependency.relationship_type,
            dependency.resolution_status.value,
        )
        existing = self._edges.get(key)
        if existing is None:
            self._edges[key] = dependency
            return
        locations = tuple(
            sorted(
                set(existing.locations + dependency.locations),
                key=lambda location: (
                    location.file_path,
                    location.start_byte,
                    location.end_byte,
                ),
            )
        )
        self._edges[key] = Dependency(
            source_id=existing.source_id,
            target_id=existing.target_id,
            relationship_type=existing.relationship_type,
            resolution_status=existing.resolution_status,
            confidence=max(existing.confidence, dependency.confidence),
            locations=locations,
        )

    def add_edges(self, dependencies: Iterable[Dependency]) -> None:
        for dependency in dependencies:
            self.add_edge(dependency)

    def add_imports(self, dependencies: Iterable[ImportDependency]) -> None:
        self._imports.extend(dependencies)

    def add_calls(self, calls: Iterable[FunctionCall]) -> None:
        self._calls.extend(calls)

    def add_references(self, references: Iterable[SymbolReference]) -> None:
        self._references.extend(references)

    def build(self) -> RepositoryGraph:
        """Return a stable snapshot; future builder updates won't affect it."""
        missing_nodes = sorted(
            {
                endpoint
                for edge in self._edges.values()
                for endpoint in (edge.source_id, edge.target_id)
                if endpoint not in self._nodes
            }
        )
        if missing_nodes:
            raise ValueError(f"Graph edges refer to missing nodes: {missing_nodes}")
        return RepositoryGraph(
            repository_path=self.repository_path,
            nodes={key: self._nodes[key] for key in sorted(self._nodes)},
            edges=tuple(self._edges[key] for key in sorted(self._edges)),
            imports=tuple(
                sorted(
                    self._imports,
                    key=lambda item: (
                        item.source_file,
                        item.location.start_byte,
                        item.module,
                    ),
                )
            ),
            calls=tuple(
                sorted(
                    self._calls,
                    key=lambda item: (
                        item.location.file_path,
                        item.location.start_byte,
                        item.callee_name,
                    ),
                )
            ),
            references=tuple(
                sorted(
                    self._references,
                    key=lambda item: (
                        item.location.file_path,
                        item.location.start_byte,
                        item.reference_type,
                        item.source_symbol_id,
                    ),
                )
            ),
        )
