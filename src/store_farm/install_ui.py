from __future__ import annotations

from xml.etree import ElementTree as ET

from .ui_xml import label_of, point_in_bounds, visible

INSTALL_LABELS = ("安装", "下载")
CONFIRM_LABELS = ("继续安装", "仍要安装", "允许", "完成", "同意")


def _parent_map(root: ET.Element) -> dict[ET.Element, ET.Element]:
    return {child: node for node in root.iter() for child in list(node)}


def _title_ids(title_id: str | set[str]) -> set[str]:
    return {title_id} if isinstance(title_id, str) else set(title_id)


def _matching_titles(node: ET.Element, title_id: str | set[str], app_title: str) -> list[ET.Element]:
    wanted = app_title.casefold()
    ids = _title_ids(title_id)
    return [
        item
        for item in node.iter("node")
        if item.get("resource-id") in ids and wanted in (item.get("text") or "").casefold()
    ]


def _label_matches(text: str, labels: tuple[str, ...]) -> bool:
    text = text.strip()
    # 三星等商店用「应用名 安装」，不能只做全等。
    return any(text == label or text.endswith(label) for label in labels)


def _labeled(node: ET.Element, labels: tuple[str, ...]) -> list[ET.Element]:
    return [item for item in node.iter("node") if visible(item) and _label_matches(label_of(item), labels)]


def install_tap_point(
    root: ET.Element,
    title_id: str | set[str],
    app_title: str,
    labels: tuple[str, ...] = INSTALL_LABELS,
) -> tuple[int, int]:
    titles = _matching_titles(root, title_id, app_title)
    if not titles:
        raise RuntimeError(f"search results do not include {app_title}")
    parents = _parent_map(root)
    current = parents.get(titles[0])
    while current is not None:
        buttons = _labeled(current, labels)
        owned_titles = _matching_titles(current, title_id, app_title)
        if buttons and len(owned_titles) == 1:
            return point_in_bounds(buttons[0].get("bounds") or "", 0.5)
        current = parents.get(current)
    raise RuntimeError(f"install button not found for {app_title}")


def confirm_tap_point(root: ET.Element, labels: tuple[str, ...] = CONFIRM_LABELS) -> tuple[int, int] | None:
    nodes = [item for item in root.iter("node") if visible(item)]
    for label in labels:
        for node in nodes:
            if label_of(node) == label:
                return point_in_bounds(node.get("bounds") or "", 0.5)
    return None
