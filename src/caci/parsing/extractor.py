"""Dispatch Tree-sitter nodes to language-specific extractors."""

from collections.abc import Callable

from tree_sitter import Node

from caci.parsing.python_extractor import PythonExtraction, extract_python_nodes
from caci.parsing.typescript_extractor import TypeScriptExtraction, extract_typescript_nodes

LanguageExtraction = PythonExtraction | TypeScriptExtraction
Extractor = Callable[[tuple[Node, ...], str, str], LanguageExtraction]

_EXTRACTORS: dict[str, Extractor] = {
    "python": extract_python_nodes,
    "typescript": extract_typescript_nodes,
    "tsx": extract_typescript_nodes,
}


def extract_language(
    language: str,
    nodes: tuple[Node, ...],
    file_path: str,
) -> LanguageExtraction | None:
    """Dispatch to a registered syntax extractor, if the language has one."""
    extractor = _EXTRACTORS.get(language.casefold())
    return extractor(nodes, file_path, language) if extractor is not None else None
