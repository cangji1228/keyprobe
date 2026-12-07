from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass

from .models import ActionResult, Device

PACKAGE_NAME = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_]*)(?:\.[A-Za-z_][A-Za-z0-9_]*)+$")
FACTORY_RESET_ARGS = (
    "shell",
    "am",
    "broadcast",
    "-a",
    "android.intent.action.FACTORY_RESET",
    "-p",
    "android",
)


@dataclass
class CommandResult:
    args: list[str]
    returncode: int
    stdout: str
    stderr: str


def adb_command(udid: str, *args: str) -> list[str]:
    return ["adb", "-s", udid, *args]


def fastboot_command(udid: str, *args: str) -> list[str]:
    return ["fastboot", "-s", udid, *args]


def run_command(args: list[str], timeout: int = 180) -> CommandResult:
    try:
        completed = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError:
        return CommandResult(args, 127, "", f"command not found: {args[0]}")
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout or ""
        stderr = exc.stderr or ""
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", "replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", "replace")
        return CommandResult(args, 124, stdout, stderr or f"timed out after {timeout}s")
    return CommandResult(args, completed.returncode, completed.stdout, completed.stderr)


def validate_package(package: str) -> str:
    if not PACKAGE_NAME.fullmatch(package):
        raise ValueError(f"invalid Android package name: {package}")
    return package


def _output(result: CommandResult) -> str:
    return "\n".join(part.strip() for part in (result.stdout, result.stderr) if part and part.strip())


def _online(result: CommandResult) -> bool:
    return result.returncode == 0 and result.stdout.strip() == "device"


def broadcast_accepted(result: CommandResult) -> tuple[bool, str]:
    text = _output(result)
    lowered = text.casefold()
    if result.returncode != 0 or "securityexception" in lowered or "permission denial" in lowered:
        detail = text or f"adb exited {result.returncode}"
        return False, f"device rejected factory reset: {detail}"
    if "result=0" in lowered:
        return True, "factory reset broadcast accepted"
    return False, text or "factory reset broadcast was not accepted"


def factory_reset_usb(device: Device, method: str, runner=run_command) -> ActionResult:
    state = runner(adb_command(device.udid, "get-state"))
    if not _online(state):
        detail = _output(state) or "device is not in the adb device state"
        return ActionResult(device.id, "factory-reset", "error", f"USB device is not online: {detail}")
    if method == "broadcast":
        completed = runner(adb_command(device.udid, *FACTORY_RESET_ARGS))
        ok, message = broadcast_accepted(completed)
        return ActionResult(device.id, "factory-reset", "passed" if ok else "failed", message)
    if method == "bootloader":
        return _factory_reset_bootloader(device, runner)
    return ActionResult(device.id, "factory-reset", "error", f"unknown factory reset method: {method}")


def _factory_reset_bootloader(device: Device, runner) -> ActionResult:
    steps = (
        adb_command(device.udid, "reboot", "bootloader"),
        fastboot_command(device.udid, "wait-for-device"),
        fastboot_command(device.udid, "-w"),
        fastboot_command(device.udid, "reboot"),
    )
    for command in steps:
        completed = runner(command)
        if completed.returncode != 0 or "FAILED" in _output(completed):
            return ActionResult(device.id, "factory-reset", "failed", _output(completed) or f"command failed: {' '.join(command)}")
    return ActionResult(device.id, "factory-reset", "passed", "userdata wiped over USB fastboot and device rebooted")


def session_options(device: Device):
    from appium.options.android import UiAutomator2Options

    options = UiAutomator2Options()
    options.platform_name = "Android"
    options.udid = device.udid
    options.no_reset = True
    options.new_command_timeout = 120
    options.set_capability("appium:autoLaunch", False)
    return options


def open_session(device: Device):
    from appium import webdriver

    return webdriver.Remote(device.appium_url, options=session_options(device))


def connected_serials(runner=run_command) -> set[str]:
    result = runner(["adb", "devices"])
    found = set()
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            found.add(parts[0])
    return found


def device_connected(udid: str, runner=run_command) -> bool:
    return udid in connected_serials(runner)


def package_installed(udid: str, package: str, runner=run_command) -> bool:
    package = validate_package(package)
    result = runner(adb_command(udid, "shell", "pm", "path", package))
    return result.returncode == 0 and "package:" in result.stdout


def uninstall_package(device: Device, package: str, runner=run_command) -> ActionResult:
    package = validate_package(package)
    if not package_installed(device.udid, package, runner):
        return ActionResult(device.id, "uninstall", "passed", f"{package} is not installed")
    attempts = (
        adb_command(device.udid, "uninstall", package),
        adb_command(device.udid, "shell", "pm", "uninstall", "--user", "0", package),
    )
    last = ""
    for command in attempts:
        result = runner(command)
        last = _output(result) or f"adb exited {result.returncode}"
        if result.returncode == 0 and "success" in last.casefold():
            return ActionResult(device.id, "uninstall", "passed", f"uninstalled {package}")
    return ActionResult(device.id, "uninstall", "failed", last)


def uninstall_remote(device: Device, package: str, session_factory=open_session) -> ActionResult:
    package = validate_package(package)
    driver = None
    try:
        driver = session_factory(device)
        removed = driver.remove_app(package)
        if removed is False:
            return ActionResult(device.id, "uninstall", "failed", f"{package} was not removed")
        return ActionResult(device.id, "uninstall", "passed", f"uninstalled {package}")
    except Exception as exc:
        return ActionResult(device.id, "uninstall", "error", f"{type(exc).__name__}: {exc}")
    finally:
        if driver:
            driver.quit()
