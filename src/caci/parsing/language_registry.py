"""Registry mapping ingestion language names to Tree-sitter grammars."""

from collections.abc import Mapping

import tree_sitter_python
import tree_sitter_typescript
from tree_sitter import Language


def _normalize_language(language_name: str) -> str:
    return language_name.strip().casefold()


class LanguageRegistry:
    """Resolve and register grammars independently of parser implementation."""

    def __init__(self, languages: Mapping[str, Language] | None = None) -> None:
        self._languages: dict[str, Language] = {}
        self.register("python", Language(tree_sitter_python.language()))
        self.register("typescript", Language(tree_sitter_typescript.language_typescript()))
        self.register("tsx", Language(tree_sitter_typescript.language_tsx()))
        if languages:
            for name, grammar in languages.items():
                self.register(name, grammar)

    def register(self, language_name: str, grammar: Language) -> None:
        """Register or replace the grammar associated with a language name."""
        normalized_name = _normalize_language(language_name)
        if not normalized_name:
            raise ValueError("Language name must not be empty.")
        if not isinstance(grammar, Language):
            raise TypeError("grammar must be a tree_sitter.Language instance.")
        self._languages[normalized_name] = grammar

    def resolve(self, language_name: str) -> Language | None:
        """Return a registered grammar, or None when the language is unsupported."""
        return self._languages.get(_normalize_language(language_name))

    def supports(self, language_name: str) -> bool:
        """Return whether a grammar is registered for language_name."""
        return self.resolve(language_name) is not None

    @property
    def languages(self) -> tuple[str, ...]:
        """Return registered language names in deterministic order."""
        return tuple(sorted(self._languages))
