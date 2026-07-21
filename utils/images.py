"""
Image validation and light preprocessing helpers.

- Magic-byte check (don't trust Content-Type / extension alone)
- Optional downscale of huge screenshots so OCR stays fast
"""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)

# Common image signatures
_SIGNATURES: list[tuple[bytes, str]] = [
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"\xff\xd8\xff", "jpeg"),
    (b"RIFF", "webp"),  # WebP starts with RIFF....WEBP
    (b"GIF87a", "gif"),
    (b"GIF89a", "gif"),
]


def looks_like_image(data: bytes) -> bool:
    """True if the first bytes match a known image format."""
    if not data or len(data) < 12:
        return False
    for sig, kind in _SIGNATURES:
        if data.startswith(sig):
            if kind == "webp":
                # RIFF....WEBP
                return len(data) >= 12 and data[8:12] == b"WEBP"
            return True
    return False


def maybe_downscale(image_bytes: bytes, max_side: int = 2200) -> bytes:
    """
    If the image is very large, shrink it before OCR.

    Huge 4K screenshots waste time and RAM without helping accuracy on a
    text-heavy scoreboard. Returns original bytes on any failure.
    """
    try:
        import cv2
        import numpy as np

        buf = np.frombuffer(image_bytes, dtype=np.uint8)
        img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
        if img is None:
            return image_bytes

        h, w = img.shape[:2]
        longest = max(h, w)
        if longest <= max_side:
            return image_bytes

        scale = max_side / float(longest)
        new_w = max(1, int(w * scale))
        new_h = max(1, int(h * scale))
        resized = cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_AREA)
        ok, encoded = cv2.imencode(".png", resized)
        if not ok:
            return image_bytes
        log.info(
            "Downscaled screenshot %dx%d → %dx%d for faster OCR",
            w, h, new_w, new_h,
        )
        return encoded.tobytes()
    except Exception:
        log.exception("Downscale failed; using original bytes")
        return image_bytes
