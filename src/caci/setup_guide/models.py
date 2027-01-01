"""Structured, evidence-aware setup guide data models."""

from dataclasses import dataclass
from typing import Literal

EvidenceStatus = Literal["verified", "inferred", "missing"]


@dataclass(frozen=True)
class Evidence:
    status: EvidenceStatus
    source: str | None = None
    note: str | None = None


@dataclass(frozen=True)
class GuideFact:
    name: str
    value: str | None
    evidence: Evidence


@dataclass(frozen=True)
class Dependency:
    name: str
    version: str | None
    scope: str
    source: str
    evidence: Evidence


@dataclass(frozen=True)
class EnvironmentVariable:
    name: str
    required: bool | None
    is_secret: bool
    evidence: Evidence


@dataclass(frozen=True)
class GuideCommand:
    phase: str
    command: str
    evidence: Evidence
    detail: str | None = None
    platform: str | None = None


@dataclass(frozen=True)
class SetupStep:
    title: str
    description: str
    commands: tuple[str, ...]
    evidence: Evidence


@dataclass(frozen=True)
class PlatformGuide:
    platform: str
    steps: tuple[SetupStep, ...]


@dataclass(frozen=True)
class DockerSetup:
    available: bool
    compose_available: bool
    commands: tuple[GuideCommand, ...]
    evidence: Evidence


@dataclass(frozen=True)
class TroubleshootingItem:
    issue: str
    likely_cause: str
    resolution: str
    evidence: Evidence


@dataclass(frozen=True)
class SetupGuide:
    schema_version: int
    repository: str
    languages: tuple[GuideFact, ...]
    frameworks: tuple[GuideFact, ...]
    runtimes: tuple[GuideFact, ...]
    package_managers: tuple[GuideFact, ...]
    dependencies: tuple[Dependency, ...]
    prerequisites: tuple[GuideCommand, ...]
    installation_steps: tuple[SetupStep, ...]
    configuration_steps: tuple[SetupStep, ...]
    environment_variables: tuple[EnvironmentVariable, ...]
    env_example: str
    external_services: tuple[GuideFact, ...]
    commands: tuple[GuideCommand, ...]
    docker: DockerSetup
    platform_guides: tuple[PlatformGuide, ...]
    troubleshooting: tuple[TroubleshootingItem, ...]
    missing_information: tuple[str, ...]
