from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

from .device_ops import device_connected, package_installed, uninstall_package
from .mail import (
    MailConfig,
    device_result_line,
    result_markdown,
    result_subject,
    send_mail,
)
from .models import ActionResult, Campaign, CaseResult, Device, SearchCase
from .oaid import OaidProfile
from .report import write_report
from .runner import install_from_store, run_case, write_result
from .vision import apply_screenshot_verdict, judge_image
from .watermark import apply_watermark

RETRY_TIMES = 2
OFFLINE_REASON = "手机连接失败，请手动连接手机后测试"
ABSENT_LABEL = "未接入"


def run_campaign(
    devices: list[Device],
    cases: list[SearchCase],
    campaign: Campaign,
    stores_path: str,
    output: Path,
    profiles: dict[str, OaidProfile],
    mail: MailConfig,
    workers: int = 1,
    today: str | None = None,
    search=run_case,
    install=install_from_store,
    uninstall=uninstall_package,
    reset=None,
    notify=send_mail,
    judge=judge_image,
    installed_check=package_installed,
    connected_check=device_connected,
    list_connected=None,
) -> int:
    day = today or datetime.now().strftime("%Y-%m-%d")
    if list_connected is None:
        online = {device.udid for device in devices if connected_check(device.udid)}
    else:
        online = set(list_connected())
    ready, absent, extra = partition_devices(devices, online)
    record_device_mismatch(absent, extra)
    devices = ready
    order = [item.id for item in devices]

    def one(device: Device) -> dict:
        return _run_device(
            device, cases, campaign, stores_path, output, day, search, install, uninstall, judge, installed_check, connected_check,
        )

    if workers <= 1 or len(devices) <= 1:
        reports = [one(device) for device in devices]
    else:
        reports = []
        with ThreadPoolExecutor(max_workers=min(workers, len(devices))) as pool:
            futures = [pool.submit(one, device) for device in devices]
            for future in as_completed(futures):
                reports.append(future.result())
        reports.sort(key=lambda item: order.index(item["device_id"]))
    makers = {item.id: item.manufacturer for item in devices}
    case_results = []
    for report in reports:
        case_results.extend(report["case_results"])
        case_results.extend(_phase_errors(report, makers.get(report["device_id"], "")))
    if case_results:
        write_report(case_results, output)
    shots = [Path(shot) for report in reports for shot in report["screenshots"]]
    keyword = cases[0].keyword if cases else "关注流"
    verdicts = [verdict for report in reports for verdict in _scenario_lines(report, campaign.app_title)]
    passed = [device_id for device_id, _, status in verdicts if status == "passed"]
    failed = [device_id for device_id, _, status in verdicts if status == "failed"]
    errors = [device_id for device_id, _, status in verdicts if status == "error"]
    details = [line for _, line, _ in verdicts]
    details.extend(f"{device.id} {ABSENT_LABEL}" for device in absent)
    report_body = result_markdown(day, passed, failed, shots, output, details, errors)
    (output / "mail-report.md").write_text(report_body, encoding="utf-8")
    notifications = [notify(mail, result_subject(day, keyword), report_body, shots, output)]
    # 暂不重置 OAID，也不发 OAID 结果邮件。
    # oaid_results = []
    # oaid_lines = []
    # for device in devices:
    #     profile = profiles.get(device.manufacturer)
    #     if profile is None:
    #         result = ActionResult(device.id, "reset-oaid", "failed", f"no OAID profile for {device.manufacturer}")
    #     else:
    #         result = reset(device, profile)
    #     oaid_results.append(result)
    #     oaid_lines.append(oaid_line(device.id, result.status == "passed"))
    #     print(f"{device.id} / reset-oaid: {result.status} {result.message}")
    #     _write_action(output / device.id / "oaid.json", result)
    # oaid_body = oaid_markdown(day, oaid_lines)
    # (output / "mail-oaid.md").write_text(oaid_body, encoding="utf-8")
    # notifications.append(notify(mail, oaid_subject(day), oaid_body, [], output))
    # 恢复时需重新导入 oaid_line、oaid_markdown、oaid_subject、reset_oaid，并把 reset 默认值改回 reset_oaid。
    oaid_results = []
    summary = {
        "date": day,
        "devices": [{key: value for key, value in item.items() if key != "case_results"} for item in reports]
        + [{"device_id": device.id, "status": ABSENT_LABEL, "phases": [], "screenshots": []} for device in absent],
        "unlisted": extra,
        "oaid": [item.as_dict() for item in oaid_results],
        "mail": [item.as_dict() for item in notifications],
    }
    (output / "campaign.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    for item in notifications:
        print(f"mail / {item.device_id}: {item.status} {item.message}")
    store_ok = all(status == "passed" for _, _, status in verdicts)
    # oaid_ok = bool(oaid_results) and all(item.status == "passed" for item in oaid_results)
    notify_ok = all(item.status in {"passed", "skipped"} for item in notifications)
    return 0 if store_ok and notify_ok else 1


def partition_devices(devices: list[Device], online: set[str]) -> tuple[list[Device], list[Device], list[str]]:
    known = {device.udid for device in devices}
    ready = [device for device in devices if device.udid in online]
    absent = [device for device in devices if device.udid not in online]
    extra = sorted(serial for serial in online if serial not in known)
    return ready, absent, extra


def record_device_mismatch(absent: list[Device], extra: list[str]) -> None:
    for device in absent:
        print(f"{device.id} / connect: {ABSENT_LABEL}")
    for serial in extra:
        print(f"{serial} / connect: 已连接但不在设备配置中，已跳过")


def _run_device(device, cases, campaign, stores_path, output, day, search, install, uninstall, judge, installed_check, connected_check) -> dict:
    screenshots = []
    case_results: list[CaseResult] = []
    phases = []
    order = ["not-installed", "installed"]
    try:
        def _connect():
            online = bool(connected_check(device.udid))
            result = ActionResult(device.id, "connect", "passed" if online else "failed", "已连接" if online else OFFLINE_REASON)
            print(f"{device.id} / connect: {result.status} {result.message}")
            return result

        link = _retry(f"{device.id} / connect", _connect)
        phases.append(_phase("connect", link.status, link.message, retries=link.retries))
        if link.status != "passed":
            return _report(device.id, phases, screenshots, case_results, order)

        present = bool(installed_check(device.udid, campaign.package))
        order = ["installed", "not-installed"] if present else order
        phases.append(_phase("precheck", "passed", "已安装" if present else "未安装"))
        print(f"{device.id} / precheck: {'已安装' if present else '未安装'}")

        def _uninstall():
            result = uninstall(device, campaign.package)
            print(f"{device.id} / uninstall: {result.status} {result.message.splitlines()[0]}")
            return result

        def _install():
            result = install(device, stores_path, campaign.install_keyword, campaign.app_title, campaign.package, campaign.install_timeout)
            print(f"{device.id} / install: {result.status} {result.message.splitlines()[0]}")
            return result

        if present:
            _search_phase(device, cases, campaign, stores_path, output, day, search, judge, "installed", case_results, phases, screenshots)
            removed = _retry(f"{device.id} / uninstall", _uninstall)
            phases.append(_phase("uninstall", removed.status, removed.message, retries=removed.retries))
            if removed.status == "passed":
                _search_phase(device, cases, campaign, stores_path, output, day, search, judge, "not-installed", case_results, phases, screenshots)
        else:
            _search_phase(device, cases, campaign, stores_path, output, day, search, judge, "not-installed", case_results, phases, screenshots)
            installed = _retry(f"{device.id} / install", _install)
            phases.append(_phase("install", installed.status, installed.message, retries=installed.retries))
            _write_action(output / device.id / "install.json", installed)
            if installed.status == "passed":
                _search_phase(device, cases, campaign, stores_path, output, day, search, judge, "installed", case_results, phases, screenshots)
        return _report(device.id, phases, screenshots, case_results, order)
    except Exception as exc:  # noqa: BLE001
        phases.append(_phase("error", "error", f"{type(exc).__name__}: {exc}"))
        return _report(device.id, phases, screenshots, case_results, order)


def _search_phase(device, cases, campaign, stores_path, output, day, search, judge, phase, case_results, phases, screenshots) -> None:
    for case in cases:
        found = _retry(
            f"{device.id} / {phase}/{case.id}",
            lambda case=case: _search(device, case, stores_path, output, phase, campaign, day, search, judge),
        )
        case_results.append(found)
        phases.append(_phase(phase, found.status, _rank_text(found, campaign.app_title), found, found.retries))
        _keep_shot(screenshots, found)


def _retry(label, call):
    result = call()
    used = 0
    while result.status != "passed" and used < RETRY_TIMES:
        used += 1
        print(f"{label}: 重试 {used}/{RETRY_TIMES}")
        result = call()
    if result.status != "passed":
        result.retries = used
    return result


def _search(device, case, stores_path, output, phase, campaign: Campaign, day, search, judge) -> CaseResult:
    result = search(device, case, stores_path, output, phase)
    result.case_id = f"{phase}/{result.case_id}"
    before = (result.status, result.message)
    apply_screenshot_verdict(result, campaign.app_title, _homepage_limit(case), judge)
    if (result.status, result.message) != before:
        print(f"{device.id} / vision: {result.status} {result.message.splitlines()[0]}")
    if phase == "installed" and _installed_off_homepage(result):
        result.status = "passed"
        result.message = "不在首页"
    label = campaign.not_installed_label if phase == "not-installed" else campaign.installed_label
    shot = result.artifacts.get("screenshot")
    if shot and Path(shot).is_file():
        apply_watermark(shot, f"{device.id} · {label} · {day}")
    write_result(result, output)
    print(f"{device.id} / {result.case_id}: {_rank_text(result, campaign.app_title)}")
    return result


def _homepage_limit(case: SearchCase) -> int | None:
    limits = [app.max_rank for app in case.expected_apps if app.max_rank]
    return min(limits) if limits else None


def _rank_text(result: CaseResult, title: str) -> str:
    if result.status == "passed" and result.message == "不在首页":
        return "passed 不在首页"
    rank = next((row["rank"] for row in result.results if title.casefold() in str(row.get("title", "")).casefold()), None)
    if result.status == "passed" and rank is not None:
        return f"passed 首页第{rank}位"
    return f"{result.status} {result.message}"


def _keep_shot(screenshots: list[str], result: CaseResult) -> None:
    shot = result.artifacts.get("screenshot", "")
    if shot and Path(shot).is_file():
        screenshots.append(shot)


def _phase(name: str, status: str, message: str, result: CaseResult | None = None, retries: int = 0) -> dict:
    row = {"phase": name, "status": status, "message": message}
    if retries:
        row["retries"] = retries
    if result and result.artifacts.get("screenshot"):
        row["screenshot"] = result.artifacts["screenshot"]
    return row


def _scenario_lines(report: dict, title: str) -> list[tuple[str, str, bool]]:
    device_id = report["device_id"]
    order = report.get("order") or ["not-installed", "installed"]
    if _phase_status(report, "connect") not in {None, "passed"}:
        retries = _phase_retries(report, "connect")
        outcome = _outcome(_phase_status(report, "connect"))
        return [
            _negative(device_id, title, "未安装" if phase == "not-installed" else "已安装", OFFLINE_REASON, retries, outcome)
            for phase in order
        ]
    lines = []
    for phase in report.get("order") or ["not-installed", "installed"]:
        if phase == "not-installed":
            found = _case_for(report, "not-installed")
            if found is None:
                skipped = _phase_status(report, "uninstall") not in {None, "passed"}
                reason = OFFLINE_REASON if _offline(_phase_message(report, "uninstall")) else ("卸载未完成，未测试未安装" if skipped else "未搜索")
                lines.append(_negative(device_id, title, "未安装", reason, _phase_retries(report, "uninstall"), _outcome(_phase_status(report, "uninstall"))))
            else:
                lines.append(_search_line(device_id, "未安装", title, found))
        else:
            found = _case_for(report, "installed")
            if found is None:
                install_message = _phase_message(report, "install")
                reason = OFFLINE_REASON if _offline(install_message) else "安装未完成，未再次搜索"
                lines.append(_negative(device_id, title, "已安装", reason, _phase_retries(report, "install"), _outcome(_phase_status(report, "install"))))
            else:
                lines.append(_search_line(device_id, "已安装", title, found))
    return lines


def _case_for(report: dict, phase: str) -> CaseResult | None:
    for result in report.get("case_results", []):
        if str(result.case_id).startswith(f"{phase}/"):
            return result
    return None


def _negative(device_id: str, title: str, phase: str, reason: str, retries: int, outcome: str) -> tuple[str, str, str]:
    return device_id, device_result_line(device_id, title, False, phase=phase, reason=reason, retries=retries, outcome=outcome), outcome


def _outcome(status: str | None) -> str:
    return "error" if status == "error" else "failed"


def _search_line(device_id: str, phase: str, title: str, result: CaseResult | None) -> tuple[str, str, str]:
    if result is None:
        return _negative(device_id, title, phase, "未搜索", 0, "failed")
    outcome = _outcome(result.status)
    if _offline(result.message):
        return _negative(device_id, title, phase, OFFLINE_REASON, result.retries, outcome)
    if "未打开应用市场" in result.message:
        return _negative(device_id, title, phase, "未打开应用市场", result.retries, outcome)
    if "截图未能判定" in result.message:
        return _negative(device_id, title, phase, "截图未能判定", result.retries, outcome)
    if result.status == "passed" and result.message == "不在首页":
        return device_id, device_result_line(device_id, title, True, phase=phase, on_homepage=False), "passed"
    if result.status == "passed":
        rank = next((row["rank"] for row in result.results if title.casefold() in str(row.get("title", "")).casefold()), None)
        return device_id, device_result_line(device_id, title, True, rank, phase), "passed"
    if result.status == "error":
        return _negative(device_id, title, phase, result.message, result.retries, "error")
    return _negative(device_id, title, phase, "", result.retries, "failed")


def _phase_errors(report: dict, manufacturer: str) -> list[CaseResult]:
    extras = []
    for phase in report.get("phases", []):
        if phase.get("status") != "error":
            continue
        name = str(phase.get("phase") or "error")
        if name in {"not-installed", "installed"}:
            continue
        extras.append(CaseResult(report["device_id"], manufacturer, name, "error", str(phase.get("message") or "")))
    return extras


def _installed_off_homepage(result: CaseResult) -> bool:
    if result.status == "passed":
        return False
    if _offline(result.message) or "未打开应用市场" in result.message or "截图未能判定" in result.message:
        return False
    return result.artifacts.get("vision") == "absent" or "expected app not found" in result.message or "rank too low" in result.message


def _phase_message(report: dict, name: str) -> str:
    for item in report.get("phases", []):
        if item["phase"] == name:
            return str(item.get("message") or "")
    return ""


def _offline(message: str) -> bool:
    text = message.casefold()
    return (
        OFFLINE_REASON in message
        or "not in the list of connected devices" in text
        or "device not found" in text
        or "not found" in text and "device" in text
        or "device offline" in text
        or "no devices/emulators found" in text
    )


def _phase_status(report: dict, name: str) -> str | None:
    for item in report.get("phases", []):
        if item["phase"] == name:
            return item["status"]
    return None


def _phase_retries(report: dict, name: str) -> int:
    for item in report.get("phases", []):
        if item["phase"] == name:
            return int(item.get("retries") or 0)
    return 0


def _report(device_id: str, phases: list[dict], screenshots: list[str], case_results: list[CaseResult], order: list[str]) -> dict:
    statuses = [item["status"] for item in phases]
    if any(item == "error" for item in statuses):
        status = "error"
    elif statuses and all(item == "passed" for item in statuses):
        status = "passed"
    else:
        status = "failed"
    return {"device_id": device_id, "status": status, "phases": phases, "screenshots": screenshots, "case_results": case_results, "order": order}


def _write_action(path: Path, result: ActionResult) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result.as_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
