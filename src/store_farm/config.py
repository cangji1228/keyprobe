from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from .device_ops import validate_package
from .models import Campaign, Device, ExpectedApp, SearchCase, Selector


def read_yaml(path: str | Path) -> dict[str, Any]:
    with Path(path).open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_devices(path: str | Path) -> tuple[int, list[Device]]:
    data = read_yaml(path)
    return int(data.get("max_workers", 5)), [Device(**item) for item in data["devices"]]


def select_devices(path: str | Path, device_ids: list[str] | None) -> list[Device]:
    _, devices = load_devices(path)
    if not device_ids:
        return devices
    found = {item.id: item for item in devices}
    missing = [item for item in device_ids if item not in found]
    if missing:
        raise KeyError("unknown device id: " + ", ".join(missing))
    return [found[item] for item in device_ids]


def load_campaign(path: str | Path) -> Campaign:
    raw = read_yaml(path).get("campaign") or {}
    if not raw:
        raise KeyError("campaign block is missing")
    return Campaign(
        package=validate_package(str(raw["package"])),
        install_keyword=str(raw["install_keyword"]),
        app_title=str(raw["app_title"]),
        not_installed_label=str(raw["not_installed_label"]),
        installed_label=str(raw["installed_label"]),
        install_timeout=int(raw.get("install_timeout", 300)),
    )


def load_cases(path: str | Path) -> list[SearchCase]:
    cases = []
    for item in read_yaml(path)["cases"]:
        apps = tuple(ExpectedApp(**app) for app in item.pop("expected_apps", []))
        cases.append(SearchCase(**item, expected_apps=apps))
    return cases


def store_config(path: str | Path, manufacturer: str) -> dict[str, Any]:
    data = read_yaml(path)["stores"]
    if manufacturer not in data:
        raise KeyError(f"No store profile for manufacturer: {manufacturer}")
    return data[manufacturer]


def selector(value: dict[str, str]) -> Selector:
    return Selector(**value)
