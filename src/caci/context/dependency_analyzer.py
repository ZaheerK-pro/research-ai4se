"""Derive file, module, class, and function dependency edges."""

from dataclasses import dataclass

from caci.context.call_graph_builder import CallGraphResult
from caci.context.import_analyzer import ImportAnalysis
from caci.context.models import (
    Dependency,
    ResolutionStatus,
    Symbol,
    SymbolReference,
    stable_identifier,
)
from caci.context.symbol_indexer import SymbolIndex


@dataclass(frozen=True)
class DependencyAnalysis:
    dependencies: tuple[Dependency, ...]
    references: tuple[SymbolReference, ...]
    unresolved_symbols: tuple[Symbol, ...]


def _base_target(
    class_symbol: Symbol,
    base_name: str,
    index: SymbolIndex,
    imports: ImportAnalysis,
) -> tuple[Symbol | None, ResolutionStatus]:
    file_path = class_symbol.file_path
    alias_ids = imports.alias_targets.get((file_path, base_name), ())
    if len(alias_ids) == 1:
        target = index.symbols.get(alias_ids[0])
        if target is not None and target.kind in {"class", "interface"}:
            return target, ResolutionStatus.RESOLVED
        if target is not None and target.kind == "module":
            leaf_name = base_name.rsplit(".", maxsplit=1)[-1]
            candidates = tuple(
                symbol
                for symbol in index.symbols_by_file.get(target.file_path, ())
                if symbol.kind in {"class", "interface"}
                and symbol.name == leaf_name
                and symbol.parent_id == target.symbol_id
            )
            if len(candidates) == 1:
                return candidates[0], ResolutionStatus.RESOLVED
    if len(alias_ids) > 1:
        return None, ResolutionStatus.AMBIGUOUS

    leaf_name = base_name.rsplit(".", maxsplit=1)[-1]
    candidates = tuple(
        symbol
        for symbol in index.symbols_by_file.get(file_path, ())
        if symbol.kind in {"class", "interface"} and symbol.name == leaf_name
    )
    if len(candidates) == 1:
        return candidates[0], ResolutionStatus.RESOLVED
    if len(candidates) > 1:
        return None, ResolutionStatus.AMBIGUOUS
    return None, ResolutionStatus.UNRESOLVED


def analyze_dependencies(
    index: SymbolIndex,
    imports: ImportAnalysis,
    calls: CallGraphResult,
) -> DependencyAnalysis:
    """Create directional dependency edges; source depends on target."""
    dependencies: list[Dependency] = []
    references: list[SymbolReference] = []
    unresolved_symbols: dict[str, Symbol] = {
        symbol.symbol_id: symbol for symbol in calls.unresolved_symbols
    }

    for symbol in index.symbols.values():
        if symbol.parent_id is not None:
            dependencies.append(
                Dependency(
                    source_id=symbol.parent_id,
                    target_id=symbol.symbol_id,
                    relationship_type="contains",
                    resolution_status=ResolutionStatus.RESOLVED,
                    confidence=1.0,
                    locations=(symbol.location,) if symbol.location is not None else (),
                )
            )

    for dependency in imports.dependencies:
        dependencies.append(
            Dependency(
                source_id=dependency.source_file_id,
                target_id=dependency.target_module_id,
                relationship_type="imports",
                resolution_status=dependency.resolution_status,
                confidence=(
                    1.0 if dependency.resolution_status == ResolutionStatus.RESOLVED else 0.0
                ),
                locations=(dependency.location,),
            )
        )
        source_module = index.module_for_file.get(dependency.source_file)
        if dependency.target_file_id is not None:
            dependencies.append(
                Dependency(
                    source_id=dependency.source_file_id,
                    target_id=dependency.target_file_id,
                    relationship_type="file_depends_on",
                    resolution_status=ResolutionStatus.RESOLVED,
                    locations=(dependency.location,),
                )
            )
            if source_module is not None:
                target_module = index.symbols.get(dependency.target_module_id)
                if target_module is not None:
                    dependencies.append(
                        Dependency(
                            source_id=source_module.symbol_id,
                            target_id=target_module.symbol_id,
                            relationship_type="module_depends_on",
                            resolution_status=ResolutionStatus.RESOLVED,
                            locations=(dependency.location,),
                        )
                    )
        for target_symbol_id in dependency.target_symbol_ids:
            if target_symbol_id is None:
                continue
            dependencies.append(
                Dependency(
                    source_id=dependency.source_file_id,
                    target_id=target_symbol_id,
                    relationship_type="imports_symbol",
                    resolution_status=ResolutionStatus.RESOLVED,
                    locations=(dependency.location,),
                )
            )
            references.append(
                SymbolReference(
                    source_symbol_id=dependency.source_file_id,
                    target_symbol_id=target_symbol_id,
                    reference_type="import",
                    location=dependency.location,
                    resolution_status=ResolutionStatus.RESOLVED,
                    confidence=1.0,
                )
            )

    for call in calls.calls:
        target_id = call.callee_symbol_id or call.unresolved_target_id
        relation_type = "constructs" if call.call_kind == "constructor" else "calls"
        if target_id is not None:
            dependencies.append(
                Dependency(
                    source_id=call.caller_symbol_id,
                    target_id=target_id,
                    relationship_type=relation_type,
                    resolution_status=call.resolution_status,
                    confidence=call.confidence,
                    locations=(call.location,),
                )
            )
        references.append(
            SymbolReference(
                source_symbol_id=call.caller_symbol_id,
                target_symbol_id=call.callee_symbol_id,
                reference_type=relation_type,
                location=call.location,
                resolution_status=call.resolution_status,
                confidence=call.confidence,
            )
        )

    for class_symbol in index.symbols.values():
        if class_symbol.kind != "class":
            continue
        for base_name in class_symbol.bases:
            base, status = _base_target(class_symbol, base_name, index, imports)
            if base is None:
                target_kind = (
                    "ambiguous_class"
                    if status == ResolutionStatus.AMBIGUOUS
                    else "unresolved_class"
                )
                target_id = stable_identifier(
                    target_kind,
                    f"{class_symbol.file_path}\0{class_symbol.symbol_id}\0{base_name}",
                )
                unresolved_symbols[target_id] = Symbol(
                    symbol_id=target_id,
                    name=base_name,
                    kind=target_kind,
                    file_path=class_symbol.file_path,
                    language=class_symbol.language,
                    location=class_symbol.location,
                    qualified_name=f"{class_symbol.qualified_name}:{base_name}",
                    metadata=(("resolution", status.value),),
                )
            else:
                target_id = base.symbol_id
            dependencies.append(
                Dependency(
                    source_id=class_symbol.symbol_id,
                    target_id=target_id,
                    relationship_type="inherits",
                    resolution_status=status,
                    confidence=1.0 if base is not None else 0.0,
                    locations=(class_symbol.location,) if class_symbol.location else (),
                )
            )
            references.append(
                SymbolReference(
                    source_symbol_id=class_symbol.symbol_id,
                    target_symbol_id=base.symbol_id if base is not None else None,
                    reference_type="inherits",
                    location=class_symbol.location,
                    resolution_status=status,
                    confidence=1.0 if base is not None else 0.0,
                )
            )

    return DependencyAnalysis(
        dependencies=tuple(dependencies),
        references=tuple(references),
        unresolved_symbols=tuple(
            unresolved_symbols[symbol_id] for symbol_id in sorted(unresolved_symbols)
        ),
    )
