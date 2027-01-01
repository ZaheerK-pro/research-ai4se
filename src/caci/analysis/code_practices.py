"""Evidence-based maintainability recommendations for supported source languages."""

from __future__ import annotations

import ast
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from caci.ingestion.scanner import scan_repository

MAX_FINDINGS = 500
MAX_FILE_LINES = 500
MAX_FUNCTION_LINES = 50
MAX_FUNCTION_COMPLEXITY = 10
MAX_FUNCTION_PARAMETERS = 5
MIN_DUPLICATE_BODY_NODES = 8
TODO_PATTERN = re.compile(r"\b(TODO|FIXME|HACK|XXX)\b", re.IGNORECASE)
TS_ANY_PATTERN = re.compile(r"\bas\s+any\b|:\s*any\b|<\s*any\s*>")
TS_SUPPRESSION_PATTERN = re.compile(r"@ts-(?:ignore|nocheck)|eslint-disable", re.IGNORECASE)
TS_CONSOLE_PATTERN = re.compile(r"\bconsole\.(?:log|debug)\s*\(")
PRIORITY_ORDER = {"high": 0, "medium": 1, "low": 2}


def analyze_python_practices(
    repository_path: str | Path,
    python_file_paths: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Report concrete Python maintainability signals with file and line evidence."""
    root = Path(repository_path).expanduser().resolve()
    findings: list[dict[str, Any]] = []
    duplicate_groups: dict[str, list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]]] = (
        defaultdict(list)
    )

    if python_file_paths is None:
        inventory = scan_repository(str(root))
        source_files = [
            (root / metadata["path"], metadata["path"])
            for metadata in inventory["files"]
            if metadata["language"] == "python"
        ]
    else:
        source_files = []
        for file_path in python_file_paths:
            candidate = Path(file_path)
            path = candidate if candidate.is_absolute() else root / candidate
            try:
                path = path.resolve().relative_to(root)
            except ValueError:
                continue
            relative_path = path.as_posix()
            if Path(relative_path).suffix.lower() == ".py":
                source_files.append((root / path, relative_path))

    for path, relative_path in source_files:
        try:
            source = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        lines = source.splitlines()

        if len(lines) > MAX_FILE_LINES:
            findings.append(
                _finding(
                    "PY-FILE-LENGTH",
                    "Large source file",
                    "Maintainability",
                    "low",
                    "medium",
                    relative_path,
                    1,
                    len(lines),
                    f"File has {len(lines)} lines; the review threshold is {MAX_FILE_LINES}.",
                    "Consider splitting this module by responsibility, keeping related behavior together.",
                )
            )

        for line_number, line in enumerate(lines, start=1):
            marker = TODO_PATTERN.search(line)
            if marker:
                findings.append(
                    _finding(
                        "PY-OPEN-MARKER",
                        f"Unresolved {marker.group(1).upper()} marker",
                        "Follow-up",
                        "low",
                        "high",
                        relative_path,
                        line_number,
                        line_number,
                        line.strip()[:180],
                        "Resolve the work item or move it into the project's tracked issue/task system.",
                    )
                )

        try:
            tree = ast.parse(source, filename=relative_path)
        except (SyntaxError, ValueError):
            continue

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                findings.extend(_function_findings(node, relative_path))
                body = ast.Module(body=node.body, type_ignores=[])
                if sum(1 for _ in ast.walk(body)) >= MIN_DUPLICATE_BODY_NODES:
                    duplicate_groups[ast.dump(body, include_attributes=False)].append(
                        (relative_path, node)
                    )
            elif isinstance(node, ast.ExceptHandler):
                finding = _exception_finding(node, relative_path)
                if finding is not None:
                    findings.append(finding)
            elif isinstance(node, ast.ImportFrom) and any(
                alias.name == "*" for alias in node.names
            ):
                findings.append(
                    _finding(
                        "PY-WILDCARD-IMPORT",
                        "Wildcard import",
                        "Readability",
                        "medium",
                        "high",
                        relative_path,
                        node.lineno,
                        node.end_lineno or node.lineno,
                        f"from {_module_name(node.module, node.level)} import *",
                        "Import the names used explicitly so dependencies and name collisions are visible.",
                    )
                )
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id == "print":
                    findings.append(
                        _finding(
                            "PY-PRINT-STATEMENT",
                            "Print call in application code",
                            "Observability",
                            "low",
                            "medium",
                            relative_path,
                            node.lineno,
                            node.end_lineno or node.lineno,
                            "print(...)",
                            "Use the project's logging system for operational messages; keep print for intentional CLI output.",
                        )
                    )

    for duplicate_functions in duplicate_groups.values():
        if len(duplicate_functions) < 2:
            continue
        duplicate_functions.sort(key=lambda item: (item[0], item[1].lineno, item[1].name))
        first_path, first = duplicate_functions[0]
        locations = [
            {
                "file_path": file_path,
                "name": function.name,
                "start_line": function.lineno,
                "end_line": function.end_lineno or function.lineno,
            }
            for file_path, function in duplicate_functions
        ]
        findings.append(
            _finding(
                "DRY-DUPLICATE-FUNCTION",
                "Repeated function implementation",
                "DRY",
                "medium",
                "high",
                first_path,
                first.lineno,
                first.end_lineno or first.lineno,
                "Structurally identical function bodies: "
                + ", ".join(
                    f"{file_path}:{function.lineno} {function.name}"
                    for file_path, function in duplicate_functions
                ),
                "Consider extracting shared behavior into one helper, while keeping separate implementations if their domain responsibilities differ.",
                related_locations=locations,
            )
        )

    findings.sort(
        key=lambda item: (
            PRIORITY_ORDER[item["priority"]],
            item["file_path"],
            item["start_line"],
            item["rule_id"],
        )
    )
    priority_counts = Counter(finding["priority"] for finding in findings)
    category_counts = Counter(finding["category"] for finding in findings)
    return {
        "total": len(findings),
        "included": min(len(findings), MAX_FINDINGS),
        "by_priority": {
            priority: priority_counts.get(priority, 0) for priority in ("high", "medium", "low")
        },
        "by_category": dict(sorted(category_counts.items())),
        "items": findings[:MAX_FINDINGS],
        "truncated": len(findings) > MAX_FINDINGS,
        "scope": "Python source files only",
        "notes": [
            "Suggestions are deterministic heuristics with source locations, not proof of defects.",
            "Review each suggestion in its design context; some patterns can be intentional.",
            "Syntax-invalid or undecodable Python files are covered by parsing diagnostics instead.",
        ],
    }


def analyze_code_practices(
    repository_path: str | Path,
    parsing_report: dict[str, object],
) -> dict[str, Any]:
    """Combine Python AST checks with shared and TypeScript/TSX source checks."""
    root = Path(repository_path).expanduser().resolve()
    files = parsing_report["files"]
    python_paths = [file["file_path"] for file in files if file["language"] == "python"]
    python_report = analyze_python_practices(root, python_paths)
    typescript_findings = _typescript_findings(root, parsing_report)

    priority_counts = Counter(python_report["by_priority"])
    category_counts = Counter(python_report["by_category"])
    priority_counts.update(finding["priority"] for finding in typescript_findings)
    category_counts.update(finding["category"] for finding in typescript_findings)
    total = python_report["total"] + len(typescript_findings)
    findings = sorted(
        [*python_report["items"], *typescript_findings],
        key=lambda item: (
            PRIORITY_ORDER[item["priority"]],
            item["file_path"],
            item["start_line"],
            item["rule_id"],
        ),
    )

    return {
        "total": total,
        "included": min(total, MAX_FINDINGS),
        "by_priority": {
            priority: priority_counts.get(priority, 0) for priority in ("high", "medium", "low")
        },
        "by_category": dict(sorted(category_counts.items())),
        "items": findings[:MAX_FINDINGS],
        "truncated": total > MAX_FINDINGS,
        "scope": "Python, TypeScript, and TSX source files",
        "notes": [
            "Suggestions are deterministic heuristics with source locations, not proof of defects.",
            "Review each suggestion in its design context; some patterns can be intentional.",
            "Python checks use the Python AST. TypeScript/TSX checks use parsed function metadata and source-pattern signals.",
            "Syntax-invalid or undecodable Python files are covered by parsing diagnostics instead.",
        ],
    }


def _typescript_findings(
    repository_path: Path,
    parsing_report: dict[str, object],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    root = repository_path

    for metadata in parsing_report["files"]:
        language = metadata["language"]
        if language not in {"typescript", "tsx"}:
            continue
        path, relative_path = _repository_file(root, metadata["file_path"])
        if path is None or relative_path is None:
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue

        if len(lines) > MAX_FILE_LINES:
            findings.append(
                _finding(
                    "TS-FILE-LENGTH",
                    "Large source file",
                    "Maintainability",
                    "low",
                    "medium",
                    relative_path,
                    1,
                    len(lines),
                    f"File has {len(lines)} lines; the review threshold is {MAX_FILE_LINES}.",
                    "Consider splitting this module by responsibility, keeping related behavior together.",
                )
            )

        for line_number, line in enumerate(lines, start=1):
            marker = TODO_PATTERN.search(line)
            if marker:
                findings.append(
                    _finding(
                        "TS-OPEN-MARKER",
                        f"Unresolved {marker.group(1).upper()} marker",
                        "Follow-up",
                        "low",
                        "high",
                        relative_path,
                        line_number,
                        line_number,
                        line.strip()[:180],
                        "Resolve the work item or move it into the project's tracked issue/task system.",
                    )
                )
            if TS_ANY_PATTERN.search(line):
                findings.append(
                    _finding(
                        "TS-EXPLICIT-ANY",
                        "Explicit any type",
                        "Type safety",
                        "medium",
                        "medium",
                        relative_path,
                        line_number,
                        line_number,
                        line.strip()[:180],
                        "Prefer a concrete type or unknown with a checked narrowing step so type errors remain detectable.",
                    )
                )
            if TS_SUPPRESSION_PATTERN.search(line):
                findings.append(
                    _finding(
                        "TS-TYPECHECK-SUPPRESSION",
                        "Type or lint check suppressed",
                        "Type safety",
                        "medium",
                        "medium",
                        relative_path,
                        line_number,
                        line_number,
                        line.strip()[:180],
                        "Review whether the underlying type or lint issue can be fixed; keep suppressions narrow and explain necessary exceptions.",
                    )
                )
            if TS_CONSOLE_PATTERN.search(line):
                findings.append(
                    _finding(
                        "TS-CONSOLE-OUTPUT",
                        "Console debug output",
                        "Observability",
                        "low",
                        "medium",
                        relative_path,
                        line_number,
                        line_number,
                        line.strip()[:180],
                        "Remove temporary debug output or route intentional operational messages through the application's logging/telemetry approach.",
                    )
                )

    for function in parsing_report["functions"]:
        location = function["location"]
        language = location["language"]
        if language not in {"typescript", "tsx"}:
            continue
        relative_path = _relative_path_in_repo(root, location["file_path"])
        if relative_path is None:
            continue
        start_line = int(location["start_line"])
        end_line = int(location["end_line"])
        line_count = end_line - start_line + 1
        name = function["name"]
        if line_count > MAX_FUNCTION_LINES:
            findings.append(
                _finding(
                    "TS-LONG-FUNCTION",
                    "Long function or component",
                    "Maintainability",
                    "medium",
                    "medium",
                    relative_path,
                    start_line,
                    end_line,
                    f"{name} spans {line_count} lines; the review threshold is {MAX_FUNCTION_LINES}.",
                    "Consider extracting cohesive UI sections or domain operations into small components/helpers, keeping state and side effects focused.",
                )
            )

        parameters = function["parameters"]
        parameter_count = sum(parameter not in {"self", "cls"} for parameter in parameters)
        if parameter_count > MAX_FUNCTION_PARAMETERS:
            findings.append(
                _finding(
                    "TS-MANY-PARAMETERS",
                    "Function has many parameters",
                    "API design",
                    "low",
                    "medium",
                    relative_path,
                    start_line,
                    start_line,
                    f"{name} accepts {parameter_count} named parameters.",
                    "Consider whether related arguments belong in a small typed options object or whether the function has multiple responsibilities.",
                )
            )

    return findings


def _function_findings(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    file_path: str,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    end_line = function.end_lineno or function.lineno
    line_count = end_line - function.lineno + 1

    if line_count > MAX_FUNCTION_LINES:
        findings.append(
            _finding(
                "PY-LONG-FUNCTION",
                "Long function",
                "Maintainability",
                "medium",
                "medium",
                file_path,
                function.lineno,
                end_line,
                f"{function.name} spans {line_count} lines; the review threshold is {MAX_FUNCTION_LINES}.",
                "Consider extracting cohesive steps into small, well-named helpers and keeping the public function focused on orchestration.",
            )
        )

    complexity = _cyclomatic_complexity(function)
    if complexity > MAX_FUNCTION_COMPLEXITY:
        findings.append(
            _finding(
                "PY-HIGH-COMPLEXITY",
                "High branching complexity",
                "Maintainability",
                "medium",
                "medium",
                file_path,
                function.lineno,
                end_line,
                f"{function.name} has an estimated cyclomatic complexity of {complexity}; the review threshold is {MAX_FUNCTION_COMPLEXITY}.",
                "Reduce branching with guard clauses, cohesive helpers, or a clear strategy/state model; add focused tests around each branch.",
            )
        )

    arguments = function.args.posonlyargs + function.args.args + function.args.kwonlyargs
    parameter_names = [
        argument.arg for argument in arguments if argument.arg not in {"self", "cls"}
    ]
    if len(parameter_names) > MAX_FUNCTION_PARAMETERS:
        findings.append(
            _finding(
                "PY-MANY-PARAMETERS",
                "Function has many parameters",
                "API design",
                "low",
                "medium",
                file_path,
                function.lineno,
                function.lineno,
                f"{function.name} accepts {len(parameter_names)} named parameters.",
                "Consider whether related parameters belong in a small typed configuration object or whether the function has multiple responsibilities.",
            )
        )

    defaults = function.args.defaults + [
        default for default in function.args.kw_defaults if default is not None
    ]
    if any(_is_mutable_default(default) for default in defaults):
        findings.append(
            _finding(
                "PY-MUTABLE-DEFAULT",
                "Mutable default argument",
                "Correctness",
                "high",
                "high",
                file_path,
                function.lineno,
                function.lineno,
                f"{function.name} defines a list, dict, or set as a default argument.",
                "Use None as the default and create a fresh list/dict/set inside the function to avoid sharing state across calls.",
            )
        )

    return findings


def _cyclomatic_complexity(function: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    complexity = 1
    pending = list(function.body)
    nested_scopes = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)

    while pending:
        node = pending.pop()
        if isinstance(node, nested_scopes):
            continue
        if isinstance(
            node, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.IfExp, ast.ExceptHandler)
        ):
            complexity += 1
        elif isinstance(node, ast.BoolOp):
            complexity += max(0, len(node.values) - 1)
        elif isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            complexity += sum(1 + len(generator.ifs) for generator in node.generators)
        elif isinstance(node, ast.Match):
            complexity += len(node.cases)
        pending.extend(ast.iter_child_nodes(node))

    return complexity


def _is_mutable_default(node: ast.expr) -> bool:
    if isinstance(node, (ast.List, ast.Dict, ast.Set)):
        return True
    if isinstance(node, ast.Tuple):
        return any(_is_mutable_default(item) for item in node.elts)
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in {"list", "dict", "set"}
    )


def _exception_finding(node: ast.ExceptHandler, file_path: str) -> dict[str, Any] | None:
    if node.type is None:
        exception_names = ["BaseException"]
        title = "Bare except handler"
        rule_id = "PY-BARE-EXCEPT"
        priority = "high"
        recommendation = "Catch the specific exceptions this block can handle; a bare handler can swallow interrupts and unrelated failures."
    else:
        exception_names = _exception_names(node.type)
        broad_names = {"Exception", "BaseException"}
        if not any(name.rsplit(".", 1)[-1] in broad_names for name in exception_names):
            return None
        title = "Broad exception handler"
        rule_id = "PY-BROAD-EXCEPT"
        priority = "medium"
        recommendation = "Catch the narrow exception types expected here, and preserve or log unexpected failures instead of hiding them."

    return _finding(
        rule_id,
        title,
        "Error handling",
        priority,
        "high",
        file_path,
        node.lineno,
        node.end_lineno or node.lineno,
        f"Handler catches {', '.join(exception_names)}.",
        recommendation,
    )


def _exception_names(node: ast.expr) -> list[str]:
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, ast.Attribute):
        return [f"{_attribute_name(node.value)}.{node.attr}"]
    if isinstance(node, ast.Tuple):
        return [name for item in node.elts for name in _exception_names(item)]
    return []


def _attribute_name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_attribute_name(node.value)}.{node.attr}"
    return "<expression>"


def _module_name(module: str | None, relative_level: int) -> str:
    return "." * relative_level + (module or "")


def _repository_file(root: Path, file_path: str) -> tuple[Path | None, str | None]:
    relative_path = _relative_path_in_repo(root, file_path)
    if relative_path is None:
        return None, None
    return root / relative_path, relative_path


def _relative_path_in_repo(root: Path, file_path: str) -> str | None:
    candidate = Path(file_path)
    path = candidate if candidate.is_absolute() else root / candidate
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return None


def _finding(
    rule_id: str,
    title: str,
    category: str,
    priority: str,
    confidence: str,
    file_path: str,
    start_line: int,
    end_line: int,
    evidence: str,
    recommendation: str,
    related_locations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "rule_id": rule_id,
        "title": title,
        "category": category,
        "priority": priority,
        "confidence": confidence,
        "file_path": file_path,
        "start_line": start_line,
        "end_line": end_line,
        "evidence": evidence,
        "recommendation": recommendation,
        "related_locations": related_locations or [],
    }
