"""The image worker's answers, asked in this process."""

from __future__ import annotations

import base64
import io

from PIL import ExifTags, Image, ImageCms

from app.services.image_worker import answer


def _picture(tmp_path, size: tuple[int, int], *, format: str = "PNG") -> str:
    path = tmp_path / f"picture.{format.lower()}"
    Image.new("RGB", size, (200, 40, 40)).save(path, format=format)
    return str(path)


def test_a_transparent_palette_picture_stays_transparent(tmp_path):
    path = tmp_path / "clear.png"
    picture = Image.new("P", (1000, 1000), 0)
    picture.putpalette([0, 0, 0, 255, 0, 0])
    picture.save(path, format="PNG", transparency=0)

    reply = answer({"path": str(path), "format": "PNG"}, 640)

    thumbnail = Image.open(io.BytesIO(base64.b64decode(reply["thumbnail"])))
    assert thumbnail.mode == "RGBA"
    assert thumbnail.getchannel("A").getpixel((10, 10)) == 0


def test_word_gets_a_jpeg_or_a_png_where_the_picture_is_see_through(tmp_path):
    for color, format in (((200, 40, 40), "JPEG"), ((200, 40, 40, 0), "PNG")):
        path = tmp_path / "picture.webp"
        mode = "RGBA" if len(color) == 4 else "RGB"
        Image.new(mode, (3000, 1000), color).save(path, lossless=True)

        reply = answer({"path": str(path), "format": "WEBP", "word": 2048}, 640)

        drawn = Image.open(io.BytesIO(base64.b64decode(reply["word"])))
        assert (drawn.format, drawn.mode, drawn.width) == (format, mode, 2048)


def test_a_picture_opens_only_as_its_own_format(tmp_path):
    reply = answer({"path": _picture(tmp_path, (900, 900)), "format": "JPEG"}, 640)

    assert "error" in reply


def test_a_picture_past_the_pixel_cap_is_not_decoded(tmp_path, monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10_000)

    reply = answer({"path": _picture(tmp_path, (900, 900)), "format": "PNG"}, 640)

    assert "error" in reply


def test_always_draws_even_a_small_picture(tmp_path):
    path = _picture(tmp_path, (300, 200))

    reply = answer({"path": path, "format": "PNG", "always": True}, 640)

    assert (reply["width"], reply["height"]) == (300, 200)


def test_an_uploaded_pictures_copies_are_drawn_only_where_they_differ(tmp_path):
    """A photo taken turned gets an upright copy in its own format, keeping
    its metadata and quality tables but saying it is upright, and a WebP
    copy no longer than the display edge. A picture already upright and
    small gets neither, and an animation gets neither however large."""
    path = tmp_path / "turned.jpg"
    exif = Image.Exif()
    exif[ExifTags.Base.Orientation] = 6
    exif[ExifTags.Base.Make] = "A camera"
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    Image.new("RGB", (3000, 1000), (200, 40, 40)).save(
        path, format="JPEG", exif=exif, icc_profile=icc, quality=60
    )

    reply = answer({"path": str(path), "format": "JPEG", "display": 2048}, 640)

    upright = Image.open(io.BytesIO(base64.b64decode(reply["upright"])))
    assert (upright.format, upright.size) == ("JPEG", (1000, 3000))
    assert upright.getexif()[ExifTags.Base.Orientation] == 1
    assert upright.getexif()[ExifTags.Base.Make] == "A camera"
    assert upright.info["icc_profile"] == icc
    with Image.open(path) as sent:
        assert upright.quantization == sent.quantization
    display = Image.open(io.BytesIO(base64.b64decode(reply["display"])))
    assert display.format == "WEBP"
    assert display.height == 2048 and display.width < display.height

    small = _picture(tmp_path, (900, 600), format="JPEG")
    assert answer({"path": small, "format": "JPEG", "display": 2048}, 640) == {}
    animation = tmp_path / "moving.gif"
    frames = [Image.new("RGB", (3000, 10), shade) for shade in ("red", "blue")]
    frames[0].save(animation, save_all=True, append_images=frames[1:])
    assert answer({"path": str(animation), "format": "GIF", "display": 2048}, 640) == {}
