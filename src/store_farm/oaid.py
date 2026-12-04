from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from .config import read_yaml
from .device_ops import CommandResult, adb_command, run_command
from .models import ActionResult, Device
from .ui_xml import label_of, point_in_bounds, visible

COMPONENT = re.compile(r"^[A-Za-z0-9_./$]+$")
FIELD_VALUE = re.compile(r"(?:^|[\s,])(?P<field>[A-Za-z0-9_]+)=(?P<value>[^\s,]+)")


@dataclass(frozen=True)
class OaidProfile:
    manufacturer: str
    component: str
    read_uri: str
    read_field: str
    reset_labels: tuple[str, ...]
    confirm_labels: tuple[str, ...]
    note: str = ""


def load_oaid_profiles(path: str | Path) -> dict[str, OaidProfile]:
    raw = read_yaml(path).get("manufacturers") or {}
    profiles = {}
    for name, item in raw.items():
        profiles[name] = OaidProfile(
            manufacturer=name,
            component=str(item.get("component") or ""),
            read_uri=str(item.get("read_uri") or ""),
            read_field=str(item.get("read_field") or "value"),
            reset_labels=tuple(item.get("reset_labels") or ()),
            confirm_labels=tuple(item.get("confirm_labels") or ("确定", "重置")),
            note=str(item.get("note") or "").strip(),
        )
    return profiles


def parse_provider_value(output: str, field: str) -> str | None:
    for match in FIELD_VALUE.finditer(output):
        if match.group("field") != field:
            continue
        value = match.group("value").strip()
        if value and value.casefold() not in {"null", "none"}:
            return value
    return None


def screen_locked(dump: str) -> bool:
    return "mDreamingLockscreen=true" in dump or "mShowingLockscreen=true" in dump


def find_labeled_point(root: ET.Element, labels: tuple[str, ...]) -> tuple[int, int] | None:
    nodes = [item for item in root.iter("node") if visible(item)]
    for label in labels:
        for node in nodes:
            if label_of(node) == label:
                return point_in_bounds(node.get("bounds") or "", 0.5)
    return None


def _start_command(udid: str, component: str) -> list[str]:
    if not COMPONENT.fullmatch(component):
        raise ValueError(f"invalid settings component: {component}")
    # 单引号留给设备端 shell。vivo 的内部类名带 $，不引用会被展开成空变量。
    return adb_command(udid, "shell", f"am start -n '{component}'")


def _read(udid: str, profile: OaidProfile, runner) -> str | None:
    if not profile.read_uri:
        return None
    result = runner(adb_command(udid, "shell", "content", "query", "--uri", profile.read_uri))
    return parse_provider_value(f"{result.stdout}\n{result.stderr}", profile.read_field)


def _home(udid: str, runner) -> None:
    runner(adb_command(udid, "shell", "input", "keyevent", "KEYCODE_HOME"))


def reset_oaid(
    device: Device,
    profile: OaidProfile,
    runner=run_command,
    dump: Callable[[str], ET.Element] | None = None,
    tap: Callable[[str, int, int], None] | None = None,
    pause: Callable[[float], None] | None = None,
) -> ActionResult:
    if not profile.component:
        detail = profile.note or f"no checked OAID reset entry for {profile.manufacturer}"
        return ActionResult(device.id, "reset-oaid", "failed", detail)
    if dump is None or tap is None:
        from .runner import adb_tap, hierarchy

        dump = dump or hierarchy
        tap = tap or adb_tap
    if pause is None:
        from time import sleep

        pause = sleep
    opened = False
    try:
        window = runner(adb_command(device.udid, "shell", "dumpsys", "window"))
        if screen_locked(f"{window.stdout}\n{window.stderr}"):
            return ActionResult(device.id, "reset-oaid", "failed", "屏幕锁定，无法打开 OAID 重置页")
        before = _read(device.udid, profile, runner)
        if not before:
            return ActionResult(device.id, "reset-oaid", "failed", "读取重置前的 OAID 失败")
        started = runner(_start_command(device.udid, profile.component))
        opened = True
        if started.returncode != 0:
            return ActionResult(device.id, "reset-oaid", "failed", f"打开重置页失败: {_detail(started)}")
        pause(2)
        point = find_labeled_point(dump(device.udid), profile.reset_labels)
        if point is None:
            return ActionResult(device.id, "reset-oaid", "failed", "页面上没有找到重置入口")
        tap(device.udid, point[0], point[1])
        pause(1.5)
        confirm = find_labeled_point(dump(device.udid), profile.confirm_labels)
        if confirm is not None:
            tap(device.udid, confirm[0], confirm[1])
            pause(1.5)
        after = _read(device.udid, profile, runner)
        if after and after != before:
            return ActionResult(device.id, "reset-oaid", "passed", "OAID 已变化")
        return ActionResult(device.id, "reset-oaid", "failed", "OAID 没有变化")
    except Exception as exc:
        return ActionResult(device.id, "reset-oaid", "error", f"{type(exc).__name__}: {exc}")
    finally:
        if opened:
            try:
                _home(device.udid, runner)
            except Exception:
                pass


def _detail(result: CommandResult) -> str:
    text = "\n".join(part.strip() for part in (result.stdout, result.stderr) if part and part.strip())
    return text or f"adb exited {result.returncode}"
