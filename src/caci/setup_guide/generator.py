"""Build a reproducible repository setup guide from existing CACI analyses."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from caci.setup_guide.environment import detect_environment_variables, safe_env_example
from caci.setup_guide.inventory import read_project_assets
from caci.setup_guide.manifest import (
    ManifestAnalysis,
    analyze_manifests,
    runtime_name_for_language,
)
from caci.setup_guide.models import (
    DockerSetup,
    EnvironmentVariable,
    Evidence,
    GuideFact,
    PlatformGuide,
    SetupGuide,
    SetupStep,
    TroubleshootingItem,
)


def build_setup_guide(
    repository_path: str | Path,
    parsed_report: dict[str, Any],
    repository_name: str | None = None,
) -> SetupGuide:
    """Analyze manifests and ingestion output without executing repository code."""
    root = Path(repository_path).expanduser().resolve()
    assets = read_project_assets(root)
    languages = _language_facts(parsed_report)
    source_files = parsed_report.get("files", [])
    if not isinstance(source_files, list):
        source_files = []
    has_tests = _has_tests(root, source_files)
    manifests = analyze_manifests(assets.files, languages, has_tests)
    environment_variables = detect_environment_variables(
        root,
        source_files,
        assets.files,
        assets.env_template_variables,
    )
    external_services = _services_from_environment(
        manifests.external_services,
        environment_variables,
    )
    missing = list(manifests.missing_information)
    if assets.skipped_files:
        missing.append(
            f"{len(assets.skipped_files)} setup file(s) could not be inspected because of size, limits, or encoding."
        )
    if not environment_variables:
        missing.append(
            "No environment-variable names were found; verify configuration requirements manually."
        )
    if not manifests.frameworks:
        missing.append("No framework could be confirmed from recognized manifests.")
    setup_adapter_languages = {
        "csharp",
        "go",
        "java",
        "javascript",
        "php",
        "python",
        "ruby",
        "rust",
        "tsx",
        "typescript",
    }
    other_languages = sorted(
        language.name
        for language in languages
        if language.name.casefold() not in setup_adapter_languages
    )
    if other_languages:
        missing.append(
            "Language-specific setup detection is not implemented for "
            f"{', '.join(other_languages)}; only repository metadata and documented commands are reported."
        )
    installation_steps = list(manifests.installation_steps)
    configuration_steps = _configuration_steps(environment_variables, external_services)
    platform_guides = _platform_guides(
        languages,
        manifests,
        environment_variables,
        assets.env_template_variables,
    )
    troubleshooting = _troubleshooting(
        languages,
        manifests,
        environment_variables,
        external_services,
        assets.env_template_variables,
    )
    docker = DockerSetup(
        available=manifests.docker_available,
        compose_available=manifests.compose_available,
        commands=manifests.docker_commands,
        evidence=Evidence(
            "verified" if manifests.docker_available else "missing",
            source=next(
                (
                    command.evidence.source
                    for command in manifests.docker_commands
                    if command.evidence.source
                ),
                None,
            ),
            note=(
                "Docker configuration was found; image builds and services were not run."
                if manifests.docker_available
                else "No Dockerfile or Compose configuration was found."
            ),
        ),
    )
    return SetupGuide(
        schema_version=1,
        repository=repository_name or root.name,
        languages=languages,
        frameworks=manifests.frameworks,
        runtimes=manifests.runtimes,
        package_managers=manifests.package_managers,
        dependencies=manifests.dependencies,
        prerequisites=manifests.prerequisites,
        installation_steps=tuple(installation_steps),
        configuration_steps=tuple(configuration_steps),
        environment_variables=environment_variables,
        env_example=safe_env_example(environment_variables),
        external_services=external_services,
        commands=manifests.commands,
        docker=docker,
        platform_guides=platform_guides,
        troubleshooting=troubleshooting,
        missing_information=tuple(dict.fromkeys(missing)),
    )


def _language_facts(parsed_report: dict[str, Any]) -> tuple[GuideFact, ...]:
    language_counts = parsed_report.get("language_counts", {})
    if not isinstance(language_counts, dict):
        return ()
    return tuple(
        GuideFact(
            name=language,
            value=(
                f"{details.get('discovered', 0)} source file(s)"
                + (
                    f"; Tree-sitter unavailable for {details.get('unsupported', 0)}"
                    if details.get("unsupported", 0)
                    else ""
                )
            ),
            evidence=Evidence(
                "inferred",
                source="repository file extensions",
                note=(
                    "Language is inferred from filenames, not compiler-verified. "
                    f"{details.get('unsupported', 0)} file(s) have no registered Tree-sitter grammar."
                ),
            ),
        )
        for language, details in sorted(language_counts.items())
        if isinstance(language, str) and isinstance(details, dict)
    )


def _has_tests(root: Path, source_files: list[dict[str, Any]]) -> bool:
    if (root / "tests").is_dir() or (root / "test").is_dir():
        return True
    return any(
        isinstance(file.get("path") or file.get("file_path"), str)
        and any(
            part.casefold() in {"tests", "test"}
            for part in Path(file.get("path") or file.get("file_path")).parts
        )
        for file in source_files
        if isinstance(file, dict)
    )


def _services_from_environment(
    detected: tuple[GuideFact, ...],
    variables: tuple[EnvironmentVariable, ...],
) -> tuple[GuideFact, ...]:
    services = {service.name: service for service in detected}
    for variable in variables:
        name = variable.name.upper()
        service = None
        if "POSTGRES" in name or "PGHOST" in name:
            service = "PostgreSQL"
        elif "MYSQL" in name:
            service = "MySQL"
        elif "MONGO" in name:
            service = "MongoDB"
        elif "REDIS" in name:
            service = "Redis"
        elif "DATABASE" in name or name.startswith("DB_"):
            service = "Database (engine unspecified)"
        elif "STRIPE" in name:
            service = "Stripe API"
        elif "OPENAI" in name:
            service = "OpenAI API"
        elif name.startswith("AWS_") or "AWS" in name:
            service = "AWS services"
        if service:
            services.setdefault(
                service,
                GuideFact(
                    service,
                    None,
                    Evidence(
                        "inferred",
                        source=variable.evidence.source,
                        note=f"Inferred from the variable name {variable.name}; the service was not contacted.",
                    ),
                ),
            )
    return tuple(services[name] for name in sorted(services))


def _configuration_steps(
    variables: tuple[EnvironmentVariable, ...],
    services: tuple[GuideFact, ...],
) -> tuple[SetupStep, ...]:
    steps: list[SetupStep] = []
    if variables:
        steps.append(
            SetupStep(
                "Configure environment variables",
                "Use the generated blank template below, save it locally as .env, and fill in required values. CACI preserves variable names only and never copies values from env files.",
                (),
                Evidence(
                    "inferred",
                    source="environment variable references and safe env templates",
                    note="Requiredness and defaults may need manual confirmation.",
                ),
            )
        )
    if services:
        service_names = ", ".join(service.name for service in services)
        steps.append(
            SetupStep(
                "Configure external services",
                f"Provide local connection details for detected services: {service_names}. Check the repository documentation for credentials and service-specific setup.",
                (),
                Evidence(
                    "inferred",
                    source="compose services, dependency manifests, or environment variable names",
                    note="Service availability and credentials are not verified.",
                ),
            )
        )
    return tuple(steps)


def _platform_guides(
    languages: tuple[GuideFact, ...],
    manifests: ManifestAnalysis,
    variables: tuple[EnvironmentVariable, ...],
    env_templates: dict[str, tuple[str, ...]],
) -> tuple[PlatformGuide, ...]:
    names = {language.name.casefold() for language in languages}
    template = next(iter(env_templates), None)
    steps_by_platform: dict[str, list[SetupStep]] = {
        "Windows": [],
        "Linux": [],
        "macOS": [],
    }

    for platform, commands in (
        ("Windows", ("py -3 -m venv .venv", r".\.venv\Scripts\Activate.ps1")),
        ("Linux", ("python3 -m venv .venv", "source .venv/bin/activate")),
        ("macOS", ("python3 -m venv .venv", "source .venv/bin/activate")),
    ):
        if "python" in names:
            steps_by_platform[platform].append(
                SetupStep(
                    "Create and activate a virtual environment",
                    "Use an isolated environment before installing Python packages.",
                    commands,
                    Evidence("inferred", source="Python source files"),
                )
            )
        if template:
            copy_command = (
                f"Copy-Item {template} .env" if platform == "Windows" else f"cp {template} .env"
            )
            steps_by_platform[platform].append(
                SetupStep(
                    "Create local configuration",
                    "Copy only the variable-name template, then fill values locally.",
                    (copy_command,),
                    Evidence("verified", source=template),
                )
            )
        elif variables:
            steps_by_platform[platform].append(
                SetupStep(
                    "Create local configuration",
                    "Save the generated blank env template as .env and fill values locally.",
                    (),
                    Evidence("inferred", source="detected environment variable names"),
                )
            )

    for installation in manifests.installation_steps:
        for platform in steps_by_platform:
            steps_by_platform[platform].append(installation)
    for command in manifests.commands:
        if command.phase not in {"development", "production"}:
            continue
        for platform in steps_by_platform:
            steps_by_platform[platform].append(
                SetupStep(
                    f"Run {command.phase} command",
                    command.evidence.note or "Run this repository command.",
                    (_platform_command(command.command, platform),),
                    command.evidence,
                )
            )

    return tuple(
        PlatformGuide(platform, tuple(steps)) for platform, steps in steps_by_platform.items()
    )


def _platform_command(command: str, platform: str) -> str:
    if platform != "Windows":
        if command.startswith(("mvnw ", "gradlew ")):
            return f"./{command}"
        return command
    for wrapper, windows_wrapper in (("mvnw", r".\mvnw.cmd"), ("gradlew", r".\gradlew.bat")):
        if command.startswith(f"{wrapper} "):
            return command.replace(wrapper, windows_wrapper, 1)
    return command


def _troubleshooting(
    languages: tuple[GuideFact, ...],
    manifests: ManifestAnalysis,
    variables: tuple[EnvironmentVariable, ...],
    services: tuple[GuideFact, ...],
    env_templates: dict[str, tuple[str, ...]],
) -> tuple[TroubleshootingItem, ...]:
    items: list[TroubleshootingItem] = []
    runtime_facts = {fact.name: fact for fact in manifests.runtimes}
    for language in languages:
        runtime_name = runtime_name_for_language(language.name)
        runtime = runtime_facts.get(runtime_name) if runtime_name else None
        if runtime is not None and runtime.value is None:
            items.append(
                TroubleshootingItem(
                    f"{runtime.name} version mismatch",
                    "The repository does not pin a compatible runtime version.",
                    f"Check the project's documentation and install a {runtime.name} version compatible with its dependencies.",
                    Evidence("inferred", source=runtime.evidence.source),
                )
            )
    if variables:
        items.append(
            TroubleshootingItem(
                "Application reports missing configuration",
                "One or more environment-variable names are referenced by the project.",
                "Create a local .env from the generated blank template and obtain values from the project owner. Do not copy committed secrets.",
                Evidence("inferred", source="environment variable references"),
            )
        )
    if services:
        items.append(
            TroubleshootingItem(
                "Database or external service connection fails",
                "A detected service may not be running or its local connection settings may be incomplete.",
                "Start the required service, verify the local endpoint, and configure its variables in .env.",
                Evidence("inferred", source="detected service requirements"),
            )
        )
    if "python" in {language.name.casefold() for language in languages}:
        items.append(
            TroubleshootingItem(
                "PowerShell blocks virtual-environment activation",
                "Windows execution policy may prevent running the activation script.",
                "Use the Python launcher directly with .venv\\Scripts\\python.exe, or follow your organization's PowerShell policy guidance.",
                Evidence("inferred", source="Windows Python setup"),
            )
        )
    if manifests.docker_available:
        items.append(
            TroubleshootingItem(
                "Docker command cannot connect to the daemon",
                "Docker Desktop or the Docker service may not be running.",
                "Start Docker and retry; CACI does not start containers while generating this guide.",
                Evidence("inferred", source="Docker configuration detected"),
            )
        )
    if len(manifests.package_managers) > 1:
        items.append(
            TroubleshootingItem(
                "Dependency resolution differs across machines",
                "Multiple package-manager or lockfile signals were detected.",
                "Use the package manager and lockfile documented for the specific subproject; avoid mixing lockfiles.",
                Evidence("inferred", source="multiple package-manager indicators"),
            )
        )
    return tuple(items)
