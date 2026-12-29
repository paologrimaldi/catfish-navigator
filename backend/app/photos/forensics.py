"""What the image file itself can tell us. Runs locally; nothing leaves the machine."""

import io
import math
import re

import pillow_heif
from PIL import ExifTags, Image, ImageOps, UnidentifiedImageError

from .report import Metadata

pillow_heif.register_heif_opener()

MAX_PIXELS = 60_000_000
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP", "HEIF", "GIF", "BMP", "TIFF", "MPO"}

_GENERATORS = re.compile(
    r"stable[ _-]?diffusion|midjourney|dall[·\-. ]?e|adobe firefly|comfyui|automatic1111|invokeai|novelai|"
    r"leonardo\.ai|ideogram|gpt-image|imagen \d|flux\.1",
    re.IGNORECASE,
)
# IPTC's standard marker for fully AI-generated media, written into XMP/C2PA by several generators.
# "compositeWithTrainedAlgorithmicMedia" (a real photo with an AI edit) must not match.
_IPTC_AI = re.compile(rb"(?<![A-Za-z])trainedAlgorithmicMedia")


class BadImage(ValueError):
    pass


def open_image(data: bytes) -> Image.Image:
    try:
        img = Image.open(io.BytesIO(data))
        if img.format not in ALLOWED_FORMATS:
            raise BadImage("That image type isn't supported")
        if img.width * img.height > MAX_PIXELS:
            raise BadImage("That image has too many pixels")
        img.load()
        return img
    except BadImage:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError) as e:
        raise BadImage("That file isn't a readable image") from e


_DCT_COS = [[math.cos(math.pi * (2 * x + 1) * u / 64) for x in range(32)] for u in range(8)]


def phash(img: Image.Image) -> str:
    """64-bit perceptual hash: survives resizing and recompression, not heavy cropping."""
    small = ImageOps.exif_transpose(img).convert("L").resize((32, 32), Image.Resampling.LANCZOS)
    raw = small.tobytes()
    px = [raw[y * 32: y * 32 + 32] for y in range(32)]
    rows = [[sum(p * c for p, c in zip(row, cos)) for cos in _DCT_COS] for row in px]
    coef = [sum(rows[y][u] * _DCT_COS[v][y] for y in range(32)) for v in range(8) for u in range(8)]
    median = sorted(coef[1:])[31]  # skip the DC term, which is only overall brightness
    bits = 0
    for c in coef:
        bits = bits << 1 | (c > median)
    return f"{bits:016x}"


def hash_distance(a: str, b: str) -> int:
    return (int(a, 16) ^ int(b, 16)).bit_count()


def _text(v) -> str | None:
    if isinstance(v, bytes):
        v = v.decode("utf-8", "ignore")
    v = str(v).replace("\x00", "").strip() if v is not None else ""
    return v[:120] or None


def _generator(img: Image.Image, data: bytes, software: str | None) -> str | None:
    # Stable Diffusion front ends write the prompt and settings into PNG text chunks.
    params = img.info.get("parameters")
    if isinstance(params, str) and "Steps:" in params and "Sampler:" in params:
        return "Stable Diffusion"
    if isinstance(img.info.get("workflow"), str) and '"nodes"' in img.info["workflow"]:
        return "ComfyUI"
    # Only fields that name the creating tool. A caption or comment that merely mentions one proves nothing.
    for v in (software, img.info.get("Software")):
        if isinstance(v, str) and (m := _GENERATORS.search(v)):
            return m.group()
    if _IPTC_AI.search(data):
        return "an AI image generator (content credentials)"
    return None


def read_metadata(data: bytes) -> Metadata:
    img = open_image(data)
    exif = img.getexif()
    sub = exif.get_ifd(ExifTags.IFD.Exif)
    make, model = _text(exif.get(ExifTags.Base.Make)), _text(exif.get(ExifTags.Base.Model))
    if make and model and model.lower().startswith(make.lower()):
        make = None
    software = _text(exif.get(ExifTags.Base.Software))
    return Metadata(
        format=img.format or "?", width=img.width, height=img.height, phash=phash(img),
        camera=" ".join(x for x in (make, model) if x) or None,
        software=software,
        taken_at=_text(sub.get(ExifTags.Base.DateTimeOriginal)),
        has_location=bool(exif.get_ifd(ExifTags.IFD.GPSInfo)),
        generator=_generator(img, data, software),
    )


def clean_copy(data: bytes, *, max_side: int = 1600, max_bytes: int | None = None) -> bytes:
    """A re-encoded JPEG with no metadata: the only version ever sent to an outside service or the browser."""
    img = ImageOps.exif_transpose(open_image(data)).convert("RGB")
    img.thumbnail((max_side, max_side))
    quality = 90
    while True:
        out = io.BytesIO()
        fresh = Image.new("RGB", img.size)
        fresh.paste(img)
        fresh.save(out, "JPEG", quality=quality)
        if max_bytes is None or out.tell() <= max_bytes:
            return out.getvalue()
        if quality > 60:
            quality -= 10
        else:
            img.thumbnail((img.width * 3 // 4, img.height * 3 // 4))
