from __future__ import annotations

import re
from xml.etree import ElementTree as ET


def point_in_bounds(bounds: str, x_ratio: float) -> tuple[int, int]:
    match = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds or "")
    if not match:
        raise RuntimeError(f"unexpected bounds {bounds}")
    x1, y1, x2, y2 = (int(item) for item in match.groups())
    return int(x1 + (x2 - x1) * x_ratio), int((y1 + y2) / 2)


def visible(node: ET.Element) -> bool:
    return node.get("displayed", "true") != "false" and bool(node.get("bounds"))


def label_of(node: ET.Element) -> str:
    return node.get("text") or node.get("content-desc") or ""
