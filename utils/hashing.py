"""
Hashing helpers used for duplicate-screenshot detection.

Two independent signals are used:

* **data hash** — a SHA-256 over the *normalized extracted match data*
  (sorted ``username:kills:deaths`` triples). This is the primary check: two
  screenshots of the same match produce the same data hash even if the images
  differ in compression or crop.

* **image hash** — a SHA-256 of the raw file, which catches a re-upload of the
  byte-identical image.

Why the image hash is NOT perceptual
------------------------------------
It used to be an 8×8 ``imagehash.average_hash``, and that was actively harmful
here. Average-hash shrinks an image to 64 pixels and thresholds each against
the mean — fine for telling a beach photo from a cat, hopeless for scoreboards.
Every Jailbird screenshot shares the same dark UI and column layout, and at 8×8
the text averages away entirely, so the hash describes the *panel* rather than
the *players*.

Measured on real submissions, distinct matches landed within **one bit** of each
other out of 64; two synthetic boards with completely different players hash
**identically**. So as the archive grew, genuinely new scoreboards started being
rejected as duplicates of unrelated old ones — and because rejected submissions
are never stored, the collisions were invisible in the data.

An exact byte hash cannot false-positive: two different files never collide. It
gives up matching a *re-encoded* copy of the same screenshot, but the data hash
already covers that — same match, same extracted rows, same data hash.
"""

from __future__ import annotations

import hashlib
from typing import Iterable


def data_hash_for_entries(entries: Iterable[dict]) -> str:
    """Return a stable SHA-256 hex digest for a set of scoreboard entries.

    Entries are normalized (lowercased username, integer stats) and sorted so
    that row order in the screenshot does not affect the result.
    """
    normalized = sorted(
        f"{e['username'].lower()}:{int(e['kills'])}:{int(e['deaths'])}"
        for e in entries
    )
    joined = "|".join(normalized)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def hash_image_bytes(image_bytes: bytes) -> str | None:
    """SHA-256 of the raw image file — spots a byte-identical re-upload.

    Deliberately exact rather than perceptual; see the module docstring for why
    a perceptual hash was rejecting real matches as duplicates.
    """
    if not image_bytes:
        return None
    return hashlib.sha256(image_bytes).hexdigest()
