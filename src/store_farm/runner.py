from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from time import monotonic, sleep
from typing import Any
from urllib.parse import quote
from xml.etree import ElementTree as ET

from appium import webdriver
from appium.options.android import UiAutomator2Options
from selenium.common.exceptions import NoSuchElementException, TimeoutException
from selenium.webdriver.support.ui import WebDriverWait

from .config import selector, store_config
from .device_ops import package_installed
from .install_ui import (
    CONFIRM_LABELS,
    INSTALL_LABELS,
    confirm_tap_point,
    install_tap_point,
)
from .models import ActionResult, CaseResult, Device, SearchCase, Selector
from .ui_xml import point_in_bounds
from .validation import matches

LOCATORS = {
    "id": "id",
    "xpath": "xpath",
    "accessibility_id": "accessibility id",
    "android_uiautomator": "-android uiautomator",
}


def find(driver: webdriver.Remote, item: Selector):
    return driver.find_element(LOCATORS[item.by], item.value)


def wait_find(driver: webdriver.Remote, item: Selector, timeout: float = 15):
    return WebDriverWait(driver, timeout).until(lambda d: find(d, item))


def adb_shell(udid: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["adb", "-s", udid, "shell", *args],
        check=False,
        capture_output=True,
        text=True,
    )


def adb_tap(udid: str, x: int, y: int) -> None:
    completed = adb_shell(udid, "input", "tap", str(x), str(y))
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()
        raise RuntimeError(detail or f"adb tap failed at {x},{y}")


def adb_keyevent(udid: str, keycode: int) -> None:
    completed = adb_shell(udid, "input", "keyevent", str(keycode))
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()
        raise RuntimeError(detail or f"adb keyevent failed: {keycode}")


def hierarchy(udid: str) -> ET.Element:
    remote = "/sdcard/store-farm-window.xml"
    local = Path("/tmp") / f"store-farm-{udid}.xml"
    last = ""
    for _ in range(3):
        completed = adb_shell(udid, "uiautomator", "dump", remote)
        output = f"{completed.stdout}\n{completed.stderr}"
        if completed.returncode == 0 and "dumped" in output.lower():
            subprocess.run(
                ["adb", "-s", udid, "pull", remote, str(local)],
                check=True,
                capture_output=True,
                text=True,
            )
            return ET.parse(local).getroot()
        last = output.strip()
        sleep(1)
    raise RuntimeError(last or "uiautomator dump failed")


def foreground_package(udid: str) -> str:
    completed = adb_shell(udid, "dumpsys", "window")
    text = f"{completed.stdout}\n{completed.stderr}"
    match = re.search(r"mCurrentFocus=.*?\s([A-Za-z0-9_.]+)/", text)
    return match.group(1) if match else ""


def hierarchy_package(root: ET.Element) -> str:
    for node in root.iter("node"):
        package = node.get("package") or ""
        if package:
            return package
    return ""


def open_search_entry(udid: str, profile: dict[str, Any]) -> None:
    activity = profile.get("activity")
    component = ""
    if activity:
        component = str(activity) if "/" in str(activity) else f"{profile['package']}/{activity}"
    resource_id = selector(profile["search_entry"]).value
    last = ""
    for _ in range(3):
        if component:
            adb_shell(udid, "am", "start", "-n", component)
            sleep(1.5)
        try:
            root = hierarchy(udid)
        except RuntimeError as exc:
            last = str(exc)
            continue
        node = next((item for item in root.iter("node") if item.get("resource-id") == resource_id), None)
        if node is not None and hierarchy_package(root) == profile["package"]:
            x, y = point_in_bounds(node.get("bounds") or "", 0.35)
            adb_tap(udid, x, y)
            sleep(1.5)
            return
        last = f"search entry not on screen: {resource_id}"
    raise RuntimeError(last or f"search entry not on screen: {resource_id}")


def session_options(device: Device, profile: dict[str, Any], attach: bool) -> UiAutomator2Options:
    options = UiAutomator2Options()
    options.platform_name = "Android"
    options.udid = device.udid
    options.no_reset = True
    options.ignore_hidden_api_policy_error = True
    options.new_command_timeout = 120
    options.app_package = profile["package"]
    # vivo 这类 ROM 会在页面跳转时打崩正在运行的 UiAutomator。跳转放在会话之外，会话只附着到当前页。
    if attach:
        options.set_capability("appium:autoLaunch", False)
        options.set_capability("appium:forceAppLaunch", False)
    else:
        options.set_capability("appium:forceAppLaunch", True)
        if profile.get("activity"):
            options.app_activity = profile["activity"]
    for name, value in device.capabilities.items():
        options.set_capability(name if ":" in name else f"appium:{name}", value)
    return options


def connect(device: Device, profile: dict[str, Any], attach: bool) -> webdriver.Remote:
    return webdriver.Remote(device.appium_url, options=session_options(device, profile, attach))


def perform_search(driver: webdriver.Remote, profile: dict[str, Any], keyword: str, udid: str) -> bool:
    """Run the search. Return True when the session was closed and must be reopened."""
    via_adb = bool(profile.get("tap_via_adb"))
    deeplink = profile.get("search_deeplink")
    if deeplink:
        url = str(deeplink).replace("{keyword}", quote(keyword))
        driver.execute_script(
            "mobile: deepLink",
            {"url": url, "package": profile["package"], "waitForLaunch": False},
        )
        return False
    if not via_adb:
        entry = profile.get("search_entry")
        if entry:
            wait_find(driver, selector(entry)).click()
    box = wait_find(driver, selector(profile["search_box"]))
    if not via_adb:
        box.click()
    box.clear()
    box.send_keys(keyword)
    # 三星等商店无搜索按钮，输入后按回车提交（keycode 66）。
    keycode = profile.get("search_submit_keycode")
    if keycode is not None:
        adb_keyevent(udid, int(keycode))
        sleep(1)
        return False
    submit = profile.get("search_submit")
    if not submit:
        return False
    button = wait_find(driver, selector(submit))
    if not via_adb:
        button.click()
        return False
    rect = button.rect
    x = int(rect["x"] + rect["width"] / 2)
    y = int(rect["y"] + rect["height"] / 2)
    # 先点搜索，再结束会话。先退出会话会把商店打回桌面，点击会落在桌面上。
    adb_tap(udid, x, y)
    sleep(1)
    try:
        driver.quit()
    except Exception:
        pass
    sleep(1)
    return True


def wait_for_results(driver: webdriver.Remote, profile: dict[str, Any], keyword: str, timeout: float = 20) -> None:
    box_selector = selector(profile["search_box"])
    card_selector = selector(profile["result_cards"])

    def ready(current: webdriver.Remote) -> bool:
        if keyword not in (find(current, box_selector).text or ""):
            return False
        return bool(find_all(current, card_selector))

    try:
        WebDriverWait(driver, timeout).until(ready)
    except TimeoutException:
        return


def find_all(root: Any, item: Selector):
    return root.find_elements(LOCATORS[item.by], item.value)


def text_or_empty(root: Any, item: Selector) -> str:
    try:
        # 在卡片节点上查标题时，把绝对 xpath 收成相对路径，避免落到整页第一个匹配。
        if item.by == "xpath" and item.value.startswith("//"):
            return root.find_element(LOCATORS["xpath"], f".{item.value}").text.strip()
        return find(root, item).text.strip()
    except NoSuchElementException:
        return ""


def resource_ids(item: Selector) -> set[str]:
    if item.by == "id":
        return {item.value}
    if item.by == "xpath":
        return set(re.findall(r"@resource-id='([^']+)'", item.value))
    return set()


def matching_nodes(root: ET.Element, item: Selector) -> list[ET.Element]:
    wanted = resource_ids(item)
    if not wanted:
        return []
    return [node for node in root.iter("node") if node.get("resource-id") in wanted]


def node_text(root: ET.Element, item: Selector) -> str:
    nodes = matching_nodes(root, item)
    if not nodes:
        return ""
    return (nodes[0].get("text") or nodes[0].get("content-desc") or "").strip()


def observe_hierarchy(root: ET.Element, profile: dict[str, Any], allow_sponsored: bool) -> list[dict]:
    cards = matching_nodes(root, selector(profile["result_cards"]))
    title = selector(profile["title"])
    developer = selector(profile["developer"])
    badge = selector(profile["sponsored_badge"])
    observed = []
    for rank, card in enumerate(cards, start=1):
        sponsored = bool(node_text(card, badge))
        if sponsored and not allow_sponsored:
            continue
        observed.append({
            "rank": rank,
            "title": node_text(card, title),
            "developer": node_text(card, developer),
            "sponsored": sponsored,
        })
    return observed


def judge_results(case: SearchCase, observed: list[dict]) -> tuple[str, str]:
    failures = []
    if len(observed) < case.min_results:
        failures.append(f"expected at least {case.min_results} natural results, got {len(observed)}")
    for expected in case.expected_apps:
        hit = next((row for row in observed if matches(row["title"], expected)), None)
        if not hit:
            failures.append(f"expected app not found: {expected.title}")
            continue
        if expected.developer and hit["developer"] != expected.developer:
            failures.append(f"developer mismatch for {expected.title}: {hit['developer']!r}")
        if expected.max_rank and hit["rank"] > expected.max_rank:
            failures.append(f"rank too low for {expected.title}: {hit['rank']}")
    return ("passed" if not failures else "failed"), ("; ".join(failures) or "ok")


STORE_NOT_OPEN = "未打开应用市场"


def screen_package(driver: webdriver.Remote | None, udid: str) -> str:
    if driver is not None:
        try:
            match = re.search(r'package="([^"]+)"', driver.page_source or "")
            if match:
                return match.group(1)
        except Exception:
            pass
    try:
        return foreground_package(udid)
    except Exception:
        return ""


def _judged(device: Device, case: SearchCase, observed: list[dict], artifacts: dict[str, str]) -> CaseResult:
    status, message = judge_results(case, observed)
    return CaseResult(device.id, device.manufacturer, case.id, status, message, observed, artifacts)


def adb_screencap(udid: str, path: str) -> None:
    completed = subprocess.run(
        ["adb", "-s", udid, "exec-out", "screencap", "-p"],
        check=False,
        capture_output=True,
    )
    if completed.returncode != 0 or not completed.stdout.startswith(b"\x89PNG"):
        detail = completed.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError(detail or "adb screencap failed")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(completed.stdout)


def _save_view(driver: webdriver.Remote | None, artifacts: dict[str, str], udid: str) -> None:
    shot = Path(artifacts["screenshot"])
    saved = False
    if driver is not None:
        try:
            driver.save_screenshot(artifacts["screenshot"])
            saved = shot.is_file() and shot.stat().st_size > 0
        except Exception:
            saved = False
    if not saved:
        try:
            adb_screencap(udid, artifacts["screenshot"])
        except Exception:
            pass
    if driver is None:
        return
    try:
        Path(artifacts["page_source"]).write_text(driver.page_source, encoding="utf-8")
    except Exception:
        pass


def _judge_from_dump(device: Device, profile: dict[str, Any], case: SearchCase, artifacts: dict[str, str]) -> CaseResult | None:
    try:
        root = hierarchy(device.udid)
    except Exception:
        return None
    Path(artifacts["page_source"]).write_text(ET.tostring(root, encoding="unicode"), encoding="utf-8")
    expected = str(profile.get("package") or "")
    seen = hierarchy_package(root)
    if expected and seen and seen != expected:
        return CaseResult(device.id, device.manufacturer, case.id, "failed", STORE_NOT_OPEN, [], artifacts)
    return _judged(device, case, observe_hierarchy(root, profile, case.allow_sponsored), artifacts)


def run_case(device: Device, case: SearchCase, stores_path: str, output: Path, phase: str | None = None) -> CaseResult:
    folder = Path(phase) / case.id if phase else Path(case.id)
    run_dir = output / device.id / folder
    run_dir.mkdir(parents=True, exist_ok=True)
    profile = store_config(stores_path, device.manufacturer)
    attach = bool(profile.get("tap_via_adb"))
    driver = None
    artifacts = {"screenshot": str(run_dir / "screen.png"), "page_source": str(run_dir / "page.xml")}
    observed: list[dict] | None = None
    try:
        if attach and profile.get("search_entry"):
            open_search_entry(device.udid, profile)
        driver = connect(device, profile, attach)
        if perform_search(driver, profile, case.keyword, device.udid):
            driver = connect(device, profile, True)
        wait_for_results(driver, profile, case.keyword)
        sleep(1)
        cards = find_all(driver, selector(profile["result_cards"]))
        rows = []
        for rank, card in enumerate(cards, start=1):
            sponsored = bool(text_or_empty(card, selector(profile["sponsored_badge"])))
            if sponsored and not case.allow_sponsored:
                continue
            rows.append({
                "rank": rank,
                "title": text_or_empty(card, selector(profile["title"])),
                "developer": text_or_empty(card, selector(profile["developer"])),
                "sponsored": sponsored,
            })
        observed = rows
        package = screen_package(driver, device.udid)
        _save_view(driver, artifacts, device.udid)
        expected = str(profile.get("package") or "")
        if expected and package and package != expected:
            return CaseResult(device.id, device.manufacturer, case.id, "failed", STORE_NOT_OPEN, [], artifacts)
        return _judged(device, case, observed, artifacts)
    except Exception as exc:
        _save_view(driver, artifacts, device.udid)
        if observed is not None:
            return _judged(device, case, observed, artifacts)
        dumped = _judge_from_dump(device, profile, case, artifacts)
        if dumped is not None:
            return dumped
        return CaseResult(device.id, device.manufacturer, case.id, "error", f"{type(exc).__name__}: {exc}", artifacts=artifacts)
    finally:
        if driver:
            try:
                driver.quit()
            except Exception:
                pass


def write_result(result: CaseResult, output: Path) -> None:
    screenshot = result.artifacts.get("screenshot")
    path = Path(screenshot).with_name("result.json") if screenshot else output / result.device_id / result.case_id / "result.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result.as_dict(), ensure_ascii=False, indent=2), encoding="utf-8")


def install_from_store(device: Device, stores_path: str, keyword: str, app_title: str, package: str, timeout: int = 300) -> ActionResult:
    if package_installed(device.udid, package):
        return ActionResult(device.id, "install", "passed", f"{package} is already installed")
    profile = store_config(stores_path, device.manufacturer)
    try:
        _show_search_results(device, profile, keyword)
        root = hierarchy(device.udid)
        title = selector(profile["title"])
        title_ids = resource_ids(title) or {title.value}
        x, y = install_tap_point(root, title_ids, app_title, INSTALL_LABELS)
        adb_tap(device.udid, x, y)
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            if package_installed(device.udid, package):
                return ActionResult(device.id, "install", "passed", f"installed {package}")
            try:
                current = hierarchy(device.udid)
            except RuntimeError:
                sleep(3)
                continue
            confirm = confirm_tap_point(current, CONFIRM_LABELS)
            if confirm is not None:
                adb_tap(device.udid, confirm[0], confirm[1])
            sleep(3)
        return ActionResult(device.id, "install", "failed", f"{package} was not installed within {timeout}s")
    except Exception as exc:
        return ActionResult(device.id, "install", "error", f"{type(exc).__name__}: {exc}")


def _show_search_results(device: Device, profile: dict[str, Any], keyword: str) -> None:
    attach = bool(profile.get("tap_via_adb"))
    driver = None
    try:
        if attach and profile.get("search_entry"):
            open_search_entry(device.udid, profile)
        driver = connect(device, profile, attach)
        if perform_search(driver, profile, keyword, device.udid):
            driver = connect(device, profile, True)
        wait_for_results(driver, profile, keyword)
        sleep(1)
    finally:
        if driver is not None:
            try:
                driver.quit()
            except Exception:
                pass
