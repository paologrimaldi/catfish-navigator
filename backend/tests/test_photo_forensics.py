import io

import pytest
from PIL import ExifTags, Image, PngImagePlugin

from app.photos.forensics import BadImage, clean_copy, hash_distance, open_image, phash, read_metadata

from .images import jpeg


def test_fingerprint_survives_resizing_but_separates_photos():
    a = phash(open_image(jpeg("a")))
    assert hash_distance(a, phash(open_image(jpeg("a", size=150, quality=40)))) <= 6
    for other in "bcdef":
        assert hash_distance(a, phash(open_image(jpeg(other)))) >= 22


def _with_exif() -> bytes:
    exif = Image.Exif()
    exif[ExifTags.Base.Make] = "Canon"
    exif[ExifTags.Base.Model] = "Canon EOS R6"
    exif[ExifTags.Base.Software] = "Adobe Photoshop 26.0"
    exif.get_ifd(ExifTags.IFD.Exif)[ExifTags.Base.DateTimeOriginal] = "2024:05:01 10:00:00"
    exif.get_ifd(ExifTags.IFD.GPSInfo)[ExifTags.GPS.GPSLatitude] = (51.0, 30.0, 12.0)
    return jpeg(exif=exif)


def test_metadata_reports_location_without_coordinates():
    m = read_metadata(_with_exif())
    assert m.camera == "Canon EOS R6" and m.taken_at == "2024:05:01 10:00:00"
    assert m.has_location and "51" not in m.model_dump_json(exclude={"phash"})
    assert m.generator is None


def test_copies_sent_out_carry_no_metadata_and_fit_the_limit():
    out = clean_copy(_with_exif(), max_bytes=20_000)
    assert len(out) <= 20_000
    assert not Image.open(io.BytesIO(out)).getexif()
    assert b"Canon" not in out


def _png(**text) -> bytes:
    info = PngImagePlugin.PngInfo()
    for k, v in text.items():
        info.add_text(k, v)
    buf = io.BytesIO()
    open_image(jpeg()).save(buf, "PNG", pnginfo=info)
    return buf.getvalue()


def test_generator_markers():
    assert read_metadata(_png(parameters="a man\nSteps: 20, Sampler: Euler a")).generator == "Stable Diffusion"
    assert read_metadata(_png(Software="Midjourney 8")).generator == "Midjourney"
    assert read_metadata(jpeg() + b"digitalSourceType/trainedAlgorithmicMedia").generator
    # An AI touch-up of a real photo, or a caption that mentions a generator, isn't a generated photo.
    assert read_metadata(jpeg() + b"/compositeWithTrainedAlgorithmicMedia").generator is None
    assert read_metadata(_png(Comment="not made with midjourney")).generator is None


def test_non_images_are_refused():
    with pytest.raises(BadImage):
        open_image(b"<svg/>")
