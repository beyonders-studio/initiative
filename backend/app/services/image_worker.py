"""Drawing a picture smaller, in a worker process, for :mod:`worker_host`.

The host loads this module by path and calls :func:`start` with ``<edge>
<pixels> <address space bytes>``; this imports the standard library and
Pillow and nothing of Initiative.

A request is ``{"path", "format", "always"?}``: a picture's path on disk, the
one Pillow format it may be opened as, and whether it is drawn again however
small it is. The answer is ``{"thumbnail", "width", "height"}`` (a WebP,
base64), ``{"original": true, "width", "height"}`` for a picture already no
larger than the edge (unless ``always``), or ``{"error"}`` for bytes Pillow
will not draw. ``width`` and ``height`` are the picture's own, turned upright.

A request with ``"display": <edge>`` asks instead for the copies an uploaded
picture is kept with, each base64, and each only where it differs from the
picture as sent: ``"upright"``, the picture turned as its EXIF orientation
says, in its own format and with all its metadata, the orientation now
upright; and ``"display"``, a WebP no longer than that edge, drawn as a
thumbnail is. An animation gets neither, since a copy would keep one frame.

A request with ``"word": <edge>`` asks for the picture as Word can show it, no
longer than that edge: ``{"word"}``, a base64 JPEG, or a PNG where it is
see-through. An animation is its first frame.

A picture with more than ``<pixels>`` pixels is refused before it is
decoded, and the process's address space is bounded where the platform
allows it; a decode that runs out of memory is answered with
``"replace": true``, and the worker exits.
"""

from __future__ import annotations

import base64
import io
import warnings
from collections.abc import Callable
from typing import Any

from PIL import ExifTags, Image, ImageOps, JpegImagePlugin

_ORIENTATION = ExifTags.Base.Orientation


def _encoded(picture: Image.Image, format: str, **options: Any) -> str:
    out = io.BytesIO()
    picture.save(out, format=format, **options)
    return base64.b64encode(out.getvalue()).decode("ascii")


def _smaller(picture: Image.Image, edge: int, *, word: bool = False) -> str:
    """``picture`` no longer than ``edge`` on its longest side, as a WebP, or
    for ``word`` as a JPEG, or a PNG where it is see-through."""
    # WebP takes RGB or RGBA; palette and greyscale pictures are converted
    # first, keeping a palette's transparency, so they are resampled smoothly.
    # The colour profile stays unless converting leaves it describing other
    # colours. An animation keeps its first frame.
    icc_profile = picture.info.get("icc_profile")
    if picture.mode not in ("RGB", "RGBA"):
        clear = "A" in picture.getbands() or "transparency" in picture.info
        picture = picture.convert("RGBA" if clear else "RGB")
        icc_profile = None
    picture.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    if word and picture.mode == "RGBA":
        return _encoded(picture, "PNG", icc_profile=icc_profile)
    if word:
        return _encoded(picture, "JPEG", quality=90, icc_profile=icc_profile)
    return _encoded(picture, "WEBP", quality=80, method=4, icc_profile=icc_profile)


def answer(request: dict[str, Any], edge: int) -> dict[str, Any]:
    """What one request answers: a thumbnail, the original, an uploaded
    picture's copies, one Word can show, or an error."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(request["path"], formats=[request["format"]]) as opened:
                display = request.get("display")
                # A copy would keep one frame of an animation; a JPEG's
                # further images are a phone's depth or HDR maps, not frames.
                animated = getattr(opened, "is_animated", False)
                if display and animated and request["format"] != "JPEG":
                    return {}
                # The orientations ``exif_transpose`` turns a picture for, read
                # first: turning a TIFF takes the tag off the one it was read
                # from.
                turned = opened.getexif().get(_ORIENTATION) in range(2, 9)
                picture = ImageOps.exif_transpose(opened) or opened
                if display:
                    copies: dict[str, Any] = {}
                    if turned:
                        exif = picture.getexif()
                        exif[_ORIENTATION] = 1
                        options: dict[str, Any] = {"exif": exif}
                        for kept in ("icc_profile", "xmp"):
                            if picture.info.get(kept):
                                options[kept] = picture.info[kept]
                        if isinstance(opened, JpegImagePlugin.JpegImageFile):
                            options["qtables"] = opened.quantization
                            options["subsampling"] = JpegImagePlugin.get_sampling(
                                opened
                            )
                        copies["upright"] = _encoded(
                            picture, request["format"], **options
                        )
                    if max(picture.size) > display:
                        copies["display"] = _smaller(picture, display)
                    return copies
                if word := request.get("word"):
                    return {"word": _smaller(picture, word, word=True)}
                width, height = picture.size
                if max(picture.size) <= edge and not request.get("always"):
                    return {"original": True, "width": width, "height": height}
                thumbnail = _smaller(picture, edge)
    except MemoryError:
        return {"error": "the picture ran out of memory", "replace": True}
    except Exception as error:  # every decode failure is one answer
        return {"error": str(error) or type(error).__name__}
    return {"thumbnail": thumbnail, "width": width, "height": height}


def start(arguments: list[str]) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Set the process's bounds, and answer requests within them."""
    edge, pixels, address_space = (int(value) for value in arguments)
    Image.MAX_IMAGE_PIXELS = pixels
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (address_space, address_space))
    except ImportError, ValueError, OSError:
        pass
    return lambda request: answer(request, edge)
