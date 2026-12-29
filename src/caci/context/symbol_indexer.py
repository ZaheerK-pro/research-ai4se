"""Build stable symbol and file indexes from normalized parsing reports."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from caci.context.models import Symbol, stable_identifier
from caci.parsing.models import SourceLocation

Record = Mapping[str, object]


@dataclass(frozen=True)
class SymbolIndex:
    repository_path: str
    symbols: dict[str, Symbol]
    files: dict[str, Symbol]
    modules: dict[str, tuple[Symbol, ...]]
    module_for_file: dict[str, Symbol]
    symbols_by_file: dict[str, tuple[Symbol, ...]]
    symbols_by_name: dict[str, tuple[Symbol, ...]]
    symbols_by_qualified_name: dict[str, tuple[Symbol, ...]]

    def file_for(self, file_path: str) -> Symbol | None:
        return self.files.get(file_path.replace("\\", "/"))


def _record(value: object) -> Record:
    if not isinstance(value, Mapping):
        raise TypeError("Parsing report entries must be mappings.")
    return value


def _records(value: object) -> Sequence[Record]:
    if not isinstance(value, list):
        raise TypeError("Parsing report structure lists must be lists.")
    return tuple(_record(entry) for entry in value)


def _relative_path(path: str, root: Path) -> str:
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        return candidate.resolve().relative_to(root).as_posix()
    except ValueError:
        return candidate.as_posix()


def _module_name(file_path: str) -> str:
    parts = list(Path(file_path).with_suffix("").parts)
    if parts and parts[0] == "src":
        parts.pop(0)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts) or "__root__"


def _source_location(
    value: object,
    file_path: str,
    language: str,
) -> SourceLocation:
    entry = _record(value)
    return SourceLocation(
        file_path=file_path,
        language=language,
        start_line=int(entry["start_line"]),
        end_line=int(entry["end_line"]),
        start_byte=int(entry["start_byte"]),
        end_byte=int(entry["end_byte"]),
    )


def _parent_for(
    parent_name: str | None,
    file_path: str,
    location: SourceLocation,
    candidates: Sequence[Symbol],
) -> Symbol | None:
    if parent_name is None:
        return None
    matching = [
        symbol
        for symbol in candidates
        if symbol.name == parent_name
        and symbol.location is not None
        and symbol.location.start_line <= location.start_line
        and symbol.location.end_line >= location.end_line
    ]
    return min(
        matching,
        key=lambda symbol: (
            symbol.location.end_line - symbol.location.start_line,
            -symbol.location.start_line,
            symbol.symbol_id,
        ),
        default=None,
    )


def build_symbol_index(
    parsing_report: Mapping[str, object],
    repository_path: str | Path,
) -> SymbolIndex:
    """Create file, module, class, function, and method symbols from parse output."""
    root = Path(repository_path).expanduser().resolve()
    symbols: dict[str, Symbol] = {}
    files: dict[str, Symbol] = {}
    modules_by_name: dict[str, list[Symbol]] = defaultdict(list)
    module_for_file: dict[str, Symbol] = {}
    symbols_by_file: dict[str, list[Symbol]] = defaultdict(list)

    file_records = _records(parsing_report.get("files", []))
    file_languages: dict[str, str] = {}
    for entry in file_records:
        file_path = _relative_path(str(entry["file_path"]), root)
        language = str(entry["language"])
        file_languages[file_path] = language
        file_symbol = Symbol(
            symbol_id=stable_identifier("file", file_path),
            name=Path(file_path).name,
            kind="file",
            file_path=file_path,
            language=language,
            metadata=(("parse_status", str(entry["status"])),),
        )
        module_name = _module_name(file_path) if language == "python" else file_path
        module_symbol = Symbol(
            symbol_id=stable_identifier("module", f"{module_name}\0{file_path}"),
            name=module_name,
            kind="module",
            file_path=file_path,
            language=language,
            parent_id=file_symbol.symbol_id,
            qualified_name=module_name,
        )
        symbols[file_symbol.symbol_id] = file_symbol
        symbols[module_symbol.symbol_id] = module_symbol
        files[file_path] = file_symbol
        modules_by_name[module_name].append(module_symbol)
        module_for_file[file_path] = module_symbol
        symbols_by_file[file_path].extend((file_symbol, module_symbol))

    definition_records: list[tuple[str, Record, str]] = []
    for collection, kind in (("classes", "class"), ("functions", "function")):
        for entry in _records(parsing_report.get(collection, [])):
            location_record = _record(entry["location"])
            file_path = _relative_path(str(location_record["file_path"]), root)
            definition_records.append((kind, entry, file_path))
    definition_records.sort(
        key=lambda item: (
            item[2],
            int(_record(item[1]["location"])["start_line"]),
            int(_record(item[1]["location"])["end_line"]),
            str(item[1]["name"]),
            item[0],
        )
    )

    for raw_kind, entry, file_path in definition_records:
        language = file_languages.get(file_path, "python")
        location = _source_location(entry["location"], file_path, language)
        parent_name = str(entry["parent_name"]) if entry.get("parent_name") is not None else None
        parent = _parent_for(
            parent_name,
            file_path,
            location,
            symbols_by_file[file_path],
        )
        module = module_for_file.get(file_path)
        name = str(entry["name"])
        if raw_kind == "class":
            kind = str(entry.get("kind", "class"))
        elif bool(entry.get("is_method", False)):
            kind = "method"
        elif parent is not None and parent.kind in {"function", "method", "nested_function"}:
            kind = "nested_function"
        else:
            kind = "function"
        parent_id = (
            parent.symbol_id
            if parent is not None
            else module.symbol_id
            if module is not None
            else None
        )
        parent_qualified_name = (
            parent.qualified_name
            if parent is not None
            else module.qualified_name
            if module is not None
            else None
        )
        qualified_name = f"{parent_qualified_name}.{name}" if parent_qualified_name else name
        symbol_id = stable_identifier(
            kind,
            f"{file_path}\0{qualified_name}\0{location.start_line}\0{location.start_byte}",
        )
        symbol = Symbol(
            symbol_id=symbol_id,
            name=name,
            kind=kind,
            file_path=file_path,
            language=language,
            location=location,
            qualified_name=qualified_name,
            parent_id=parent_id,
            parameters=tuple(str(item) for item in entry.get("parameters", [])),
            bases=tuple(str(item) for item in entry.get("bases", [])),
        )
        if symbol_id not in symbols:
            symbols[symbol_id] = symbol
            symbols_by_file[file_path].append(symbol)

    by_name: dict[str, list[Symbol]] = defaultdict(list)
    by_qualified_name: dict[str, list[Symbol]] = defaultdict(list)
    for symbol in symbols.values():
        by_name[symbol.name].append(symbol)
        if symbol.qualified_name:
            by_qualified_name[symbol.qualified_name].append(symbol)

    return SymbolIndex(
        repository_path=str(root),
        symbols=symbols,
        files=files,
        modules={
            name: tuple(sorted(items, key=lambda symbol: symbol.file_path))
            for name, items in modules_by_name.items()
        },
        module_for_file=module_for_file,
        symbols_by_file={
            file_path: tuple(sorted(items, key=lambda symbol: symbol.symbol_id))
            for file_path, items in symbols_by_file.items()
        },
        symbols_by_name={
            name: tuple(sorted(items, key=lambda symbol: symbol.symbol_id))
            for name, items in by_name.items()
        },
        symbols_by_qualified_name={
            name: tuple(sorted(items, key=lambda symbol: symbol.symbol_id))
            for name, items in by_qualified_name.items()
        },
    )
