import smtplib
from email.message import EmailMessage
from pathlib import Path

from PIL import Image

from store_farm.mail import (
    MailConfig,
    build_message,
    device_result_line,
    load_mail,
    result_markdown,
    result_outcome,
    result_subject,
    send_mail,
)


def test_all_passed_markdown_names_every_channel():
    details = [
        device_result_line("vivo", "搜狐视频", True, 3, "未安装"),
        device_result_line("xiaomi", "搜狐视频", False, phase="未安装", reason="未打开应用市场"),
    ]
    body = result_markdown("2026-12-03", ["vivo"], ["xiaomi"], [], details=details)

    assert result_subject("2026-12-03", "关注流") == "2026-12-03渠道“关注流”测试结果"
    assert "日期： 2026-12-03" in body
    assert "测试结果： 通过1 个，失败1 个" in body
    assert "1. vivo 未安装：通过，“搜狐视频” 在首页第 3 位。" in body
    assert "2. xiaomi 未安装：失败，未打开应用市场" in body
    assert result_outcome([], ["xiaomi", "vivo"]) == "通过0 个，失败2 个"
    assert result_outcome(["xiaomi", "vivo"], []) == "全部通过"
    assert result_outcome([], ["xiaomi"], ["vivo"]) == "通过0 个，失败1 个，错误1 个"
    error_line = device_result_line("vivo", "搜狐视频", False, phase="未安装", reason="RuntimeError: device not found", outcome="error")
    assert error_line == "vivo 未安装：错误，RuntimeError: device not found"
    assert "失败" not in error_line


def test_message_shows_the_screenshots_inline(tmp_path: Path):
    shot = tmp_path / "xiaomi" / "installed" / "screen.png"
    shot.parent.mkdir(parents=True)
    Image.new("RGB", (8, 8), "red").save(shot)
    config = MailConfig(host="smtp.example.com", sender="a@b.c", recipients=("one@b.c", "two@b.c"), password="secret")
    body = result_markdown("2026-12-03", ["xiaomi"], [], [shot], tmp_path)
    message = build_message(config, result_subject("2026-12-03", "关注流"), body, [shot], tmp_path)
    html_body = message.get_body(preferencelist=("html",)).get_content()
    images = [part for part in message.walk() if part.get_content_type() == "image/png"]

    assert message["Subject"] == "2026-12-03渠道“关注流”测试结果"
    assert message["To"] == "one@b.c, two@b.c"
    assert isinstance(message, EmailMessage)
    assert 'src="cid:shot-0"' in html_body
    assert 'width="280"' in html_body
    assert "border:2px solid #ea8863" in html_body
    assert images[0]["Content-ID"] == "<shot-0>"
    assert "![xiaomi-installed](xiaomi-installed.png)" in message.get_body(preferencelist=("plain",)).get_content()
    failed = device_result_line("xiaomi", "搜狐视频", False)
    failed_body = result_markdown("2026-12-03", [], ["xiaomi"], [], details=[failed])
    failed_message = build_message(config, result_subject("2026-12-03", "关注流"), failed_body, [], tmp_path)
    failed_html = failed_message.get_body(preferencelist=("html",)).get_content()
    assert 'style="color:#d32f2f"' in failed_html
    assert "xiaomi 失败，“搜狐视频” 不在首页。" in failed_html
    allowed = device_result_line("samsung", "搜狐视频", True, phase="已安装", on_homepage=False)
    allowed_body = result_markdown("2026-12-03", ["samsung"], [], [], details=[allowed])
    allowed_html = build_message(config, result_subject("2026-12-03", "关注流"), allowed_body, [], tmp_path).get_body(preferencelist=("html",)).get_content()
    assert allowed == "samsung 已安装：通过，“搜狐视频” 不在首页。"
    assert 'style="color:#ef6c00"' in allowed_html
    assert "不在首页" in allowed_html


def test_screenshots_share_a_row_until_four(tmp_path: Path):
    shots = []
    for name in ("xiaomi", "vivo", "oppo", "huawei", "extra"):
        shot = tmp_path / name / "not-installed" / "screen.png"
        shot.parent.mkdir(parents=True)
        Image.new("RGB", (40, 80), "white").save(shot)
        shots.append(shot)
    config = MailConfig(host="smtp.example.com", sender="a@b.c", recipients=("x@y.z",))
    message = build_message(config, "标题", "正文\n", shots[:4], tmp_path)
    html_body = message.get_body(preferencelist=("html",)).get_content()
    assert html_body.count("<tr>") == 1
    assert html_body.count('width="150"') == 4
    wider = build_message(config, "标题", "正文\n", shots, tmp_path)
    wider_html = wider.get_body(preferencelist=("html",)).get_content()
    assert wider_html.count("<tr>") == 2


def test_send_skips_when_unconfigured_and_redacts_the_password():
    config = MailConfig(host="smtp.example.com", sender="a@b.c", recipients=("x@y.z",), password="secret-pass")

    def boom(cfg, message):
        raise smtplib.SMTPException(f"auth failed {cfg.password}")

    assert send_mail(MailConfig(), "标题", "正文").status == "skipped"
    failed = send_mail(config, "标题", "正文", transport=boom)
    assert failed.status == "error"
    assert "secret-pass" not in failed.message


def test_load_mail_reads_recipients(tmp_path: Path):
    path = tmp_path / "mail.yaml"
    path.write_text("host: smtp.example.com\nsender: a@b.c\nto:\n  - one@b.c\n  - two@b.c\n", encoding="utf-8")
    loaded = load_mail(path)
    assert loaded.recipients == ("one@b.c", "two@b.c")
    assert load_mail(tmp_path / "missing.yaml").host == ""
