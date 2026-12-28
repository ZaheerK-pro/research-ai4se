"""Repository-level code structure and context analysis."""

from caci.context.context_builder import (
    ContextAnalysisResult,
    ContextBuilder,
    analyze_repository,
)
from caci.context.context_ranker import ContextRanker, RankingWeights
from caci.context.models import (
    CodeContext,
    Dependency,
    FunctionCall,
    ImportDependency,
    RepositoryGraph,
    ResolutionStatus,
    Symbol,
    SymbolReference,
)

__all__ = [
    "CodeContext",
    "ContextAnalysisResult",
    "ContextBuilder",
    "ContextRanker",
    "Dependency",
    "FunctionCall",
    "ImportDependency",
    "RankingWeights",
    "RepositoryGraph",
    "ResolutionStatus",
    "Symbol",
    "SymbolReference",
    "analyze_repository",
]
