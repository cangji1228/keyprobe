from __future__ import annotations

import html
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path

from .config import read_yaml
from .models import ActionResult
from .watermark import email_png


@dataclass(frozen=True)
class MailConfig:
    host: str = ""
    port: int = 465
    ssl: bool = True
    starttls: bool = False
    username: str = ""
    password: str = ""
    sender: str = ""
    recipients: tuple[str, ...] = ()


def load_mail(path: str | Path) -> MailConfig:
    file = Path(path)
    if not file.is_file():
        return MailConfig()
    raw = read_yaml(file)
    recipients = raw.get("to") or []
    if isinstance(recipients, str):
        recipients = [recipients]
    return MailConfig(
        host=str(raw.get("host") or "").strip(),
        port=int(raw.get("port") or 465),
        ssl=bool(raw.get("ssl", True)),
        starttls=bool(raw.get("starttls", False)),
        username=str(raw.get("username") or "").strip(),
        password=str(raw.get("password") or ""),
        sender=str(raw.get("sender") or "").strip(),
        recipients=tuple(str(item).strip() for item in recipients if str(item).strip()),
    )


def result_subject(day: str, keyword: str) -> str:
    return f"{day}渠道“{keyword}”测试结果"


def oaid_subject(day: str) -> str:
    return f"{day} OAID 重置结果"


def result_outcome(passed: list[str], failed: list[str], errors: list[str] | None = None) -> str:
    error_count = len(errors or [])
    if not failed and not error_count and passed:
        return "全部通过"
    text = f"通过{len(passed)} 个，失败{len(failed)} 个"
    if error_count:
        text += f"，错误{error_count} 个"
    return text


def device_result_line(
    device_id: str,
    app_title: str,
    ok: bool,
    rank: int | None = None,
    phase: str = "",
    reason: str = "",
    retries: int = 0,
    on_homepage: bool = True,
    outcome: str = "failed",
) -> str:
    name = f"“{app_title}”"
    if ok and not on_homepage:
        body = f"通过，{name} 不在首页。"
    elif ok and rank is not None:
        body = f"通过，{name} 在首页第 {rank} 位。"
    elif ok:
        body = f"通过，{name} 在首页。"
    elif outcome == "error":
        body = f"错误，{reason}" if reason else "错误。"
    elif reason:
        body = f"失败，{reason}"
    else:
        body = f"失败，{name} 不在首页。"
    if not ok and retries > 0:
        clause = f"重试{retries}次，{'均出错' if outcome == 'error' else '均失败'}"
        body = body[:-1] + f"，{clause}。" if body.endswith("。") else f"{body}，{clause}"
    head = f"{device_id} {phase}".strip()
    return f"{head}：{body}" if phase else f"{device_id} {body}"


def image_label(path: Path, output: Path | None = None) -> str:
    if output is not None:
        try:
            parts = path.resolve().relative_to(output.resolve()).parts
        except ValueError:
            parts = path.parts
        if len(parts) >= 2:
            return f"{parts[0]}-{parts[1]}"
    return path.stem


def result_markdown(
    day: str,
    passed: list[str],
    failed: list[str],
    images: list[Path],
    output: Path | None = None,
    details: list[str] | None = None,
    errors: list[str] | None = None,
) -> str:
    lines = [
        f"日期： {day}",
        f"测试结果： {result_outcome(passed, failed, errors)}",
    ]
    for index, detail in enumerate(details or [], start=1):
        lines.append(f"{index}. {detail}")
    lines.extend([
        "",
        "截图：",
        "",
    ])
    if not images:
        lines.append("无")
    for image in images:
        label = image_label(image, output)
        lines.append(f"![{label}]({label}{image.suffix or '.png'})")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def oaid_line(device_id: str, ok: bool) -> str:
    return f"oaid 重置成功 {device_id}" if ok else f"重置 oaid 失败 {device_id}"


def oaid_markdown(day: str, lines: list[str]) -> str:
    body = "\n".join(lines) if lines else "无"
    return f"日期： {day}\n{body}\n"


def email_columns(count: int) -> int:
    if count <= 1:
        return 1
    return min(4, count)


def email_image_width(columns: int) -> int:
    return {1: 280, 2: 280, 3: 200, 4: 150}[columns]


def _html(body: str, images: list[Path], output: Path | None) -> str:
    paragraphs = []
    for line in body.splitlines():
        if not line.strip() or line.startswith("!["):
            continue
        text = html.escape(line)
        if "失败，" in line or "错误，" in line:
            paragraphs.append(f'<p style="color:#d32f2f">{text}</p>')
        elif "通过，" in line and "不在首页" in line:
            paragraphs.append(f'<p style="color:#ef6c00">{text}</p>')
        else:
            paragraphs.append(f"<p>{text}</p>")
    columns = email_columns(len(images))
    width = email_image_width(columns)
    rows = []
    for start in range(0, len(images), columns):
        cells = []
        for offset, image in enumerate(images[start : start + columns]):
            index = start + offset
            label = html.escape(image_label(image, output))
            cells.append(
                "<td style=\"padding:4px 6px 10px 0;vertical-align:top\">"
                f'<img src="cid:shot-{index}" alt="{label}" width="{width}" '
                f'style="width:{width}px;height:auto;border:2px solid #ea8863;display:block">'
                f'<div style="font-size:12px;line-height:1.4;color:#666;margin-top:4px">{label}</div>'
                "</td>"
            )
        rows.append("<tr>" + "".join(cells) + "</tr>")
    gallery = f'<table role="presentation" cellspacing="0" cellpadding="0">{"".join(rows)}</table>' if rows else ""
    return "<html><body>" + "".join(paragraphs) + gallery + "</body></html>"


def build_message(config: MailConfig, subject: str, body: str, images: list[Path], output: Path | None = None) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = config.sender
    message["To"] = ", ".join(config.recipients)
    message.set_content(body)
    message.add_alternative(_html(body, images, output), subtype="html")
    if images:
        related = message.get_payload()[-1]
        width = email_image_width(email_columns(len(images)))
        for index, image in enumerate(images):
            related.add_related(
                email_png(image, width),
                maintype="image",
                subtype="png",
                cid=f"<shot-{index}>",
                filename=f"{image_label(image, output)}.png",
            )
    return message


def smtp_send(config: MailConfig, message: EmailMessage) -> None:
    if config.ssl:
        with smtplib.SMTP_SSL(config.host, config.port, timeout=30) as client:
            _login(client, config)
            client.send_message(message)
        return
    with smtplib.SMTP(config.host, config.port, timeout=30) as client:
        if config.starttls:
            client.starttls()
        _login(client, config)
        client.send_message(message)


def _login(client: smtplib.SMTP, config: MailConfig) -> None:
    if config.username:
        client.login(config.username, config.password)


def _redact(text: str, secret: str) -> str:
    if secret:
        return text.replace(secret, "***")
    return text


def send_mail(
    config: MailConfig,
    subject: str,
    body: str,
    images: list[Path] | None = None,
    output: Path | None = None,
    transport=smtp_send,
) -> ActionResult:
    shots = list(images or [])
    if not config.host or not config.sender or not config.recipients:
        return ActionResult("-", "mail", "skipped", "mail is not configured")
    try:
        transport(config, build_message(config, subject, body, shots, output))
    except (OSError, smtplib.SMTPException) as exc:
        return ActionResult("-", "mail", "error", _redact(f"{type(exc).__name__}: {exc}", config.password))
    return ActionResult("-", "mail", "passed", f"sent {subject}")
