"""Build a conservative Python call graph from parsed call-expression records."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from caci.context.import_analyzer import ImportAnalysis
from caci.context.models import (
    FunctionCall,
    ResolutionStatus,
    Symbol,
)
from caci.context.symbol_indexer import SymbolIndex
from caci.parsing.models import SourceLocation


@dataclass(frozen=True)
class CallGraphResult:
    calls: tuple[FunctionCall, ...]
    unresolved_symbols: tuple[Symbol, ...]


def _record(value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise TypeError("Parsing report entries must be mappings.")
    return value


def _sequence(value: object) -> Sequence[object]:
    if not isinstance(value, (list, tuple)):
        raise TypeError("Parsing report call list must be a sequence.")
    return value


def _relative_path(path: str, root: Path) -> str:
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        return candidate.resolve().relative_to(root).as_posix()
    except ValueError:
        return candidate.as_posix()


def _location(value: object, file_path: str, language: str) -> SourceLocation:
    record = _record(value)
    return SourceLocation(
        file_path=file_path,
        language=language,
        start_line=int(record["start_line"]),
        end_line=int(record["end_line"]),
        start_byte=int(record["start_byte"]),
        end_byte=int(record["end_byte"]),
    )


def _callable(symbol: Symbol) -> bool:
    return symbol.kind in {
        "function",
        "method",
        "nested_function",
        "class",
    }


def _enclosing_class(symbol: Symbol, index: SymbolIndex) -> Symbol | None:
    parent_id = symbol.parent_id
    while parent_id is not None:
        parent = index.symbols.get(parent_id)
        if parent is None:
            return None
        if parent.kind == "class":
            return parent
        parent_id = parent.parent_id
    return None


def _module_candidates(
    module: Symbol,
    name: str,
    index: SymbolIndex,
) -> tuple[Symbol, ...]:
    file_symbols = index.symbols_by_file.get(module.file_path, ())
    return tuple(
        symbol
        for symbol in file_symbols
        if symbol.name == name and symbol.parent_id == module.symbol_id and _callable(symbol)
    )


def _resolve_call(
    file_path: str,
    caller: Symbol,
    callee_name: str,
    receiver: str | None,
    index: SymbolIndex,
    imports: ImportAnalysis,
    synthetic_modules: Mapping[str, Symbol],
) -> tuple[Symbol | None, ResolutionStatus]:
    if receiver in {"self", "cls", "this"}:
        class_symbol = _enclosing_class(caller, index)
        if class_symbol is not None:
            methods = tuple(
                symbol
                for symbol in index.symbols_by_file.get(file_path, ())
                if symbol.parent_id == class_symbol.symbol_id
                and symbol.name == callee_name
                and symbol.kind == "method"
            )
            if len(methods) == 1:
                return methods[0], ResolutionStatus.RESOLVED
            if len(methods) > 1:
                return None, ResolutionStatus.AMBIGUOUS

    alias_name = receiver or callee_name
    alias_ids = imports.alias_targets.get((file_path, alias_name), ())
    if alias_ids:
        if len(alias_ids) > 1:
            return None, ResolutionStatus.AMBIGUOUS
        alias_target = index.symbols.get(alias_ids[0]) or synthetic_modules.get(alias_ids[0])
        if alias_target is not None:
            if alias_target.kind == "external_module":
                return None, ResolutionStatus.EXTERNAL
            if receiver is None and _callable(alias_target):
                return alias_target, ResolutionStatus.RESOLVED
            if alias_target.kind == "module":
                candidates = _module_candidates(alias_target, callee_name, index)
                if len(candidates) == 1:
                    return candidates[0], ResolutionStatus.RESOLVED
                if len(candidates) > 1:
                    return None, ResolutionStatus.AMBIGUOUS
            if alias_target.kind == "class" and receiver is not None:
                methods = tuple(
                    symbol
                    for symbol in index.symbols.values()
                    if symbol.parent_id == alias_target.symbol_id
                    and symbol.name == callee_name
                    and symbol.kind == "method"
                )
                if len(methods) == 1:
                    return methods[0], ResolutionStatus.RESOLVED
                if len(methods) > 1:
                    return None, ResolutionStatus.AMBIGUOUS

    if receiver is not None:
        return None, ResolutionStatus.UNRESOLVED

    local_candidates = tuple(
        symbol
        for symbol in index.symbols_by_file.get(file_path, ())
        if symbol.name == callee_name and _callable(symbol)
    )
    if len(local_candidates) == 1:
        return local_candidates[0], ResolutionStatus.RESOLVED
    if len(local_candidates) > 1:
        scope_chain: set[str] = set()
        parent_id = caller.parent_id
        while parent_id is not None:
            scope_chain.add(parent_id)
            parent = index.symbols.get(parent_id)
            parent_id = parent.parent_id if parent is not None else None
        in_scope = tuple(symbol for symbol in local_candidates if symbol.parent_id in scope_chain)
        if len(in_scope) == 1:
            return in_scope[0], ResolutionStatus.RESOLVED
        return None, ResolutionStatus.AMBIGUOUS
    return None, ResolutionStatus.UNRESOLVED


def build_call_graph(
    parsing_report: Mapping[str, object],
    repository_path: str | Path,
    index: SymbolIndex,
    imports: ImportAnalysis,
) -> CallGraphResult:
    """Resolve local, imported, module-qualified, and instance-method calls."""
    root = Path(repository_path).expanduser().resolve()
    raw_calls = _sequence(parsing_report.get("calls", []))
    synthetic_modules = {symbol.symbol_id: symbol for symbol in imports.synthetic_modules}
    calls: list[FunctionCall] = []

    for raw_call in raw_calls:
        entry = _record(raw_call)
        location_record = _record(entry["location"])
        file_path = _relative_path(str(location_record["file_path"]), root)
        file_symbol = index.file_for(file_path)
        if file_symbol is None:
            raise ValueError(f"Call source file is missing from symbol index: {file_path}")
        location = _location(
            location_record,
            file_path,
            str(location_record["language"]),
        )
        caller_name = str(entry["caller_name"]) if entry.get("caller_name") else None
        caller_line = (
            int(entry["caller_start_line"]) if entry.get("caller_start_line") is not None else None
        )
        caller = next(
            (
                symbol
                for symbol in index.symbols_by_file.get(file_path, ())
                if symbol.name == caller_name
                and symbol.location is not None
                and symbol.location.start_line == caller_line
                and symbol.kind in {"function", "method", "nested_function"}
            ),
            file_symbol,
        )
        callee_name = str(entry["callee_name"])
        receiver = str(entry["receiver"]) if entry.get("receiver") is not None else None
        callee, status = _resolve_call(
            file_path,
            caller,
            callee_name,
            receiver,
            index,
            imports,
            synthetic_modules,
        )
        confidence = {
            ResolutionStatus.RESOLVED: 1.0,
            ResolutionStatus.EXTERNAL: 0.5,
            ResolutionStatus.AMBIGUOUS: 0.35,
            ResolutionStatus.UNRESOLVED: 0.0,
        }[status]
        call_kind = (
            "constructor"
            if callee is not None and callee.kind == "class"
            else "method_call"
            if callee is not None and callee.kind == "method"
            else "function_call"
        )
        calls.append(
            FunctionCall(
                caller_symbol_id=caller.symbol_id,
                callee_name=callee_name,
                receiver=receiver,
                expression=str(entry["expression"]),
                location=location,
                resolution_status=status,
                confidence=confidence,
                callee_symbol_id=callee.symbol_id if callee is not None else None,
                call_kind=call_kind,
            )
        )

    calls.sort(
        key=lambda call: (
            call.location.file_path,
            call.location.start_byte,
            call.callee_name,
        )
    )
    return CallGraphResult(
        calls=tuple(calls),
        unresolved_symbols=(),
    )
