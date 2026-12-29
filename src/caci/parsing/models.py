"""Normalized, language-neutral data models for parsed source files."""

from dataclasses import dataclass


@dataclass(frozen=True)
class SourceLocation:
    file_path: str
    language: str
    start_line: int
    end_line: int
    start_byte: int
    end_byte: int


@dataclass(frozen=True)
class SyntaxNode:
    node_type: str
    location: SourceLocation
    name: str | None = None


@dataclass(frozen=True)
class FunctionInfo:
    name: str
    location: SourceLocation
    parameters: tuple[str, ...]
    parent_name: str | None = None
    is_method: bool = False


@dataclass(frozen=True)
class ClassInfo:
    name: str
    location: SourceLocation
    parent_name: str | None = None
    bases: tuple[str, ...] = ()
    kind: str = "class"


@dataclass(frozen=True)
class CallInfo:
    callee_name: str
    receiver: str | None
    expression: str
    location: SourceLocation
    caller_name: str | None = None
    caller_start_line: int | None = None


@dataclass(frozen=True)
class ImportInfo:
    module: str
    names: tuple[str, ...]
    aliases: tuple[str | None, ...]
    location: SourceLocation
    is_from_import: bool = False
    relative_level: int = 0


@dataclass(frozen=True)
class ExportInfo:
    name: str
    local_name: str | None
    kind: str
    location: SourceLocation
    module: str | None = None
    is_default: bool = False
    is_reexport: bool = False


@dataclass(frozen=True)
class ParseError:
    kind: str
    message: str
    location: SourceLocation | None = None


@dataclass(frozen=True)
class ParseResult:
    file_path: str
    language: str
    supported: bool
    syntax_nodes: tuple[SyntaxNode, ...] = ()
    functions: tuple[FunctionInfo, ...] = ()
    classes: tuple[ClassInfo, ...] = ()
    imports: tuple[ImportInfo, ...] = ()
    errors: tuple[ParseError, ...] = ()
    calls: tuple[CallInfo, ...] = ()
    exports: tuple[ExportInfo, ...] = ()

    @property
    def syntax_errors(self) -> tuple[ParseError, ...]:
        return tuple(error for error in self.errors if error.kind == "syntax")

    @property
    def success(self) -> bool:
        return self.supported and not self.errors

    @property
    def status(self) -> str:
        if not self.supported:
            return "unsupported"
        return "parsed" if self.success else "failed"
