from pathlib import Path

import pytest

from store_farm.cli import main
from store_farm.device_ops import (
    CommandResult,
    factory_reset_usb,
    session_options,
    uninstall_remote,
)
from store_farm.models import Device

ROOT = Path(__file__).resolve().parents[1]
DEVICES = ROOT / "config" / "devices.yaml"


def device() -> Device:
    return Device("huawei-p70-cn", "huawei", "SERIAL", "http://127.0.0.1:4723")


def test_reset_requires_confirm():
    assert main(["reset", "--devices", str(DEVICES), "--id", "huawei-p70-cn"]) == 2


def test_reset_requires_a_target():
    assert main(["reset", "--devices", str(DEVICES), "--confirm"]) == 2


def test_reset_rejects_unknown_device():
    code = main(["reset", "--devices", str(DEVICES), "--id", "missing-phone", "--confirm"])
    assert code == 2


def test_uninstall_rejects_invalid_package():
    code = main(["uninstall", "--devices", str(DEVICES), "--package", "not a package"])
    assert code == 2


def test_broadcast_reset_uses_usb_serial():
    calls = []

    def runner(args, timeout=180):
        calls.append(args)
        if args[-1] == "get-state":
            return CommandResult(args, 0, "device\n", "")
        return CommandResult(args, 0, "Broadcast completed: result=0\n", "")

    result = factory_reset_usb(device(), "broadcast", runner)

    assert result.status == "passed"
    assert calls[0] == ["adb", "-s", "SERIAL", "get-state"]
    assert calls[1][:3] == ["adb", "-s", "SERIAL"]
    assert "android.intent.action.FACTORY_RESET" in calls[1]


def test_broadcast_reset_reports_permission_denial():
    def runner(args, timeout=180):
        if args[-1] == "get-state":
            return CommandResult(args, 0, "device\n", "")
        return CommandResult(args, 0, "", "java.lang.SecurityException: Permission Denial")

    result = factory_reset_usb(device(), "broadcast", runner)

    assert result.status == "failed"
    assert "rejected factory reset" in result.message


def test_offline_device_is_not_wiped():
    calls = []

    def runner(args, timeout=180):
        calls.append(args)
        return CommandResult(args, 1, "offline\n", "")

    result = factory_reset_usb(device(), "bootloader", runner)

    assert result.status == "error"
    assert calls == [["adb", "-s", "SERIAL", "get-state"]]


def test_bootloader_reset_wipes_then_reboots():
    calls = []

    def runner(args, timeout=180):
        calls.append(args)
        if args[-1] == "get-state":
            return CommandResult(args, 0, "device\n", "")
        return CommandResult(args, 0, "", "")

    result = factory_reset_usb(device(), "bootloader", runner)

    assert result.status == "passed"
    assert calls == [
        ["adb", "-s", "SERIAL", "get-state"],
        ["adb", "-s", "SERIAL", "reboot", "bootloader"],
        ["fastboot", "-s", "SERIAL", "wait-for-device"],
        ["fastboot", "-s", "SERIAL", "-w"],
        ["fastboot", "-s", "SERIAL", "reboot"],
    ]


def test_remote_uninstall_removes_package_and_closes_session():
    class Driver:
        def __init__(self):
            self.removed = None
            self.closed = False

        def remove_app(self, package):
            self.removed = package
            return True

        def quit(self):
            self.closed = True

    driver = Driver()
    result = uninstall_remote(device(), "com.example.app", lambda _: driver)

    assert result.status == "passed"
    assert driver.removed == "com.example.app"
    assert driver.closed


def test_remote_uninstall_closes_session_after_failure():
    class Driver:
        def __init__(self):
            self.closed = False

        def remove_app(self, package):
            raise RuntimeError("session lost")

        def quit(self):
            self.closed = True

    driver = Driver()
    result = uninstall_remote(device(), "com.example.app", lambda _: driver)

    assert result.status == "error"
    assert driver.closed


def test_uninstall_session_does_not_launch_an_app():
    pytest.importorskip("appium")
    capabilities = session_options(device()).to_capabilities()
    assert capabilities["appium:udid"] == "SERIAL"
    assert capabilities["appium:noReset"] is True
    assert capabilities["appium:autoLaunch"] is False
    assert "appium:appPackage" not in capabilities


def test_remove_app_false_is_a_failure():
    class Driver:
        def remove_app(self, package):
            return False

        def quit(self):
            pass

    result = uninstall_remote(device(), "com.example.app", lambda _: Driver())
    assert result.status == "failed"


def test_connected_serials_keeps_only_ready_devices():
    from store_farm.device_ops import connected_serials

    def runner(args, timeout=180):
        assert args == ["adb", "devices"]
        text = "List of devices attached\nSERIAL1\tdevice\nSERIAL2\tunauthorized\nSERIAL3\toffline\n"
        return CommandResult(args, 0, text, "")

    assert connected_serials(runner) == {"SERIAL1"}


def test_adb_uninstall_treats_missing_package_as_done():
    from store_farm.device_ops import uninstall_package

    def runner(args, timeout=180):
        assert args[-3:] == ["pm", "path", "com.example.app"]
        return CommandResult(args, 1, "", "not found")

    result = uninstall_package(device(), "com.example.app", runner)
    assert result.status == "passed"
    assert "not installed" in result.message


def test_adb_uninstall_removes_installed_package():
    from store_farm.device_ops import uninstall_package

    def runner(args, timeout=180):
        if "path" in args:
            return CommandResult(args, 0, "package:/data/app/com.example.app\n", "")
        assert args[-2:] == ["uninstall", "com.example.app"]
        return CommandResult(args, 0, "Success\n", "")

    result = uninstall_package(device(), "com.example.app", runner)
    assert result.status == "passed"


def test_cli_uninstall_uses_selected_device(monkeypatch: pytest.MonkeyPatch):
    seen = []

    def fake_uninstall(device, package):
        seen.append((device.id, package))
        from store_farm.models import ActionResult

        return ActionResult(device.id, "uninstall", "passed", f"uninstalled {package}")

    monkeypatch.setattr("store_farm.cli.uninstall_remote", fake_uninstall)
    code = main([
        "uninstall",
        "--devices",
        str(ROOT / "config" / "devices.example.yaml"),
        "--id",
        "xiaomi-14-cn",
        "--package",
        "com.example.app",
    ])

    assert code == 0
    assert seen == [("xiaomi-14-cn", "com.example.app")]
