"""Secret-safe environment variable name discovery."""

from __future__ import annotations

import re
from pathlib import Path

from caci.setup_guide.models import EnvironmentVariable, Evidence

_NAME = r"([A-Za-z][A-Za-z0-9_]{0,63})"
_REFERENCE_PATTERNS = tuple(
    re.compile(pattern)
    for pattern in (
        rf"os\.getenv\(\s*['\"]{_NAME}",
        rf"os\.environ(?:\.get)?\[\s*['\"]{_NAME}",
        rf"process\.env\.{_NAME}",
        rf"process\.env\[\s*['\"]{_NAME}",
        rf"import\.meta\.env\.{_NAME}",
        rf"(?:Deno\.env\.get|System\.getenv|ENV|getenv)\s*(?:\(\s*|\[\s*)['\"]{_NAME}",
        rf"\$\{{{_NAME}(?::-[^}}]*)?\}}",
    )
)
_SHELL_REFERENCE = re.compile(rf"(?<![A-Za-z0-9_])\${_NAME}(?![A-Za-z0-9_])")
_ENV_ASSIGNMENT = re.compile(rf"^\s*(?:export\s+)?{_NAME}\s*(?:=|:)", re.IGNORECASE)
_DOCKER_ENV = re.compile(rf"^\s*(?:ENV|ARG)\s+{_NAME}(?:\s+|=)", re.IGNORECASE)
_SECRET_NAME = re.compile(
    r"(?:SECRET|PASSWORD|PASSWD|TOKEN|API_KEY|PRIVATE_KEY|CREDENTIAL|AUTH|DATABASE_URL|DB_URL)",
    re.IGNORECASE,
)


def detect_environment_variables(
    repository_path: str | Path,
    source_files: list[dict[str, object]],
    setup_files: dict[str, str],
    env_template_variables: dict[str, tuple[str, ...]],
) -> tuple[EnvironmentVariable, ...]:
    """Find variable names in code/config without returning any assigned values."""
    root = Path(repository_path).expanduser().resolve()
    discovered: dict[str, EnvironmentVariable] = {}

    for path, names in sorted(env_template_variables.items()):
        for name in names:
            discovered.setdefault(
                name,
                EnvironmentVariable(
                    name=name,
                    required=None,
                    is_secret=bool(_SECRET_NAME.search(name)),
                    evidence=Evidence(
                        "verified",
                        source=path,
                        note="Declared in an environment template; its value is not read.",
                    ),
                ),
            )

    texts = dict(setup_files)
    for file_metadata in source_files:
        source_path = file_metadata.get("path") or file_metadata.get("file_path")
        if not isinstance(source_path, str):
            continue
        candidate = Path(source_path)
        path = (candidate if candidate.is_absolute() else root / candidate).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            continue
        relative_path = path.relative_to(root).as_posix()
        try:
            if path.stat().st_size > 1_000_000:
                continue
            texts[relative_path] = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue

    for file_path, content in sorted(texts.items()):
        for name in _variable_names(content, file_path):
            discovered.setdefault(
                name,
                EnvironmentVariable(
                    name=name,
                    required=None,
                    is_secret=bool(_SECRET_NAME.search(name)),
                    evidence=Evidence(
                        "inferred",
                        source=file_path,
                        note="Referenced in source or configuration; requiredness is not statically known.",
                    ),
                ),
            )
    return tuple(discovered[name] for name in sorted(discovered))


def safe_env_example(variables: tuple[EnvironmentVariable, ...]) -> str:
    """Create a blank-value env template containing variable names only."""
    if not variables:
        return ""
    return "# Generated from variable names only. Add values locally.\n" + "\n".join(
        f"{variable.name}=" for variable in variables
    )


def _variable_names(content: str, file_path: str) -> set[str]:
    names = {
        match.group(1) for pattern in _REFERENCE_PATTERNS for match in pattern.finditer(content)
    }
    if file_path.casefold().endswith(("dockerfile", ".yml", ".yaml", ".toml", ".ini")):
        names.update(match.group(1) for match in _SHELL_REFERENCE.finditer(content))

    in_env_section = False
    for line in content.splitlines():
        if _DOCKER_ENV.match(line):
            names.add(_DOCKER_ENV.match(line).group(1))
        stripped = line.strip()
        indent = len(line) - len(line.lstrip())
        if stripped.casefold() == "environment:" or stripped.casefold() == "env:":
            in_env_section = True
            continue
        if in_env_section and stripped and indent == 0:
            in_env_section = False
        if in_env_section:
            match = _ENV_ASSIGNMENT.match(line)
            if match:
                names.add(match.group(1))
    return names
