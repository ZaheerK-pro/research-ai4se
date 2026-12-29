"""Tree-sitter source parser with explicit per-file failure results."""

from pathlib import Path

from tree_sitter import Node, Parser

from caci.parsing.extractor import extract_language
from caci.parsing.language_registry import LanguageRegistry
from caci.parsing.models import ParseError, ParseResult
from caci.parsing.tree_walker import source_location, syntax_node, walk_nodes
from caci.utils.language import detect_language


class SourceParser:
    """Parse source files with grammars supplied by a language registry."""

    def __init__(self, registry: LanguageRegistry | None = None) -> None:
        self.registry = registry or LanguageRegistry()

    def parse_file(
        self,
        file_path: str | Path,
        language: str | None = None,
    ) -> ParseResult:
        """Read and parse one file; file-level I/O and decoding errors are results."""
        path = Path(file_path)
        file_language = language or detect_language(path)
        try:
            source = path.read_bytes()
        except OSError as error:
            return ParseResult(
                file_path=str(path),
                language=file_language,
                supported=self.registry.supports(file_language),
                errors=(ParseError("io", str(error)),),
            )
        return self.parse_source(source, str(path), file_language)

    def parse_source(
        self,
        source: str | bytes,
        file_path: str,
        language: str,
    ) -> ParseResult:
        """Parse source text; invalid UTF-8 is reported instead of replaced."""
        language = language.strip().casefold()
        grammar = self.registry.resolve(language)
        if grammar is None:
            return ParseResult(
                file_path=file_path,
                language=language,
                supported=False,
                errors=(
                    ParseError(
                        "unsupported",
                        f"No Tree-sitter grammar registered for language '{language}'.",
                    ),
                ),
            )

        try:
            source_bytes = source.encode("utf-8") if isinstance(source, str) else source
            source_bytes.decode("utf-8")
        except UnicodeDecodeError as error:
            return ParseResult(
                file_path=file_path,
                language=language,
                supported=True,
                errors=(ParseError("encoding", f"Source is not valid UTF-8: {error}"),),
            )
        except UnicodeEncodeError as error:
            return ParseResult(
                file_path=file_path,
                language=language,
                supported=True,
                errors=(ParseError("encoding", f"Source cannot be encoded as UTF-8: {error}"),),
            )

        tree = Parser(grammar).parse(source_bytes)
        nodes = tuple(walk_nodes(tree.root_node))
        syntax_errors = tuple(
            ParseError(
                "syntax",
                (
                    f"Missing {node.type} syntax."
                    if node.is_missing
                    else f"Unexpected syntax near {_node_excerpt(node.text)}."
                ),
                source_location(node, file_path, language),
            )
            for node in nodes
            if node.type == "ERROR" or node.is_missing
            if not _is_tsx_text_entity_error(node, language)
        )
        extracted = extract_language(language, nodes, file_path)
        if extracted is None:
            syntax_nodes = tuple(
                syntax_node(node, file_path, language) for node in nodes if node.is_named
            )
            functions = ()
            classes = ()
            imports = ()
            exports = ()
            calls = ()
        else:
            syntax_nodes = extracted.syntax_nodes
            functions = extracted.functions
            classes = extracted.classes
            imports = extracted.imports
            exports = extracted.exports
            calls = extracted.calls
        return ParseResult(
            file_path=file_path,
            language=language,
            supported=True,
            syntax_nodes=syntax_nodes,
            functions=functions,
            classes=classes,
            imports=imports,
            exports=exports,
            errors=syntax_errors,
            calls=calls,
        )


def _node_excerpt(node_text: bytes | None) -> str:
    if not node_text:
        return "end of file"
    excerpt = node_text[:80].decode("utf-8", errors="replace")
    return repr(excerpt)


def _is_tsx_text_entity_error(node: Node, language: str) -> bool:
    if language != "tsx" or node.type != "ERROR":
        return False
    parent = node.parent
    text = node.text or b""
    # This Tree-sitter grammar version misclassifies raw ampersands in valid JSX text.
    return (
        parent is not None
        and parent.type in {"jsx_element", "jsx_fragment"}
        and text.startswith(b"&")
        and not any(token in text for token in (b"<", b">", b"{", b"}"))
    )
