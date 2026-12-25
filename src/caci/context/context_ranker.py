"""Deterministic structural ranking for repository context candidates."""

from dataclasses import dataclass

from caci.context.models import RankedSymbol, RepositoryGraph, Symbol


@dataclass(frozen=True)
class RankingWeights:
    direct_call: float = 8.0
    shared_dependency: float = 4.0
    import_relationship: float = 3.0
    class_membership: float = 6.0
    graph_distance: float = 1.0
    same_file: float = 0.25


class ContextRanker:
    """Rank nearby symbols using graph structure only, without embeddings."""

    def __init__(self, weights: RankingWeights | None = None) -> None:
        self.weights = weights or RankingWeights()

    def rank(
        self,
        graph: RepositoryGraph,
        target: Symbol,
        candidates: tuple[Symbol, ...],
        distances: dict[str, int],
    ) -> tuple[RankedSymbol, ...]:
        ranked: list[RankedSymbol] = []
        target_dependencies = {edge.target_id for edge in graph.outgoing(target.symbol_id)}
        target_file_imports = {
            dependency.target_file
            for dependency in graph.imports
            if dependency.source_file == target.file_path and dependency.target_file
        }

        for candidate in candidates:
            if candidate.symbol_id == target.symbol_id:
                ranked.append(
                    RankedSymbol(
                        candidate.symbol_id,
                        1_000.0,
                        ("target",),
                        0,
                    )
                )
                continue

            distance = distances.get(candidate.symbol_id, 0)
            score = 0.0
            reasons: list[str] = []
            pair_edges = tuple(
                edge
                for edge in graph.edges
                if {edge.source_id, edge.target_id} == {target.symbol_id, candidate.symbol_id}
            )
            if any(edge.relationship_type in {"calls", "constructs"} for edge in pair_edges):
                score += self.weights.direct_call
                reasons.append("direct_call")
            elif pair_edges:
                score += self.weights.import_relationship
                reasons.append("direct_relationship")

            candidate_dependencies = {
                edge.target_id for edge in graph.outgoing(candidate.symbol_id)
            }
            if target_dependencies & candidate_dependencies:
                score += self.weights.shared_dependency
                reasons.append("shared_dependency")

            if (
                target.parent_id == candidate.parent_id
                or target.parent_id == candidate.symbol_id
                or candidate.parent_id == target.symbol_id
            ):
                score += self.weights.class_membership
                reasons.append("class_membership")

            if candidate.file_path in target_file_imports or any(
                dependency.source_file == candidate.file_path
                and dependency.target_file == target.file_path
                for dependency in graph.imports
            ):
                score += self.weights.import_relationship
                reasons.append("import_relationship")

            score += self.weights.graph_distance / max(distance, 1)
            reasons.append(f"graph_distance:{distance}")
            if candidate.file_path == target.file_path:
                score += self.weights.same_file
                reasons.append("same_file")
            ranked.append(
                RankedSymbol(
                    symbol_id=candidate.symbol_id,
                    score=score,
                    reasons=tuple(reasons),
                    distance=distance,
                )
            )

        return tuple(
            sorted(
                ranked,
                key=lambda item: (-item.score, item.distance, item.symbol_id),
            )
        )
