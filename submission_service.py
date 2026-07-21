"""
Shared scoreboard-processing pipeline.

Both the scrim-channel listener and the /force command funnel through
:func:`process_image_submission` so the OCR, duplicate-detection, and
stat-update behaviour is identical no matter how the image arrives.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from enum import Enum, auto

import discord

import config
from database import Database, PlayerStats, SubmissionRecord
from ocr import engine
from utils import data_hash_for_entries, hash_image_bytes

log = logging.getLogger(__name__)

# Serialize (or lightly bound) OCR so a burst of uploads queues instead of
# running many EasyOCR passes concurrently on a shared, CPU-bound reader.
_OCR_SEMAPHORE = asyncio.Semaphore(max(1, config.OCR_MAX_CONCURRENCY))


class SubmitStatus(Enum):
    """Outcome of processing one screenshot."""

    OK = auto()             # recorded successfully
    DUPLICATE = auto()      # already submitted; stats unchanged
    NO_PLAYERS = auto()     # OCR found no valid player rows
    DECODE_ERROR = auto()   # bytes weren't a decodable image
    INVALID_IMAGE = auto()  # magic bytes don't look like an image
    RATE_LIMITED = auto()   # too many submissions from this user
    OCR_ERROR = auto()      # the pipeline raised unexpectedly
    DB_ERROR = auto()       # persistence failed


@dataclass(slots=True)
class ProcessResult:
    status: SubmitStatus
    entries: list[dict] | None = None      # this match's per-player K/D
    record: SubmissionRecord | None = None
    #: username.lower() -> updated cumulative PlayerStats (totals + kdr + link)
    totals: dict[str, PlayerStats] | None = None
    #: id of the pre-existing submission when status is DUPLICATE
    duplicate_id: int | None = None
    #: Player rows OCR couldn't read. Non-empty means what was recorded is an
    #: incomplete scoreboard, and the reply says so.
    dropped: list = field(default_factory=list)
    #: When a moderator forced a submission through, the id of the earlier
    #: submission it would otherwise have been rejected as a duplicate of.
    forced_over: int | None = None


def is_image_attachment(attachment: discord.Attachment) -> bool:
    """True if an attachment looks like a supported image."""
    ctype = (attachment.content_type or "").split(";")[0].strip().lower()
    if ctype in config.ALLOWED_CONTENT_TYPES:
        return True
    return attachment.filename.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))


async def process_image_submission(
    db: Database, image_bytes: bytes, submitter_id: str, force: bool = False
) -> ProcessResult:
    """Run OCR -> dedup -> persist for one screenshot and report the outcome.

    ``force`` records the match even if it looks like a duplicate — the
    moderator override for when the bot is wrong. Duplicate detection can
    misfire: two different matches whose OCR happened to yield the same rows
    produce the same data hash, which is likelier than it sounds when rows get
    dropped and only a few players are read.
    """
    from utils.images import looks_like_image

    # --- Fast rejects ------------------------------------------------------
    if not looks_like_image(image_bytes):
        return ProcessResult(SubmitStatus.INVALID_IMAGE)

    # --- OCR (blocking -> worker thread, serialized by the semaphore) ------
    try:
        async with _OCR_SEMAPHORE:
            result = await asyncio.to_thread(engine.extract, image_bytes)
    except ValueError:
        return ProcessResult(SubmitStatus.DECODE_ERROR)
    except Exception:  # noqa: BLE001
        log.exception("OCR pipeline crashed")
        return ProcessResult(SubmitStatus.OCR_ERROR)

    if not result.ok:
        return ProcessResult(SubmitStatus.NO_PLAYERS, dropped=result.dropped)

    entries = [e.as_dict() for e in result.entries]

    # --- Duplicate detection ----------------------------------------------
    data_hash = data_hash_for_entries(entries)
    image_hash = hash_image_bytes(image_bytes)
    duplicate = await db.find_duplicate(data_hash, image_hash)
    forced_over: int | None = None

    if duplicate is not None:
        if not force:
            return ProcessResult(
                SubmitStatus.DUPLICATE, entries=entries,
                duplicate_id=duplicate.id, dropped=result.dropped,
            )
        forced_over = duplicate.id
        # submissions.data_hash is UNIQUE, so an identical hash can't be
        # inserted alongside the row it duplicates. Salt this one so it can
        # co-exist. Future uploads still compute the clean hash and match the
        # ORIGINAL submission, so ordinary dedup is unaffected.
        data_hash = f"{data_hash}:forced:{uuid.uuid4().hex[:12]}"
        log.info("Forcing submission through despite duplicate #%d "
                 "(submitter %s)", duplicate.id, submitter_id)

    # --- Persist & update cumulative stats --------------------------------
    try:
        record = await db.apply_submission(
            entries=entries,
            data_hash=data_hash,
            image_hash=image_hash,
            submitter_id=submitter_id,
        )
    except Exception:  # noqa: BLE001
        log.exception("Failed to persist submission")
        return ProcessResult(SubmitStatus.DB_ERROR, entries=entries,
                             dropped=result.dropped)

    # --- Collect updated cumulative totals for the reply ------------------
    # One query for the whole roster instead of N individual lookups.
    by_key = await db.get_players(e["username"] for e in entries)
    totals: dict[str, PlayerStats] = {
        key: player for key, player in by_key.items()
    }

    return ProcessResult(
        SubmitStatus.OK, entries=entries, record=record, totals=totals,
        dropped=result.dropped, forced_over=forced_over,
    )
