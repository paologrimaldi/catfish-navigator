import io

from PIL import Image

from evals.run import make_photo


def jpeg(seed: str = "a", size: int | None = None, quality: int = 90, exif=None) -> bytes:
    img = Image.open(io.BytesIO(make_photo(seed)))
    if size:
        img = img.resize((size, size))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality, **({"exif": exif} if exif else {}))
    return buf.getvalue()
