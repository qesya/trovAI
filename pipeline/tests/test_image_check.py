import hashlib
import struct

from trovai_pipeline.image_check import image_size, which_was_analyzed


def jpeg(width: int, height: int) -> bytes:
    sof = b"\xff\xc0" + struct.pack(">HBHH", 17, 8, height, width) + b"\x03" + b"\x00" * 9
    return b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x00" * 9 + sof + b"\xff\xd9"


def png(width: int, height: int) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", width, height) + b"\x08\x02\x00\x00\x00"


def test_image_size_without_libraries():
    assert image_size(jpeg(1200, 1600)) == (1200, 1600)
    assert image_size(png(200, 200)) == (200, 200)
    assert image_size(b"non un'immagine") is None


def test_which_image_was_analyzed():
    full, thumb = jpeg(1200, 1600), jpeg(200, 200)
    assert which_was_analyzed(hashlib.sha256(full).hexdigest(), full, thumb) == "foto grande"
    assert which_was_analyzed(hashlib.sha256(thumb).hexdigest(), full, thumb) == "MINIATURA"
    assert which_was_analyzed("altro", full, thumb).startswith("diversa")
    assert which_was_analyzed(None, full, thumb) == "non analizzata"
