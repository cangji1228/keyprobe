from xml.etree import ElementTree as ET

from store_farm.device_ops import CommandResult
from store_farm.models import Device
from store_farm.oaid import (
    OaidProfile,
    _start_command,
    load_oaid_profiles,
    parse_provider_value,
    reset_oaid,
)

ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]


def device() -> Device:
    return Device("xiaomi", "xiaomi", "SERIAL", "http://127.0.0.1:4723")


def profile() -> OaidProfile:
    return OaidProfile(
        "xiaomi",
        "com.miui.securitycenter/com.miui.idprovider.ui.OAIDSettingsActivity",
        "content://com.miui.idprovider/oaid",
        "uniform_id",
        ("重置虚拟身份ID",),
        ("确定", "重置"),
    )


def test_parser_reads_the_live_provider_rows():
    xiaomi = "Row: 0 uniform_id=5fd1c1826a7661f4"
    vivo = "Row: 0 id=0, key=OAID, value=288b8fe7f5dcfa084f6444a528d58c20374ed9176bb184a0c696b7b11aa5f3c4"
    assert parse_provider_value(xiaomi, "uniform_id") == "5fd1c1826a7661f4"
    assert parse_provider_value(vivo, "value").startswith("288b8fe7")
    assert parse_provider_value("Row: 0 uniform_id=null", "uniform_id") is None


def test_checked_profiles_match_the_phones_on_the_desk():
    profiles = load_oaid_profiles(ROOT / "config" / "oaid.yaml")
    assert profiles["xiaomi"].component.endswith("OAIDSettingsActivity")
    assert profiles["xiaomi"].read_field == "uniform_id"
    assert profiles["vivo"].component.endswith("AdAndPrivacyActivityForOsTwo")
    assert profiles["vivo"].read_uri.endswith("/OAID")
    assert profiles["oppo"].component == ""
    assert profiles["huawei"].component == ""


def test_vivo_component_is_quoted_for_the_device_shell():
    command = _start_command("SERIAL", "com.android.settings/.Settings$AdAndPrivacyActivityForOsTwo")
    assert command[-1] == "am start -n 'com.android.settings/.Settings$AdAndPrivacyActivityForOsTwo'"


def test_locked_screen_does_not_open_settings():
    calls = []

    def runner(args, timeout=180):
        calls.append(args)
        return CommandResult(args, 0, "mDreamingLockscreen=true\n", "")

    result = reset_oaid(device(), profile(), runner=runner, pause=lambda _seconds: None)

    assert result.status == "failed"
    assert "屏幕锁定" in result.message
    assert all("am start" not in " ".join(item) for item in calls)


def test_reset_passes_only_when_the_value_changes():
    values = iter(["Row: 0 uniform_id=aaa", "Row: 0 uniform_id=bbb"])
    taps = []
    page = ET.fromstring(
        '<hierarchy><node text="重置虚拟身份ID" bounds="[10,20][110,80]" />'
        '<node text="确定" bounds="[10,200][90,240]" /></hierarchy>'
    )

    def runner(args, timeout=180):
        if "dumpsys" in args:
            return CommandResult(args, 0, "mDreamingLockscreen=false\n", "")
        if "content" in args:
            return CommandResult(args, 0, next(values), "")
        return CommandResult(args, 0, "", "")

    result = reset_oaid(device(), profile(), runner=runner, dump=lambda _udid: page, tap=lambda _udid, x, y: taps.append((x, y)), pause=lambda _seconds: None)

    assert result.status == "passed"
    assert taps == [(60, 50), (50, 220)]


def test_reset_fails_when_the_value_stays_the_same():
    page = ET.fromstring('<hierarchy><node text="重置虚拟身份ID" bounds="[10,20][110,80]" /></hierarchy>')

    def runner(args, timeout=180):
        if "dumpsys" in args:
            return CommandResult(args, 0, "mDreamingLockscreen=false\n", "")
        if "content" in args:
            return CommandResult(args, 0, "Row: 0 uniform_id=aaa", "")
        return CommandResult(args, 0, "", "")

    result = reset_oaid(device(), profile(), runner=runner, dump=lambda _udid: page, tap=lambda *_args: None, pause=lambda _seconds: None)

    assert result.status == "failed"
    assert "没有变化" in result.message


def test_unverified_vendor_is_not_guessed():
    empty = OaidProfile("oppo", "", "", "value", (), (), "公开路径还没在真机核对")

    def runner(args, timeout=180):
        raise AssertionError(args)

    result = reset_oaid(device(), empty, runner=runner)
    assert result.status == "failed"
    assert "没在真机核对" in result.message
