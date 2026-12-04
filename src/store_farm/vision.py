from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .models import CaseResult


@dataclass(frozen=True)
class VisionVerdict:
    present: bool | None
    rank: int | None
    detail: str


def parse_verdict(text: str) -> VisionVerdict:
    found = None
    for match in re.finditer(r"\{[^{}]*\}", text):
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            continue
        if isinstance(data.get("present"), bool):
            found = data
    if found is None:
        return VisionVerdict(None, None, "图片模型没有返回是否包含")
    rank = found.get("rank")
    if isinstance(rank, float) and rank.is_integer():
        rank = int(rank)
    if isinstance(rank, bool) or not isinstance(rank, int) or rank < 1:
        rank = None
    present = bool(found["present"])
    return VisionVerdict(present, rank, "present" if present else "absent")


def judge_image(path: Path, title: str, timeout: float = 120) -> VisionVerdict:
    binary = _agent_binary()
    if binary is None:
        return VisionVerdict(None, None, "未找到图片模型命令 agent")
    command = [binary, "--print", "--mode", "ask", "--trust", "--output-format", "text"]
    model = os.environ.get("STORE_FARM_VISION_MODEL", "").strip()
    if model:
        command.extend(["--model", model])
    command.append(_prompt(path, title))
    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return VisionVerdict(None, None, "图片模型超时")
    if completed.returncode != 0 and not (completed.stdout or "").strip():
        return VisionVerdict(None, None, "图片模型调用失败")
    return parse_verdict(completed.stdout or "")


def apply_screenshot_verdict(result: CaseResult, title: str, max_rank: int | None, judge) -> CaseResult:
    if result.status == "passed" or "未打开应用市场" in result.message:
        return result
    folded = title.casefold()
    if any(folded in str(row.get("title", "")).casefold() for row in result.results):
        return result
    shot = result.artifacts.get("screenshot", "")
    path = Path(shot) if shot else None
    if path is None or not path.is_file() or path.stat().st_size <= 0:
        return result
    try:
        verdict = judge(path, title)
    except Exception as exc:  # noqa: BLE001
        verdict = VisionVerdict(None, None, f"{type(exc).__name__}: {exc}")
    if verdict.present is None:
        result.status = "failed"
        result.message = "截图未能判定"
        result.artifacts["vision"] = verdict.detail[:200]
        return result
    if not verdict.present:
        result.status = "failed"
        result.message = f"expected app not found: {title}"
        result.artifacts["vision"] = "absent"
        return result
    rank = verdict.rank
    result.results.append({"rank": rank, "title": title, "developer": "", "sponsored": False})
    result.artifacts["vision"] = f"present:{rank if rank is not None else ''}"
    if rank is not None and max_rank and rank > max_rank:
        result.status = "failed"
        result.message = f"rank too low for {title}: {rank}"
        return result
    result.status = "passed"
    result.message = "ok"
    return result


def _agent_binary() -> str | None:
    found = shutil.which("agent")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "agent"
    if local.is_file():
        return str(local)
    return None


def _prompt(path: Path, title: str) -> str:
    return (
        "只读这一张应用商店截图，不要修改文件，不要运行命令，不要搜索仓库。"
        f"图片绝对路径：{path}。"
        f"判断搜索结果列表中是否有标题包含「{title}」的应用卡片。"
        "不要把顶部或底部水印里的文字当成应用卡片。"
        "带广告标记的卡片不计入名次。"
        "只输出一个 JSON 对象，包含 present 和 rank。"
        "present 为布尔值。rank 为不含广告的自然结果名次，第一张自然结果是 1；不包含该应用时 rank 为 null。"
    )
