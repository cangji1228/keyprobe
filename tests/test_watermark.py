from pathlib import Path

from PIL import Image

from store_farm.watermark import apply_watermark


def test_watermark_draws_a_bar(tmp_path: Path):
    shot = tmp_path / "screen.png"
    Image.new("RGB", (900, 400), "white").save(shot)

    apply_watermark(shot, "未安装搜狐视频APP · 2026-12-03")

    image = Image.open(shot)
    assert image.size[0] == 401
    assert image.getpixel((0, 0)) == (234, 136, 99)
    assert image.getpixel((6, 8))[0] > 240
    assert image.getpixel((200, image.height - 1)) == (234, 136, 99)
