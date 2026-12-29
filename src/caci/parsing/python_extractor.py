"""Python-specific extraction from generic Tree-sitter syntax nodes."""

import ast
from collections.abc import Iterator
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
from caci.parsing.tree_walker import source_location, syntax_node, walk_nodes


@dataclass(frozen=True)
class PythonExtraction:
    syntax_nodes: tuple[SyntaxNode, ...]
    functions: tuple[FunctionInfo, ...]
    classes: tuple[ClassInfo, ...]
    imports: tuple[ImportInfo, ...]
    exports: tuple[ExportInfo, ...]
    calls: tuple[CallInfo, ...]


def _node_text(node: Node | None) -> str:
    return node.text.decode("utf-8") if node is not None else ""


def _parameter_names(parameters_node: Node | None) -> tuple[str, ...]:
    if parameters_node is None:
        return ()

    names: list[str] = []
    parameter_types = {
        "identifier",
        "typed_parameter",
        "default_parameter",
        "typed_default_parameter",
        "list_splat_pattern",
        "dictionary_splat_pattern",
        "tuple_pattern",
        "list_pattern",
    }

    for parameter in parameters_node.named_children:
        if parameter.type not in parameter_types:
            continue
        if parameter.type == "identifier":
            names.append(_node_text(parameter))
            continue
        if parameter.type != "tuple_pattern":
            identifier = next(
                (child for child in parameter.named_children if child.type == "identifier"),
                None,
            )
            if identifier is not None:
                names.append(_node_text(identifier))
            continue
        identifier = next(
            (
                node
                for child in parameter.named_children
                for node in _walk_subtree(child)
                if node.type == "identifier"
            ),
            None,
        )
        if identifier is not None:
            names.append(_node_text(identifier))

    return tuple(names)


def _enclosing_scope(node: Node) -> Node | None:
    parent = node.parent
    while parent is not None:
        if parent.type in {"class_definition", "function_definition"}:
            return parent
        parent = parent.parent
    return None


def _walk_subtree(root: Node) -> Iterator[Node]:
    """Iterate a small parameter subtree to extract tuple parameter names."""
    pending = [root]
    while pending:
        node = pending.pop()
        yield node
        pending.extend(reversed(node.children))


def _import_item(node: Node) -> tuple[str, str | None]:
    if node.type == "aliased_import":
        return (
            _node_text(node.child_by_field_name("name")),
            _node_text(node.child_by_field_name("alias")) or None,
        )
    return _node_text(node), None


def _extract_import(node: Node, file_path: str, language: str) -> list[ImportInfo]:
    location = source_location(node, file_path, language)
    if node.type == "import_statement":
        imports: list[ImportInfo] = []
        for child in node.named_children:
            name, alias = _import_item(child)
            if name:
                imports.append(
                    ImportInfo(
                        module=name,
                        names=(name,),
                        aliases=(alias,),
                        location=location,
                    )
                )
        return imports

    named_children = node.named_children
    # The grammar places the imported module before the import keyword.
    module_node = next(
        (child for child in named_children if child.type in {"dotted_name", "relative_import"}),
        None,
    )
    import_token_index = next(
        (index for index, child in enumerate(node.children) if child.type == "import"),
        None,
    )
    if import_token_index is None:
        return []
    imported_nodes: list[Node] = []
    for child in node.children[import_token_index + 1 :]:
        if child.type == "import_list":
            imported_nodes.extend(child.named_children)
        elif child.type in {"dotted_name", "aliased_import", "wildcard_import"}:
            imported_nodes.append(child)
    imported = [_import_item(child) for child in imported_nodes]
    module = _node_text(module_node)
    relative_level = len(module) - len(module.lstrip("."))
    return [
        ImportInfo(
            module=module,
            names=tuple(name for name, _ in imported),
            aliases=tuple(alias for _, alias in imported),
            location=location,
            is_from_import=True,
            relative_level=relative_level,
        )
    ]


def _literal_export_names(node: Node | None) -> tuple[str, ...]:
    if node is None or node.type not in {"list", "tuple", "set"}:
        return ()

    names: list[str] = []
    for child in node.named_children:
        if child.type != "string":
            continue
        try:
            value = ast.literal_eval(_node_text(child))
        except (SyntaxError, ValueError):
            continue
        if isinstance(value, str):
            names.append(value)
    return tuple(names)


def _extract_exports(
    node: Node,
    file_path: str,
    language: str,
) -> tuple[ExportInfo, ...] | None:
    if node.type != "assignment":
        return None
    name = node.child_by_field_name("left")
    if name is None or name.type != "identifier" or _node_text(name) != "__all__":
        return None
    statement = node.parent
    if statement is None or statement.type != "expression_statement":
        return None
    module = statement.parent
    if module is None or module.type != "module":
        return None
    return tuple(
        ExportInfo(
            name=exported_name,
            local_name=exported_name,
            kind="symbol",
            location=source_location(node, file_path, language),
        )
        for exported_name in _literal_export_names(node.child_by_field_name("right"))
    )


def _extract_call(node: Node, file_path: str, language: str) -> CallInfo:
    function_node = node.child_by_field_name("function")
    receiver: str | None = None
    if function_node is not None and function_node.type == "attribute":
        name_node = function_node.child_by_field_name("attribute")
        object_node = function_node.child_by_field_name("object")
        callee_name = _node_text(name_node)
        receiver = _node_text(object_node) or None
    else:
        callee_name = _node_text(function_node) or "<unknown>"

    parent = node.parent
    while parent is not None and parent.type != "function_definition":
        parent = parent.parent
    caller_name_node = parent.child_by_field_name("name") if parent is not None else None
    return CallInfo(
        callee_name=callee_name,
        receiver=receiver,
        expression=_node_text(node),
        location=source_location(node, file_path, language),
        caller_name=_node_text(caller_name_node) or None,
        caller_start_line=(parent.start_point.row + 1 if parent is not None else None),
    )


def extract_python(
    root: Node,
    file_path: str,
    language: str = "python",
) -> PythonExtraction:
    """Extract Python structures directly from a Tree-sitter root node."""
    return extract_python_nodes(tuple(walk_nodes(root)), file_path, language)


def extract_python_nodes(
    nodes: tuple[Node, ...],
    file_path: str,
    language: str,
) -> PythonExtraction:
    """Extract normalized Python symbols and generic syntax nodes in one walk."""
    syntax_nodes: list[SyntaxNode] = []
    functions: list[FunctionInfo] = []
    classes: list[ClassInfo] = []
    imports: list[ImportInfo] = []
    exports: tuple[ExportInfo, ...] = ()
    calls: list[CallInfo] = []

    for node in nodes:
        if node.is_named:
            syntax_nodes.append(syntax_node(node, file_path, language))

        if node.type == "class_definition":
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                parent = _enclosing_scope(node)
                classes.append(
                    ClassInfo(
                        name=_node_text(name_node),
                        location=source_location(node, file_path, language),
                        parent_name=(
                            _node_text(parent.child_by_field_name("name"))
                            if parent is not None
                            else None
                        ),
                        bases=tuple(
                            _node_text(child)
                            for child in (
                                node.child_by_field_name("superclasses").named_children
                                if node.child_by_field_name("superclasses") is not None
                                else ()
                            )
                            if child.type != "keyword_argument"
                        ),
                    )
                )
        elif node.type == "function_definition":
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                parent = _enclosing_scope(node)
                functions.append(
                    FunctionInfo(
                        name=_node_text(name_node),
                        location=source_location(node, file_path, language),
                        parameters=_parameter_names(node.child_by_field_name("parameters")),
                        parent_name=(
                            _node_text(parent.child_by_field_name("name"))
                            if parent is not None
                            else None
                        ),
                        is_method=parent is not None and parent.type == "class_definition",
                    )
                )
        elif node.type in {"import_statement", "import_from_statement"}:
            imports.extend(_extract_import(node, file_path, language))
        elif node.type == "assignment":
            assigned_exports = _extract_exports(node, file_path, language)
            if assigned_exports is not None:
                exports = assigned_exports
        elif node.type == "call":
            calls.append(_extract_call(node, file_path, language))

    return PythonExtraction(
        syntax_nodes=tuple(syntax_nodes),
        functions=tuple(functions),
        classes=tuple(classes),
        imports=tuple(imports),
        exports=exports,
        calls=tuple(calls),
    )
