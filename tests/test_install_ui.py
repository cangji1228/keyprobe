from xml.etree import ElementTree as ET

import pytest

from store_farm.install_ui import confirm_tap_point, install_tap_point

PAGE = """
<hierarchy>
  <node resource-id="list">
    <node resource-id="card">
      <node resource-id="title" text="乐视视频" bounds="[0,0][10,10]" />
      <node content-desc="安装" bounds="[0,10][10,20]" />
    </node>
    <node resource-id="card">
      <node resource-id="title" text="搜狐视频-2026关注流国风盛典" bounds="[0,30][10,40]" />
      <node content-desc="安装" bounds="[20,30][40,50]" />
    </node>
  </node>
</hierarchy>
"""


def test_install_tap_hits_the_matching_card():
    assert install_tap_point(ET.fromstring(PAGE), "title", "搜狐视频") == (30, 40)


def test_install_tap_accepts_multiple_title_ids():
    root = ET.fromstring(
        """
        <hierarchy>
          <node resource-id="card">
            <node resource-id="list_item_name" text="搜狐视频" bounds="[0,0][10,10]" />
            <node content-desc="搜狐视频 安装" bounds="[20,0][40,20]" />
          </node>
        </hierarchy>
        """
    )
    assert install_tap_point(root, {"list_item_name", "pname"}, "搜狐视频") == (30, 10)


def test_install_tap_reports_a_missing_app():
    with pytest.raises(RuntimeError, match="乐视视频"):
        install_tap_point(ET.fromstring(PAGE), "title", "乐视视频不存在")


def test_confirm_tap_prefers_the_installer_dialog():
    root = ET.fromstring(
        """
        <hierarchy>
          <node text="取消" bounds="[0,0][10,10]" />
          <node text="继续安装" bounds="[20,20][80,40]" />
        </hierarchy>
        """
    )
    assert confirm_tap_point(root) == (50, 30)
