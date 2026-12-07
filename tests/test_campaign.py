import json
from pathlib import Path

from PIL import Image

from store_farm.campaign import run_campaign
from store_farm.cli import main
from store_farm.config import load_campaign
from store_farm.mail import MailConfig
from store_farm.models import (
    ActionResult,
    Campaign,
    CaseResult,
    Device,
    ExpectedApp,
    SearchCase,
)
from store_farm.oaid import OaidProfile
from store_farm.vision import VisionVerdict

ROOT = Path(__file__).resolve().parents[1]


def devices():
    return [
        Device("xiaomi", "xiaomi", "SERIAL1", "http://127.0.0.1:4723"),
        Device("vivo", "vivo", "SERIAL2", "http://127.0.0.1:4723"),
    ]


def campaign() -> Campaign:
    return Campaign("com.sohu.sohuvideo", "搜狐视频", "搜狐视频", "未安装搜狐视频APP", "已安装搜狐视频APP", 30)


def case() -> SearchCase:
    return SearchCase("search", "关注流", expected_apps=(ExpectedApp("搜狐视频", match="contains", max_rank=10),))


def profiles():
    return {
        "xiaomi": OaidProfile("xiaomi", "com.example/.A", "content://oaid", "value", ("重置",), ("确定",)),
        "vivo": OaidProfile("vivo", "com.example/.B", "content://oaid", "value", ("重置",), ("确定",)),
    }


def test_campaign_config_uses_installed_label_for_the_second_shot():
    loaded = load_campaign(ROOT / "config" / "cases.yaml")
    assert loaded.package == "com.sohu.sohuvideo"
    assert loaded.not_installed_label == "未安装搜狐视频APP"
    assert loaded.installed_label == "已安装搜狐视频APP"


def test_verify_runs_both_phases_then_mail_then_oaid(tmp_path: Path, monkeypatch):
    log = []
    marks = []

    def uninstall(device, package):
        log.append(f"{device.id}:uninstall")
        return ActionResult(device.id, "uninstall", "passed", "absent")

    def search(device, case, stores_path, output, phase):
        log.append(f"{device.id}:search:{phase}")
        folder = output / device.id / phase / case.id
        folder.mkdir(parents=True, exist_ok=True)
        shot = folder / "screen.png"
        Image.new("RGB", (80, 40), "white").save(shot)
        status = "failed" if device.id == "vivo" and phase == "installed" else "passed"
        message = "ok" if status == "passed" else "rank too low"
        return CaseResult(
            device.id,
            device.manufacturer,
            case.id,
            status,
            message,
            [{"rank": 1, "title": "搜狐视频", "developer": "", "sponsored": False}],
            {"screenshot": str(shot), "page_source": str(folder / "page.xml")},
        )

    def install(device, stores_path, keyword, app_title, package, timeout):
        log.append(f"{device.id}:install:{keyword}")
        return ActionResult(device.id, "install", "passed", "installed")

    def reset(device, profile):
        log.append(f"{device.id}:oaid")
        return ActionResult(device.id, "reset-oaid", "passed", "OAID 已变化")

    sent = []

    def notify(config, subject, body, images=None, output=None):
        sent.append((subject, body, list(images or [])))
        log.append(f"mail:{subject}")
        return ActionResult("-", "mail", "passed", "sent")

    monkeypatch.setattr("store_farm.campaign.apply_watermark", lambda path, line: marks.append(line))
    code = run_campaign(
        devices(),
        [case()],
        campaign(),
        "stores.yaml",
        tmp_path,
        profiles(),
        MailConfig(host="smtp.example.com", sender="a@b.c", recipients=("x@y.z",)),
        workers=1,
        today="2026-12-03",
        search=search,
        install=install,
        uninstall=uninstall,
        reset=reset,
        notify=notify,
        installed_check=lambda udid, package: False,
        connected_check=lambda udid: True,
    )

    assert code == 0
    assert log == [
        "xiaomi:search:not-installed",
        "xiaomi:install:搜狐视频",
        "xiaomi:search:installed",
        "vivo:search:not-installed",
        "vivo:install:搜狐视频",
        "vivo:search:installed",
        "mail:2026-12-03渠道“关注流”测试结果",
    ]
    assert "xiaomi:oaid" not in log
    assert "vivo:oaid" not in log
    assert marks == [
        "xiaomi · 未安装搜狐视频APP · 2026-12-03",
        "xiaomi · 已安装搜狐视频APP · 2026-12-03",
        "vivo · 未安装搜狐视频APP · 2026-12-03",
        "vivo · 已安装搜狐视频APP · 2026-12-03",
    ]
    report = (tmp_path / "mail-report.md").read_text(encoding="utf-8")
    assert "日期： 2026-12-03" in report
    assert "测试结果： 全部通过" in report
    assert "1. xiaomi 未安装：通过，“搜狐视频” 在首页第 1 位。" in report
    assert "2. xiaomi 已安装：通过，“搜狐视频” 在首页第 1 位。" in report
    assert "3. vivo 未安装：通过，“搜狐视频” 在首页第 1 位。" in report
    assert "4. vivo 已安装：通过，“搜狐视频” 不在首页。" in report
    assert "![xiaomi-not-installed](xiaomi-not-installed.png)" in report
    assert "![vivo-installed](vivo-installed.png)" in report
    assert sent[0][0] == "2026-12-03渠道“关注流”测试结果"
    assert len(sent) == 1
    assert len(sent[0][2]) == 4
    assert not (tmp_path / "mail-oaid.md").exists()
    summary = json.loads((tmp_path / "campaign.json").read_text(encoding="utf-8"))
    assert summary["devices"][0]["phases"][2]["message"] == "passed 首页第1位"
    assert summary["devices"][0]["order"] == ["not-installed", "installed"]


def test_install_error_is_counted_apart_from_a_failed_search(tmp_path: Path):
    def search(device, case, stores_path, output, phase):
        return CaseResult(device.id, device.manufacturer, case.id, "failed", "expected app not found: 搜狐视频")

    code = run_campaign(
        [devices()[1]],
        [case()],
        campaign(),
        "stores.yaml",
        tmp_path,
        profiles(),
        MailConfig(),
        today="2026-12-03",
        search=search,
        install=lambda *args: ActionResult("vivo", "install", "error", "RuntimeError: search entry not on screen"),
        uninstall=lambda *args: ActionResult("vivo", "uninstall", "passed", "absent"),
        notify=lambda *args, **kwargs: ActionResult("-", "mail", "skipped", "mail is not configured"),
        installed_check=lambda udid, package: False,
        connected_check=lambda udid: True,
    )

    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    campaign_report = json.loads((tmp_path / "campaign.json").read_text(encoding="utf-8"))
    report = (tmp_path / "mail-report.md").read_text(encoding="utf-8")
    assert code == 1
    assert campaign_report["devices"][0]["status"] == "error"
    assert summary["passed"] == 0
    assert summary["failed"] == 1
    assert summary["errors"] == 1
    assert summary["total"] == 2
    assert summary["results"][0]["status"] == "failed"
    assert summary["results"][1]["status"] == "error"
    assert "测试结果： 通过0 个，失败1 个，错误1 个" in report
    assert "vivo 未安装：失败，“搜狐视频” 不在首页，重试2次，均失败" in report
    assert "vivo 已安装：错误，安装未完成，未再次搜索，重试2次，均出错" in report


def test_search_error_is_not_reported_as_a_homepage_miss(tmp_path: Path):
    def search(device, case, stores_path, output, phase):
        return CaseResult(device.id, device.manufacturer, case.id, "error", "RuntimeError: device '10AG8E0AYL003KR' not found")

    code = run_campaign(
        [devices()[1]],
        [case()],
        campaign(),
        "stores.yaml",
        tmp_path,
        profiles(),
        MailConfig(),
        today="2026-12-03",
        search=search,
        install=lambda *args: ActionResult("vivo", "install", "failed", "timed out"),
        uninstall=lambda *args: ActionResult("vivo", "uninstall", "passed", "absent"),
        notify=lambda *args, **kwargs: ActionResult("-", "mail", "skipped", "mail is not configured"),
        installed_check=lambda udid, package: False,
        connected_check=lambda udid: True,
    )

    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    report = (tmp_path / "mail-report.md").read_text(encoding="utf-8")
    assert code == 1
    assert summary["failed"] == 0
    assert summary["errors"] == 1
    assert summary["results"][0]["status"] == "error"
    assert "测试结果： 通过0 个，失败1 个，错误1 个" in report
    assert "vivo 未安装：错误，手机连接失败，请手动连接手机后测试，重试2次，均出错" in report
    assert "不在首页" not in report


def test_install_failure_skips_the_installed_search(tmp_path: Path):
    log = []

    def search(device, case, stores_path, output, phase):
        log.append(phase)
        return CaseResult(device.id, device.manufacturer, case.id, "passed", "ok", [{"rank": 2, "title": "搜狐视频", "developer": "", "sponsored": False}])

    code = run_campaign(
        [devices()[0]],
        [case()],
        campaign(),
        "stores.yaml",
        tmp_path,
        profiles(),
        MailConfig(),
        workers=1,
        today="2026-12-03",
        search=search,
        install=lambda *args: ActionResult("xiaomi", "install", "failed", "timed out"),
        uninstall=lambda *args: ActionResult("xiaomi", "uninstall", "passed", "absent"),
        reset=lambda *args: ActionResult("xiaomi", "reset-oaid", "passed", "OAID 已变化"),
        notify=lambda *args, **kwargs: ActionResult("-", "mail", "skipped", "mail is not configured"),
        installed_check=lambda udid, package: False,
        connected_check=lambda udid: True,
    )

    assert code == 1
    assert log == ["not-installed"]
    report = (tmp_path / "mail-report.md").read_text(encoding="utf-8")
    assert "测试结果： 通过1 个，失败1 个" in report
    assert "1. xiaomi 未安装：通过，“搜狐视频” 在首页第 2 位。" in report
    assert "2. xiaomi 已安装：失败，安装未完成，未再次搜索，重试2次，均失败" in report


def test_screenshot_model_overrides_a_driver_error_when_the_app_is_visible(tmp_path: Path):
    def search(device, case, stores_path, output, phase):
        folder = output / device.id / phase / case.id
        folder.mkdir(parents=True, exist_ok=True)
        shot = folder / "screen.png"
        Image.new("RGB", (80, 40), "white").save(shot)
        return CaseResult(
            device.id,
            device.manufacturer,
            case.id,
            "error",
            "WebDriverException: socket hang up",
            [],
            {"screenshot": str(shot)},
        )

    def judge(path, title):
        assert title == "搜狐视频"
        assert Path(path).is_file()
        return VisionVerdict(True, 1, "present")

    code = run_campaign(
        [devices()[0]],
        [case()],
        campaign(),
        "stores.yaml",
        tmp_path,
        profiles(),
        MailConfig(),
        workers=1,
        today="2026-12-03",
        search=search,
        install=lambda *args: ActionResult("xiaomi", "install", "failed", "timed out"),
        uninstall=lambda *args: ActionResult("xiaomi", "uninstall", "passed", "absent"),
        notify=lambda *args, **kwargs: ActionResult("-", "mail", "skipped", "mail is not configured"),
        judge=judge,
        installed_check=lambda udid, package: False,
        connected_check=lambda udid: True,
    )

    assert code == 1
    report = (tmp_path / "mail-report.md").read_text(encoding="utf-8")
    assert "1. xiaomi 未安装：通过，“搜狐视频” 在首页第 1 位。" in report
    saved = json.loads((tmp_path / "xiaomi" / "not-installed" / "search" / "result.json").read_text(encoding="utf-8"))
    assert saved["status"] == "passed"
    assert saved["artifacts"]["vision"] == "present:1"


def test_screenshot_model_failure_is_not_reported_as_missing_from_homepage(tmp_path: Path):
    def search(device, case, stores_path, output, phase):
        folder = output / device.id / phase / case.id
        folder.mkdir(parents=True, exist_ok=True)
        shot = folder / "screen.png"
        Image.new("RGB", (80, 40), "white").save(shot)
        return CaseResult(device.id, device.manufacturer, case.id, "error", "socket hang up", [], {"screenshot": str(shot)})

    code = run_campaign(
        [devices()[0]],
        [case()],
        campaign(),
        "stores.yaml",
        tmp_path,
        profiles(),
        MailConfig(),
        search=search,
        install=lambda *args: ActionResult("xiaomi", "install", "failed", "timed out"),
        uninstall=lambda *args: ActionResult("xiaomi", "uninstall", "passed", "absent"),
        notify=lambda *args, **kwargs: ActionResult("-", "mail", "skipped", "mail is not configured"),
        judge=lambda path, title: VisionVerdict(None, None, "图片模型超时"),
        installed_check=lambda udid, package: False,
        connected_check=lambda udid: True,
    )

    assert code == 1
    report = (tmp_path / "mail-report.md").read_text(encoding="utf-8")
    assert "1. xiaomi 未安装：失败，截图未能判定，重试2次，均失败" in report
    assert "不在首页" not in report.split("2. ")[0]


def test_installed_phone_checks_installed_before_uninstalling(tmp_path: Path):
    log = []

    def search(device, case, stores_path, output, phase):
        log.append(f"search:{phase}")
        folder = output / device.id / phase / case.id
        folder.mkdir(parents=True, exist_ok=True)
        shot = folder / "screen.png"
        Image.new("RGB", (80, 40), "white").save(shot)
        return CaseResult(device.id, device.manufacturer, case.id, "passed", "ok", [{"rank": 1, "title": "搜狐视频", "developer": "", "sponsored": False}], {"screenshot": str(shot)})

    def uninstall(device, package):
        log.append("uninstall")
        return ActionResult(device.id, "uninstall", "passed", "removed")

    def install(*args):
        log.append("install")
        return ActionResult("xiaomi", "install", "passed", "installed")

    code = run_campaign(
        [devices()[0]],
        [case()],
        campaign(),
        "stores.yaml",
        tmp_path,
        profiles(),
        MailConfig(),
        search=search,
        install=install,
        uninstall=uninstall,
        notify=lambda *args, **kwargs: ActionResult("-", "mail", "skipped", "mail is not configured"),
        installed_check=lambda udid, package: True,
        connected_check=lambda udid: True,
    )

    assert code == 0
    assert log == ["search:installed", "uninstall", "search:not-installed"]
    report = (tmp_path / "mail-report.md").read_text(encoding="utf-8")
    assert "1. xiaomi 已安装：通过，“搜狐视频” 在首页第 1 位。" in report
    assert "2. xiaomi 未安装：通过，“搜狐视频” 在首页第 1 位。" in report
    assert "重试" not in report


def test_disconnected_phone_is_recorded_as_not_attached(tmp_path: Path):
    def search(*args, **kwargs):
        raise AssertionError("offline phone should not be searched")

    code = run_campaign(
        [devices()[0]],
        [case()],
        campaign(),
        "stores.yaml",
        tmp_path,
        profiles(),
        MailConfig(),
        search=search,
        install=lambda *args: ActionResult("xiaomi", "install", "passed", "installed"),
        uninstall=lambda *args: ActionResult("xiaomi", "uninstall", "passed", "absent"),
        notify=lambda *args, **kwargs: ActionResult("-", "mail", "skipped", "mail is not configured"),
        installed_check=lambda udid, package: False,
        connected_check=lambda udid: False,
    )

    assert code == 0
    report = (tmp_path / "mail-report.md").read_text(encoding="utf-8")
    saved = json.loads((tmp_path / "campaign.json").read_text(encoding="utf-8"))
    assert "1. xiaomi 未接入" in report
    assert "失败，" not in report
    assert "错误，" not in report
    assert "不在首页" not in report
    assert saved["devices"][0]["status"] == "未接入"
    assert saved["devices"][0]["phases"] == []


def test_only_configured_and_connected_phones_run(tmp_path: Path):
    searched = []

    def search(device, case, stores_path, output, phase):
        searched.append(f"{device.id}:{phase}")
        folder = output / device.id / phase / case.id
        folder.mkdir(parents=True, exist_ok=True)
        shot = folder / "screen.png"
        Image.new("RGB", (80, 40), "white").save(shot)
        return CaseResult(
            device.id,
            device.manufacturer,
            case.id,
            "passed",
            "ok",
            [{"rank": 1, "title": "搜狐视频", "developer": "", "sponsored": False}],
            {"screenshot": str(shot)},
        )

    code = run_campaign(
        devices(),
        [case()],
        campaign(),
        "stores.yaml",
        tmp_path,
        profiles(),
        MailConfig(),
        today="2026-12-07",
        search=search,
        install=lambda *args: ActionResult("xiaomi", "install", "passed", "installed"),
        uninstall=lambda *args: ActionResult("xiaomi", "uninstall", "passed", "absent"),
        notify=lambda *args, **kwargs: ActionResult("-", "mail", "skipped", "mail is not configured"),
        installed_check=lambda udid, package: False,
        connected_check=lambda udid: udid == "SERIAL1",
        list_connected=lambda: {"SERIAL1", "UNLISTED"},
    )

    report = (tmp_path / "mail-report.md").read_text(encoding="utf-8")
    saved = json.loads((tmp_path / "campaign.json").read_text(encoding="utf-8"))
    assert code == 0
    assert searched == ["xiaomi:not-installed", "xiaomi:installed"]
    assert "vivo 未接入" in report
    assert "失败" not in report
    assert "错误" not in report
    assert saved["unlisted"] == ["UNLISTED"]
    assert saved["devices"][-1] == {"device_id": "vivo", "status": "未接入", "phases": [], "screenshots": []}


def test_verify_command_selects_the_requested_device(monkeypatch, tmp_path: Path):
    seen = {}

    def fake(*args, **kwargs):
        seen["ids"] = [item.id for item in args[0]]
        return 0

    monkeypatch.setattr("store_farm.cli.run_campaign", fake)
    code = main([
        "verify",
        "--devices",
        str(ROOT / "config" / "devices.example.yaml"),
        "--stores",
        str(ROOT / "config" / "stores.yaml"),
        "--cases",
        str(ROOT / "config" / "cases.yaml"),
        "--oaid",
        str(ROOT / "config" / "oaid.yaml"),
        "--mail",
        str(tmp_path / "missing.yaml"),
        "--output",
        str(tmp_path),
        "--id",
        "xiaomi-14-cn",
    ])

    assert code == 0
    assert seen["ids"] == ["xiaomi-14-cn"]


def test_oaid_command_requires_confirm():
    code = main(["oaid", "--devices", str(ROOT / "config" / "devices.example.yaml"), "--id", "xiaomi-14-cn"])
    assert code == 2
