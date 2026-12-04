import subprocess
from pathlib import Path

from store_farm.models import CaseResult
from store_farm.vision import (
    VisionVerdict,
    apply_screenshot_verdict,
    judge_image,
    parse_verdict,
)


def test_parse_verdict_uses_the_last_json_object():
    text = '说明\n{"present": false}\n{"present": true, "rank": 2}'
    verdict = parse_verdict(text)
    assert verdict.present is True
    assert verdict.rank == 2


def test_parse_verdict_rejects_prose_without_json():
    verdict = parse_verdict("画面里有搜狐视频")
    assert verdict.present is None


def test_judge_image_sends_the_screenshot_to_the_agent(tmp_path: Path, monkeypatch):
    shot = tmp_path / "screen.png"
    shot.write_bytes(b"png")
    seen = {}

    def fake_run(command, check, capture_output, text, timeout):
        seen["command"] = command
        seen["timeout"] = timeout
        return subprocess.CompletedProcess(command, 0, stdout='{"present": true, "rank": 1}', stderr="")

    monkeypatch.setattr("store_farm.vision._agent_binary", lambda: "/usr/bin/agent")
    monkeypatch.setattr("store_farm.vision.subprocess.run", fake_run)
    verdict = judge_image(shot, "搜狐视频", timeout=5)
    assert verdict.present is True
    assert verdict.rank == 1
    assert seen["command"][:5] == ["/usr/bin/agent", "--print", "--mode", "ask", "--trust"]
    assert "搜狐视频" in seen["command"][-1]
    assert str(shot) in seen["command"][-1]
    assert seen["timeout"] == 5


def test_store_not_open_is_not_sent_to_the_model(tmp_path: Path):
    called = []
    result = CaseResult("xiaomi", "xiaomi", "search", "failed", "未打开应用市场", [], {"screenshot": str(tmp_path / "missing.png")})
    apply_screenshot_verdict(result, "搜狐视频", 10, lambda path, title: called.append(path))
    assert called == []
    assert result.message == "未打开应用市场"


def test_absent_screenshot_stays_off_the_homepage(tmp_path: Path):
    shot = tmp_path / "screen.png"
    shot.write_bytes(b"png")
    result = CaseResult("xiaomi", "xiaomi", "search", "error", "socket hang up", [], {"screenshot": str(shot)})
    apply_screenshot_verdict(result, "搜狐视频", 10, lambda path, title: VisionVerdict(False, None, "absent"))
    assert result.status == "failed"
    assert result.artifacts["vision"] == "absent"
