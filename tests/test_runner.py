from pathlib import Path
from xml.etree import ElementTree as ET

from store_farm.models import Device, ExpectedApp, SearchCase
from store_farm.runner import judge_results, observe_hierarchy, perform_search, run_case
from store_farm.validation import matches


def test_title_matching():
    assert matches("示例应用", ExpectedApp("示例应用"))
    assert matches("示例应用 Pro", ExpectedApp("示例应用", match="contains"))
    assert not matches("示例应用 Pro", ExpectedApp("示例应用"))


VIVO = {
    "result_cards": {
        "by": "xpath",
        "value": "//*[@resource-id='com.bbk.appstore:id/search_result_common_item_layout' or @resource-id='com.bbk.appstore:id/package_list_item_layout']",
    },
    "title": {"by": "id", "value": "com.bbk.appstore:id/package_list_item_app_title"},
    "developer": {"by": "id", "value": "REPLACE_WITH_DEVELOPER_ID"},
    "sponsored_badge": {"by": "id", "value": "REPLACE_WITH_AD_BADGE_ID"},
    "search_box": {"by": "id", "value": "com.bbk.appstore:id/search_input"},
}


def following_feed() -> SearchCase:
    return SearchCase("search", "关注流", expected_apps=(ExpectedApp("搜狐视频", match="contains", max_rank=10),))


def vivo_page() -> ET.Element:
    return ET.fromstring(
        """
        <hierarchy>
          <node resource-id="com.bbk.appstore:id/search_result_common_item_layout">
            <node resource-id="com.bbk.appstore:id/package_list_item_app_title" text="红果免费短剧" />
          </node>
          <node resource-id="com.bbk.appstore:id/package_list_item_layout">
            <node resource-id="com.bbk.appstore:id/package_list_item_app_title" text="搜狐视频-2026关注流国风盛典" />
          </node>
        </hierarchy>
        """
    )


def test_homepage_hit_passes_when_sohu_is_on_the_first_page():
    observed = observe_hierarchy(vivo_page(), VIVO, allow_sponsored=False)
    status, message = judge_results(following_feed(), observed)
    assert observed[1]["title"].startswith("搜狐视频")
    assert status == "passed"
    assert message == "ok"


def test_page_source_failure_keeps_the_parsed_result(tmp_path, monkeypatch):
    class Driver:
        def save_screenshot(self, path):
            Path(path).write_bytes(b"\x89PNG")

        @property
        def page_source(self):
            raise RuntimeError("socket hang up")

        def quit(self):
            pass

    monkeypatch.setattr("store_farm.runner.store_config", lambda *args, **kwargs: VIVO)
    monkeypatch.setattr("store_farm.runner.connect", lambda *args, **kwargs: Driver())
    monkeypatch.setattr("store_farm.runner.perform_search", lambda *args, **kwargs: False)
    monkeypatch.setattr("store_farm.runner.wait_for_results", lambda *args, **kwargs: None)
    monkeypatch.setattr("store_farm.runner.find_all", lambda *args, **kwargs: ["card"])
    monkeypatch.setattr("store_farm.runner.foreground_package", lambda udid: "com.bbk.appstore")

    def text_or_empty(root, item):
        return "搜狐视频-2026关注流国风盛典" if item.value.endswith("app_title") else ""

    monkeypatch.setattr("store_farm.runner.text_or_empty", text_or_empty)
    result = run_case(Device("vivo", "vivo", "SERIAL", "http://127.0.0.1:4723"), following_feed(), "stores.yaml", tmp_path)
    assert result.status == "passed"
    assert result.results[0]["title"].startswith("搜狐视频")


def test_adb_screencap_is_used_when_the_driver_cannot_save(tmp_path, monkeypatch):
    class Driver:
        def save_screenshot(self, path):
            raise RuntimeError("screenshot failed")

        @property
        def page_source(self):
            return "<hierarchy />"

        def quit(self):
            pass

    def screencap(udid, path):
        Path(path).write_bytes(b"\x89PNG\r\nfallback")

    monkeypatch.setattr("store_farm.runner.store_config", lambda *args, **kwargs: VIVO)
    monkeypatch.setattr("store_farm.runner.connect", lambda *args, **kwargs: Driver())
    monkeypatch.setattr("store_farm.runner.perform_search", lambda *args, **kwargs: False)
    monkeypatch.setattr("store_farm.runner.wait_for_results", lambda *args, **kwargs: None)
    monkeypatch.setattr("store_farm.runner.find_all", lambda *args, **kwargs: ["card"])
    monkeypatch.setattr("store_farm.runner.adb_screencap", screencap)
    monkeypatch.setattr("store_farm.runner.foreground_package", lambda udid: "com.bbk.appstore")
    monkeypatch.setattr(
        "store_farm.runner.text_or_empty",
        lambda root, item: "搜狐视频-2026关注流国风盛典" if item.value.endswith("app_title") else "",
    )
    result = run_case(Device("vivo", "vivo", "SERIAL", "http://127.0.0.1:4723"), following_feed(), "stores.yaml", tmp_path)
    shot = Path(result.artifacts["screenshot"])
    assert result.status == "passed"
    assert shot.is_file()
    assert shot.read_bytes().startswith(b"\x89PNG")


def test_launcher_screen_is_not_reported_as_missing_from_the_store(tmp_path, monkeypatch):
    class Driver:
        def save_screenshot(self, path):
            Path(path).write_bytes(b"\x89PNG")

        @property
        def page_source(self):
            return '<hierarchy package="com.bbk.launcher2" />'

        def quit(self):
            pass

    monkeypatch.setattr("store_farm.runner.store_config", lambda *args, **kwargs: {**VIVO, "package": "com.bbk.appstore"})
    monkeypatch.setattr("store_farm.runner.connect", lambda *args, **kwargs: Driver())
    monkeypatch.setattr("store_farm.runner.perform_search", lambda *args, **kwargs: False)
    monkeypatch.setattr("store_farm.runner.wait_for_results", lambda *args, **kwargs: None)
    monkeypatch.setattr("store_farm.runner.find_all", lambda *args, **kwargs: [])
    result = run_case(Device("vivo", "vivo", "SERIAL", "http://127.0.0.1:4723"), following_feed(), "stores.yaml", tmp_path)
    assert result.status == "failed"
    assert result.message == "未打开应用市场"


SAMSUNG = {
    "package": "com.sec.android.app.samsungapps",
    "search_box": {"by": "id", "value": "com.sec.android.app.samsungapps:id/search_src_text"},
    "search_submit_keycode": 66,
    "result_cards": {
        "by": "xpath",
        "value": "//*[@resource-id='com.sec.android.app.samsungapps:id/search_list_item_container' or @resource-id='com.sec.android.app.samsungapps:id/chart_list_item_root']",
    },
    "title": {
        "by": "xpath",
        "value": "//*[@resource-id='com.sec.android.app.samsungapps:id/layout_list_itemly_centerly_pname' or @resource-id='com.sec.android.app.samsungapps:id/list_item_name']",
    },
    "developer": {"by": "id", "value": "REPLACE_WITH_DEVELOPER_ID"},
    "sponsored_badge": {"by": "id", "value": "com.sec.android.app.samsungapps:id/search_ad_title_ad_tag"},
}


def samsung_page() -> ET.Element:
    return ET.fromstring(
        """
        <hierarchy>
          <node resource-id="com.sec.android.app.samsungapps:id/search_list_item_container">
            <node resource-id="com.sec.android.app.samsungapps:id/layout_list_itemly_centerly_pname" text="搜狐新闻" />
          </node>
          <node resource-id="com.sec.android.app.samsungapps:id/chart_list_item_root">
            <node resource-id="com.sec.android.app.samsungapps:id/list_item_name" text="搜狐视频" />
          </node>
        </hierarchy>
        """
    )


def test_samsung_dual_title_ids_are_observed():
    observed = observe_hierarchy(samsung_page(), SAMSUNG, allow_sponsored=False)
    assert [row["title"] for row in observed] == ["搜狐新闻", "搜狐视频"]
    status, message = judge_results(following_feed(), observed)
    assert status == "passed"
    assert message == "ok"


def test_perform_search_uses_submit_keycode(monkeypatch):
    events: list[int] = []

    class Box:
        def click(self):
            return None

        def clear(self):
            return None

        def send_keys(self, text):
            self.text = text

    class Driver:
        pass

    monkeypatch.setattr("store_farm.runner.wait_find", lambda *args, **kwargs: Box())
    monkeypatch.setattr("store_farm.runner.adb_keyevent", lambda udid, keycode: events.append(keycode))
    monkeypatch.setattr("store_farm.runner.sleep", lambda *_: None)
    closed = perform_search(Driver(), SAMSUNG, "关注流", "SERIAL")
    assert closed is False
    assert events == [66]


def test_dump_fallback_judges_the_visible_page_when_the_driver_dies(tmp_path, monkeypatch):
    class Driver:
        def save_screenshot(self, path):
            Path(path).write_bytes(b"\x89PNG")

        @property
        def page_source(self):
            raise RuntimeError("socket hang up")

        def quit(self):
            pass

    monkeypatch.setattr("store_farm.runner.store_config", lambda *args, **kwargs: VIVO)
    monkeypatch.setattr("store_farm.runner.connect", lambda *args, **kwargs: Driver())
    monkeypatch.setattr("store_farm.runner.perform_search", lambda *args, **kwargs: False)
    monkeypatch.setattr("store_farm.runner.wait_for_results", lambda *args, **kwargs: None)
    monkeypatch.setattr("store_farm.runner.find_all", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("socket hang up")))
    monkeypatch.setattr("store_farm.runner.hierarchy", lambda udid: vivo_page())
    result = run_case(Device("vivo", "vivo", "SERIAL", "http://127.0.0.1:4723"), following_feed(), "stores.yaml", tmp_path)
    assert result.status == "passed"
    assert result.results[1]["rank"] == 2
