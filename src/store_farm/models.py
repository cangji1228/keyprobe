from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class Device:
    id: str
    manufacturer: str
    udid: str
    appium_url: str
    platform_version: str | None = None
    capabilities: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Selector:
    by: str
    value: str


@dataclass(frozen=True)
class ExpectedApp:
    title: str
    match: str = "exact"
    developer: str | None = None
    max_rank: int | None = None


@dataclass(frozen=True)
class SearchCase:
    id: str
    keyword: str
    min_results: int = 1
    allow_sponsored: bool = False
    expected_apps: tuple[ExpectedApp, ...] = ()


@dataclass(frozen=True)
class Campaign:
    package: str
    install_keyword: str
    app_title: str
    not_installed_label: str
    installed_label: str
    install_timeout: int = 300


@dataclass
class CaseResult:
    device_id: str
    manufacturer: str
    case_id: str
    status: str
    message: str
    results: list[dict] = field(default_factory=list)
    artifacts: dict[str, str] = field(default_factory=dict)
    retries: int = 0

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class ActionResult:
    device_id: str
    action: str
    status: str
    message: str
    retries: int = 0

    def as_dict(self) -> dict:
        return asdict(self)
