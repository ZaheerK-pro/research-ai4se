"""TypeScript and TSX extraction from Tree-sitter syntax nodes."""

from dataclasses import dataclass

from tree_sitter import Node

from caci.parsing.models import (
    CallInfo,
    ClassInfo,
    ExportInfo,
    FunctionInfo,
    ImportInfo,
    SyntaxNode,
)
from caci.parsing.tree_walker import source_location, syntax_node

_CLASS_TYPES = {
    "class_declaration": "class",
    "abstract_class_declaration": "class",
    "interface_declaration": "interface",
    "type_alias_declaration": "type",
    "enum_declaration": "enum",
}
_FUNCTION_TYPES = {
    "function_declaration",
    "function_expression",
    "method_definition",
    "method_signature",
    "arrow_function",
}
_SCOPE_TYPES = _CLASS_TYPES.keys() | _FUNCTION_TYPES


@dataclass(frozen=True)
class TypeScriptExtraction:
    syntax_nodes: tuple[SyntaxNode, ...]
    functions: tuple[FunctionInfo, ...]
    classes: tuple[ClassInfo, ...]
    imports: tuple[ImportInfo, ...]
    exports: tuple[ExportInfo, ...]
    calls: tuple[CallInfo, ...]


def _node_text(node: Node | None) -> str:
    return node.text.decode("utf-8") if node is not None else ""


def _import_source(node: Node) -> str:
    source = _node_text(node.child_by_field_name("source"))
    return source[1:-1] if len(source) >= 2 and source[0] in {"'", '"', "`"} else source


def _specifier(node: Node) -> tuple[str, str | None]:
    name = _node_text(node.child_by_field_name("name"))
    alias = _node_text(node.child_by_field_name("alias")) or None
    return name, alias


def _extract_import(node: Node, file_path: str, language: str) -> ImportInfo | None:
    module = _import_source(node)
    if not module:
        return None

    names: list[str] = []
    aliases: list[str | None] = []
    clause = next(
        (child for child in node.named_children if child.type == "import_clause"),
        None,
    )
    export_clause = next(
        (child for child in node.named_children if child.type == "export_clause"),
        None,
    )

    if clause is not None:
        for child in clause.named_children:
            if child.type == "identifier":
                names.append("default")
                aliases.append(_node_text(child))
            elif child.type == "namespace_import":
                local_name = next(
                    (item for item in child.named_children if item.type == "identifier"),
                    None,
                )
                names.append("*")
                aliases.append(_node_text(local_name) or None)
            elif child.type == "named_imports":
                for specifier in child.named_children:
                    if specifier.type == "import_specifier":
                        name, alias = _specifier(specifier)
                        names.append(name)
                        aliases.append(alias)
    elif export_clause is not None:
        for specifier in export_clause.named_children:
            if specifier.type == "export_specifier":
                name, alias = _specifier(specifier)
                names.append(name)
                aliases.append(alias)
    elif node.type == "export_statement":
        names.append("*")
        aliases.append(None)

    return ImportInfo(
        module=module,
        names=tuple(names),
        aliases=tuple(aliases),
        location=source_location(node, file_path, language),
        is_from_import=True,
    )


def _export_declaration(
    declaration: Node,
    file_path: str,
    language: str,
    is_default: bool,
) -> tuple[ExportInfo, ...]:
    location = source_location(declaration.parent, file_path, language)
    if declaration.type in _CLASS_TYPES:
        local_name = _node_text(declaration.child_by_field_name("name")) or None
        kind = _CLASS_TYPES[declaration.type]
        names = (local_name,) if local_name else ()
    elif declaration.type in _FUNCTION_TYPES:
        local_name = _definition_name(declaration)
        kind = "function"
        names = (local_name,) if local_name else ()
    elif declaration.type in {"lexical_declaration", "variable_declaration"}:
        kind = "variable"
        names = tuple(
            local_name
            for declarator in declaration.named_children
            if declarator.type == "variable_declarator"
            if (name_node := declarator.child_by_field_name("name")) is not None
            for local_name in _binding_names(name_node)
        )
    else:
        local_name = None
        kind = "default"
        names = ()

    if not names and is_default:
        return (
            ExportInfo(
                name="default",
                local_name=None,
                kind=kind,
                location=location,
                is_default=True,
            ),
        )

    exports = []
    for local_name in names:
        exports.append(
            ExportInfo(
                name="default" if is_default else local_name,
                local_name=local_name,
                kind=kind,
                location=location,
                is_default=is_default,
            )
        )
    return tuple(exports)


def _binding_names(pattern: Node) -> tuple[str, ...]:
    if pattern.type in {"identifier", "shorthand_property_identifier_pattern"}:
        return (_node_text(pattern),)
    if pattern.type == "pair_pattern":
        value = pattern.child_by_field_name("value")
        return _binding_names(value) if value is not None else ()
    if pattern.type in {"object_pattern", "array_pattern", "rest_pattern", "assignment_pattern"}:
        names: list[str] = []
        for child in pattern.named_children:
            names.extend(_binding_names(child))
        return tuple(names)
    return ()


def _extract_exports(node: Node, file_path: str, language: str) -> tuple[ExportInfo, ...]:
    if node.type != "export_statement":
        return ()

    location = source_location(node, file_path, language)
    is_default = any(child.type == "default" for child in node.children)
    declaration = node.child_by_field_name("declaration")
    if declaration is not None:
        return _export_declaration(declaration, file_path, language, is_default)

    module = _import_source(node) or None
    clause = next((child for child in node.named_children if child.type == "export_clause"), None)
    if clause is not None:
        exports: list[ExportInfo] = []
        for specifier in clause.named_children:
            if specifier.type != "export_specifier":
                continue
            local_name, alias = _specifier(specifier)
            name = alias or local_name
            if not name:
                continue
            exports.append(
                ExportInfo(
                    name=name,
                    local_name=local_name or None,
                    kind="re-export" if module else "symbol",
                    location=location,
                    module=module,
                    is_default=name == "default",
                    is_reexport=module is not None,
                )
            )
        return tuple(exports)

    namespace_export = next(
        (child for child in node.named_children if child.type == "namespace_export"),
        None,
    )
    if module and namespace_export is not None:
        name = next(
            (
                _node_text(child)
                for child in namespace_export.named_children
                if child.type == "identifier"
            ),
            "*",
        )
        return (
            ExportInfo(
                name=name,
                local_name=None,
                kind="re-export",
                location=location,
                module=module,
                is_reexport=True,
            ),
        )

    if module:
        return (
            ExportInfo(
                name="*",
                local_name=None,
                kind="re-export",
                location=location,
                module=module,
                is_reexport=True,
            ),
        )
    if is_default:
        value = node.child_by_field_name("value")
        local_name = _node_text(value) if value is not None and value.type == "identifier" else None
        kind = (
            "function"
            if value is not None and value.type in {"function_expression", "arrow_function"}
            else "symbol"
            if local_name
            else "default"
        )
        return (
            ExportInfo(
                name="default",
                local_name=local_name,
                kind=kind,
                location=location,
                is_default=True,
            ),
        )
    return ()


def _definition_name(node: Node) -> str | None:
    name_node = node.child_by_field_name("name")
    if name_node is not None:
        return _node_text(name_node)
    if node.type in {"arrow_function", "function_expression"}:
        parent = node.parent
        if parent is not None and parent.type == "variable_declarator":
            return _node_text(parent.child_by_field_name("name")) or None
        if parent is not None and parent.type == "assignment_expression":
            return _node_text(parent.child_by_field_name("left")) or None
    return None


def _enclosing_scope(node: Node) -> Node | None:
    parent = node.parent
    while parent is not None:
        if parent.type in _SCOPE_TYPES:
            return parent
        parent = parent.parent
    return None


def _first_pattern_name(pattern: Node) -> str | None:
    pending = [pattern]
    while pending:
        current = pending.pop()
        if current.type in {
            "identifier",
            "shorthand_property_identifier_pattern",
        }:
            return _node_text(current)
        pending.extend(reversed(current.named_children))
    return None


def _parameter_names(parameters: Node | None) -> tuple[str, ...]:
    if parameters is None:
        return ()
    if parameters.type in {"identifier", "required_parameter"}:
        pattern = parameters.child_by_field_name("pattern") or parameters
        name = _first_pattern_name(pattern)
        return (name,) if name else ()

    result: list[str] = []
    for parameter in parameters.named_children:
        pattern = parameter.child_by_field_name("pattern") or parameter
        name = _first_pattern_name(pattern)
        if name:
            result.append(name)
    return tuple(result)


def _class_bases(node: Node) -> tuple[str, ...]:
    heritage = next(
        (
            child
            for child in node.named_children
            if child.type in {"class_heritage", "extends_type_clause"}
        ),
        None,
    )
    if heritage is None:
        return ()

    bases: list[str] = []
    pending = list(reversed(heritage.named_children))
    while pending:
        current = pending.pop()
        if current.type == "extends_clause":
            base = current.child_by_field_name("value")
            if base is not None:
                bases.append(_node_text(base).split("<", maxsplit=1)[0].strip())
        elif current.type == "extends_type_clause":
            bases.extend(
                _node_text(child).split("<", maxsplit=1)[0].strip()
                for child in current.named_children
            )
        elif current.type == "implements_clause":
            continue
        else:
            pending.extend(reversed(current.named_children))
    return tuple(name for name in bases if name)


def _call_details(function: Node | None) -> tuple[str, str | None]:
    if function is not None and function.type == "member_expression":
        return (
            _node_text(function.child_by_field_name("property")) or "<unknown>",
            _node_text(function.child_by_field_name("object")) or None,
        )
    return _node_text(function) or "<unknown>", None


def _extract_call(node: Node, file_path: str, language: str) -> CallInfo:
    function = (
        node.child_by_field_name("constructor")
        if node.type == "new_expression"
        else node.child_by_field_name("function")
    )
    callee_name, receiver = _call_details(function)
    caller = _enclosing_scope(node)
    caller_name = _definition_name(caller) if caller is not None else None
    return CallInfo(
        callee_name=callee_name,
        receiver=receiver,
        expression=_node_text(node),
        location=source_location(node, file_path, language),
        caller_name=caller_name,
        caller_start_line=(caller.start_point.row + 1 if caller is not None else None),
    )


def extract_typescript_nodes(
    nodes: tuple[Node, ...],
    file_path: str,
    language: str,
) -> TypeScriptExtraction:
    """Extract declarations, imports, and call expressions for TS and TSX."""
    syntax_nodes: list[SyntaxNode] = []
    functions: list[FunctionInfo] = []
    classes: list[ClassInfo] = []
    imports: list[ImportInfo] = []
    exports: list[ExportInfo] = []
    calls: list[CallInfo] = []

    for node in nodes:
        if node.is_named:
            syntax_nodes.append(syntax_node(node, file_path, language))

        class_kind = _CLASS_TYPES.get(node.type)
        if class_kind is not None:
            name = _node_text(node.child_by_field_name("name"))
            if name:
                parent = _enclosing_scope(node)
                classes.append(
                    ClassInfo(
                        name=name,
                        location=source_location(node, file_path, language),
                        parent_name=_definition_name(parent) if parent is not None else None,
                        bases=_class_bases(node),
                        kind=class_kind,
                    )
                )
        elif node.type in _FUNCTION_TYPES:
            name = _definition_name(node)
            if name:
                parent = _enclosing_scope(node)
                functions.append(
                    FunctionInfo(
                        name=name,
                        location=source_location(node, file_path, language),
                        parameters=_parameter_names(node.child_by_field_name("parameters")),
                        parent_name=_definition_name(parent) if parent is not None else None,
                        is_method=parent is not None
                        and parent.type in {"class_declaration", "interface_declaration"},
                    )
                )
        elif node.type in {"import_statement", "export_statement"}:
            extracted_import = _extract_import(node, file_path, language)
            if extracted_import is not None:
                imports.append(extracted_import)
            exports.extend(_extract_exports(node, file_path, language))
        elif node.type in {"call_expression", "new_expression"}:
            calls.append(_extract_call(node, file_path, language))

    return TypeScriptExtraction(
        syntax_nodes=tuple(syntax_nodes),
        functions=tuple(functions),
        classes=tuple(classes),
        imports=tuple(imports),
        exports=tuple(exports),
        calls=tuple(calls),
    )
