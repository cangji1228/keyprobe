from __future__ import annotations

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT_CANDIDATES = (
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
)

OUTPUT_WIDTH = 401
BORDER = 2
HEADER = 62
ACCENT = (234, 136, 99)
BAR = (255, 248, 242)


def font_path() -> str:
    for candidate in FONT_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    raise FileNotFoundError("no CJK font found for screenshot watermark")


def apply_watermark(path: str | Path, line: str) -> None:
    image_path = Path(path)
    source = Image.open(image_path).convert("RGB")
    inner_width = OUTPUT_WIDTH - BORDER * 2
    scaled_height = max(1, round(source.height * inner_width / source.width))
    shot = source.resize((inner_width, scaled_height), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (OUTPUT_WIDTH, BORDER + HEADER + scaled_height + BORDER), ACCENT)
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((BORDER, BORDER, OUTPUT_WIDTH - BORDER - 1, BORDER + HEADER - 1), fill=BAR)
    canvas.paste(shot, (BORDER, BORDER + HEADER))
    size = 26
    font = ImageFont.truetype(font_path(), size=size)
    while size > 14 and draw.textlength(line, font=font) > inner_width - 24:
        size -= 1
        font = ImageFont.truetype(font_path(), size=size)
    text_box = draw.textbbox((0, 0), line, font=font)
    text_width = text_box[2] - text_box[0]
    text_height = text_box[3] - text_box[1]
    x = (OUTPUT_WIDTH - text_width) / 2 - text_box[0]
    y = BORDER + (HEADER - text_height) / 2 - text_box[1]
    draw.text((x, y), line, font=font, fill=ACCENT)
    canvas.save(image_path)


def email_png(path: str | Path, width: int) -> bytes:
    image = Image.open(path).convert("RGB")
    if image.width != width:
        height = max(1, round(image.height * width / image.width))
        image = image.resize((width, height), Image.Resampling.LANCZOS)
    buffer = BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()
