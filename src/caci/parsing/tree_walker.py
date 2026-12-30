"""Reusable iterative traversal helpers for Tree-sitter syntax trees."""

from collections.abc import Iterator

from tree_sitter import Node

from caci.parsing.models import SourceLocation, SyntaxNode


def walk_nodes(root: Node) -> Iterator[Node]:
    """Yield every node in preorder without Python recursion limits."""
    pending = [root]
    while pending:
        node = pending.pop()
        yield node
        pending.extend(reversed(node.children))


def source_location(node: Node, file_path: str, language: str) -> SourceLocation:
    """Convert Tree-sitter's zero-based, exclusive points to line locations."""
    start_line = node.start_point.row + 1
    end_line = max(
        start_line,
        node.end_point.row + (1 if node.end_point.column else 0),
    )
    return SourceLocation(
        file_path=file_path,
        language=language,
        start_line=start_line,
        end_line=end_line,
        start_byte=node.start_byte,
        end_byte=node.end_byte,
    )


def syntax_node(node: Node, file_path: str, language: str) -> SyntaxNode:
    """Normalize a Tree-sitter node without retaining source text or tree data."""
    name_node = node.child_by_field_name("name")
    name = name_node.text.decode("utf-8") if name_node is not None else None
    return SyntaxNode(
        node_type=node.type,
        location=source_location(node, file_path, language),
        name=name,
    )
