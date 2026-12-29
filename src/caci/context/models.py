"""Storage-independent models for repository structure and code context."""

from dataclasses import dataclass, field
from enum import StrEnum
from hashlib import sha256

from caci.parsing.models import SourceLocation


class ResolutionStatus(StrEnum):
    RESOLVED = "resolved"
    EXTERNAL = "external"
    UNRESOLVED = "unresolved"
    AMBIGUOUS = "ambiguous"


def stable_identifier(namespace: str, identity: str) -> str:
    """Create a compact, deterministic identifier from a semantic identity."""
    digest = sha256(identity.encode("utf-8")).hexdigest()[:24]
    return f"{namespace}:{digest}"


@dataclass(frozen=True)
class Symbol:
    symbol_id: str
    name: str
    kind: str
    file_path: str
    language: str
    location: SourceLocation | None = None
    qualified_name: str | None = None
    parent_id: str | None = None
    parameters: tuple[str, ...] = ()
    bases: tuple[str, ...] = ()
    metadata: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class SymbolReference:
    source_symbol_id: str
    target_symbol_id: str | None
    reference_type: str
    location: SourceLocation
    resolution_status: ResolutionStatus
    confidence: float


@dataclass(frozen=True)
class ImportDependency:
    source_file_id: str
    source_file: str
    module: str
    resolved_module: str
    imported_names: tuple[str, ...]
    aliases: tuple[str | None, ...]
    location: SourceLocation
    resolution_status: ResolutionStatus
    target_module_id: str
    target_file_id: str | None = None
    target_file: str | None = None
    target_symbol_ids: tuple[str | None, ...] = ()
    is_relative: bool = False


@dataclass(frozen=True)
class FunctionCall:
    caller_symbol_id: str
    callee_name: str
    receiver: str | None
    expression: str
    location: SourceLocation
    resolution_status: ResolutionStatus
    confidence: float
    callee_symbol_id: str | None = None
    unresolved_target_id: str | None = None
    call_kind: str = "function_call"


@dataclass(frozen=True)
class Dependency:
    source_id: str
    target_id: str
    relationship_type: str
    resolution_status: ResolutionStatus
    confidence: float = 1.0
    locations: tuple[SourceLocation, ...] = ()


@dataclass(frozen=True)
class RankedSymbol:
    symbol_id: str
    score: float
    reasons: tuple[str, ...]
    distance: int


@dataclass(frozen=True)
class CodeContext:
    target_symbol_id: str
    depth: int
    ranked_symbols: tuple[RankedSymbol, ...]
    imports: tuple[ImportDependency, ...]
    relationships: tuple[Dependency, ...]


@dataclass(frozen=True)
class RepositoryGraph:
    repository_path: str
    nodes: dict[str, Symbol] = field(default_factory=dict)
    edges: tuple[Dependency, ...] = ()
    imports: tuple[ImportDependency, ...] = ()
    calls: tuple[FunctionCall, ...] = ()
    references: tuple[SymbolReference, ...] = ()

    def lookup_symbol(self, identifier_or_name: str) -> Symbol | None:
        """Find by stable ID, or return the unique name/qualified-name match."""
        exact = self.nodes.get(identifier_or_name)
        if exact is not None:
            return exact
        matches = self.find_symbols(identifier_or_name)
        return matches[0] if len(matches) == 1 else None

    def find_symbols(self, name: str) -> tuple[Symbol, ...]:
        """Return all exact name or qualified-name matches in stable order."""
        matches = (
            symbol
            for symbol in self.nodes.values()
            if symbol.name == name or symbol.qualified_name == name
        )
        return tuple(sorted(matches, key=lambda symbol: symbol.symbol_id))

    def incoming(self, symbol_id: str) -> tuple[Dependency, ...]:
        return tuple(edge for edge in self.edges if edge.target_id == symbol_id)

    def outgoing(self, symbol_id: str) -> tuple[Dependency, ...]:
        return tuple(edge for edge in self.edges if edge.source_id == symbol_id)

    def traverse(
        self,
        start_id: str,
        depth: int,
        relationship_types: frozenset[str] | None = None,
    ) -> tuple[Symbol, ...]:
        """Breadth-first traverse both directions through at most depth edges."""
        if depth < 0:
            raise ValueError("depth must be non-negative.")
        if start_id not in self.nodes:
            return ()

        adjacent_by_node: dict[str, set[str]] = {symbol_id: set() for symbol_id in self.nodes}
        for edge in self.edges:
            if relationship_types is not None and edge.relationship_type not in relationship_types:
                continue
            adjacent_by_node[edge.source_id].add(edge.target_id)
            adjacent_by_node[edge.target_id].add(edge.source_id)

        distances = {start_id: 0}
        pending = [start_id]
        while pending:
            current = pending.pop(0)
            distance = distances[current]
            if distance >= depth:
                continue
            for neighbor in sorted(adjacent_by_node[current]):
                if neighbor in self.nodes and neighbor not in distances:
                    distances[neighbor] = distance + 1
                    pending.append(neighbor)
        return tuple(self.nodes[node_id] for node_id in sorted(distances))

    def neighboring_files(self, file_path: str, depth: int = 1) -> tuple[str, ...]:
        """Return files reachable from file_path, excluding the starting file."""
        normalized_path = file_path.replace("\\", "/")
        file_symbol = next(
            (
                symbol
                for symbol in self.nodes.values()
                if symbol.kind == "file" and symbol.file_path == normalized_path
            ),
            None,
        )
        if file_symbol is None:
            return ()
        neighbors = self.traverse(file_symbol.symbol_id, depth)
        return tuple(
            sorted(
                {
                    symbol.file_path
                    for symbol in neighbors
                    if symbol.kind == "file" and symbol.symbol_id != file_symbol.symbol_id
                }
            )
        )
