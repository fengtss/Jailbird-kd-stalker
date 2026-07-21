"""
Scoreboard OCR pipeline (tuned to the Roblox Jailbird scoreboard).

Flow
----
1. Decode the raw screenshot bytes into an OpenCV image.
2. Preprocess (grayscale -> upscale -> denoise -> contrast) so text is crisp.
3. Run EasyOCR to get text fragments *with bounding boxes*.
4. Cluster fragments into rows by vertical position, then read each row.

Reading a row
-------------
The Jailbird scoreboard row looks like:

    <level#>  <avatar(s)>  [<clan tag>] <username>  <platform>  Score  Kills  Deaths  Ping  ≡

Key ideas that make parsing robust:

* **Stats are counted from the right.** The trailing numeric columns are always
  ``[Score, Kills, Deaths, Ping]``. Taking the rightmost ``STAT_COLUMN_COUNT``
  numbers (by x-position) ignores the leading level/ID number *and* any numeric
  clan tag in the name (e.g. "6663 CwnTsu").
* **The username is the rightmost text token left of the stat block.** Clan
  tags sit further left, so this drops them (e.g. "SEER r5862" -> "r5862").

Heavy dependencies (OpenCV, NumPy, EasyOCR) are imported lazily so this module's
pure parsing logic can be imported and unit-tested without them installed.
"""

from __future__ import annotations

import logging
import re
import statistics
from dataclasses import dataclass, field
from typing import Any, Sequence

import config

log = logging.getLogger(__name__)

# A Roblox username is 3-20 chars: letters, digits, and single underscores,
# and cannot start or end with an underscore.
_USERNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|_(?!_)){1,18}[A-Za-z0-9]$")
_DIGITS_RE = re.compile(r"^\d{1,4}$")

# Words that appear on the scoreboard chrome and must never be a username.
_IGNORE_WORDS = {
    "player", "players", "name", "username", "kills", "deaths", "score",
    "kdr", "team", "teams", "rank", "ping", "assists", "blue", "red",
}

# A detection is (bbox, text, confidence); bbox is 4 (x, y) corner points.
Detection = tuple[Sequence[Sequence[float]], str, float]


@dataclass(slots=True)
class ScoreEntry:
    """One parsed scoreboard row."""

    username: str
    kills: int
    deaths: int

    def as_dict(self) -> dict[str, Any]:
        return {"username": self.username, "kills": self.kills,
                "deaths": self.deaths}


@dataclass(slots=True)
class DroppedRow:
    """A row that looked like a player but couldn't be turned into an entry.

    Tracked so an incomplete read is *reported* rather than silently recorded
    as a complete match — a scoreboard of 12 quietly parsed as 9 is worse than
    a visible failure, because nobody knows to re-upload it.
    """

    #: 'incomplete_stats' | 'no_username' | 'duplicate_name'
    reason: str
    #: What OCR actually saw on that row, for diagnosis.
    text: str


#: Human-readable explanation per drop reason.
DROP_REASONS = {
    "incomplete_stats": "couldn't read the kills/deaths numbers",
    "no_username": "couldn't read the username",
    "duplicate_name": "read the same username as another row",
}


@dataclass(slots=True)
class ParseResult:
    """Entries parsed from a screenshot, plus the rows that were lost."""

    entries: list[ScoreEntry] = field(default_factory=list)
    dropped: list[DroppedRow] = field(default_factory=list)


@dataclass(slots=True)
class OCRResult:
    """The outcome of running OCR on one screenshot."""

    entries: list[ScoreEntry] = field(default_factory=list)
    raw_fragments: list[str] = field(default_factory=list)
    #: Player-looking rows OCR couldn't read. Non-empty means the recorded
    #: match is incomplete.
    dropped: list[DroppedRow] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return len(self.entries) > 0


# --- geometry helpers (module-level so they're easy to unit test) -----------

def _center_y(bbox) -> float:
    return sum(p[1] for p in bbox) / len(bbox)


def _center_x(bbox) -> float:
    return sum(p[0] for p in bbox) / len(bbox)


def _left_x(bbox) -> float:
    return min(p[0] for p in bbox)


def _height(bbox) -> float:
    ys = [p[1] for p in bbox]
    return max(ys) - min(ys)


def group_into_rows(detections: list[Detection]) -> list[list[Detection]]:
    """Cluster OCR detections into rows by vertical proximity.

    Returns rows top-to-bottom, each sorted left-to-right.
    """
    if not detections:
        return []

    ordered = sorted(detections, key=lambda d: _center_y(d[0]))
    heights = [_height(d[0]) for d in ordered] or [20.0]
    median_h = statistics.median(heights) or 20.0
    threshold = median_h * 0.7

    rows: list[list[Detection]] = []
    current: list[Detection] = []
    anchor_y: float | None = None

    for det in ordered:
        cy = _center_y(det[0])
        if anchor_y is None or abs(cy - anchor_y) <= threshold:
            current.append(det)
            # Running average keeps the anchor stable as the row grows.
            anchor_y = cy if anchor_y is None else (
                (anchor_y * (len(current) - 1) + cy) / len(current)
            )
        else:
            rows.append(sorted(current, key=lambda d: _left_x(d[0])))
            current = [det]
            anchor_y = cy
    if current:
        rows.append(sorted(current, key=lambda d: _left_x(d[0])))
    return rows


def strip_gang_tag(name: str, tags: Sequence[str] | None = None) -> str:
    """Peel a leading gang tag that OCR welded onto the username.

    "MRCRYjuq" -> "juq" when MRCRY is a configured tag. Only strips when what
    remains is still a plausible Roblox username, so a real player whose name
    merely happens to start with a tag's letters is left alone.
    """
    if tags is None:
        tags = config.GANG_TAGS
    lowered = name.lower()
    # Longest tag first: with both "PUPPY" and "puppyboy" configured, the more
    # specific one has to win, or "puppyboyizumi" would strip to "boyizumi".
    for tag in sorted(tags, key=len, reverse=True):
        if not tag or len(name) <= len(tag) or not lowered.startswith(tag.lower()):
            continue
        # Tolerate a separator the tag list doesn't include ("SEER_jah").
        rest = name[len(tag):].lstrip("_-|:.")
        if _USERNAME_RE.match(rest):
            return rest
    return name


def _piece_positions(bbox, text: str) -> list[tuple[str, float]]:
    """Yield ``(piece, estimated_center_x)`` for each whitespace token.

    A single OCR detection can span several columns (e.g. "2 7" covering the
    Kills and Deaths cells, or "MRCRY Seven" covering a tag + username). We
    estimate each token's x by its character offset within the detection's
    width so the pieces land in the right columns instead of all sharing the
    box centre.
    """
    left = min(p[0] for p in bbox)
    right = max(p[0] for p in bbox)
    width = right - left
    n = len(text) or 1
    out: list[tuple[str, float]] = []
    for m in re.finditer(r"\S+", text):
        mid_char = (m.start() + m.end()) / 2.0
        out.append((m.group(), left + (mid_char / n) * width))
    return out


def _read_row(row: list[Detection]) -> tuple[list[tuple[float, int]],
                                              list[tuple[float, str]]]:
    """Split one row's detections into numbers and username candidates.

    Returns ``(numbers, names)`` as lists of ``(center_x, value)``. Within a
    single detection the Roblox username is rendered LAST (clan tags come
    first), so only the last qualifying piece becomes that detection's username
    candidate — e.g. "MRCRY Seven" -> "Seven", "6663 CwnTsu" -> "CwnTsu".
    """
    numbers: list[tuple[float, int]] = []
    names: list[tuple[float, str]] = []
    gang_tags = {t.lower() for t in config.GANG_TAGS}

    for bbox, text, conf in row:
        if conf < config.MIN_OCR_CONFIDENCE:
            continue
        detection_name: tuple[float, str] | None = None
        for piece, x in _piece_positions(bbox, text.strip()):
            if _DIGITS_RE.match(piece):
                numbers.append((x, int(piece)))
                continue
            # Tolerate a stray leading/trailing OCR artifact like "~".
            cleaned = piece.strip(".,:|-~")
            # A bare gang tag is never a player. Without this, a row whose
            # username was missed would record the tag itself as a player.
            if cleaned.lower() in _IGNORE_WORDS or cleaned.lower() in gang_tags:
                continue
            if _USERNAME_RE.match(cleaned):
                # last qualifying piece wins; peel any tag OCR welded on
                detection_name = (x, strip_gang_tag(cleaned))
        if detection_name is not None:
            names.append(detection_name)
    return numbers, names


def _pick_username(names: list[tuple[float, str]], stat_left_x: float) -> str | None:
    """Rightmost username candidate that sits left of the stat block."""
    left_of_stats = [nc for nc in names if nc[0] < stat_left_x]
    if not left_of_stats:
        return None
    return max(left_of_stats, key=lambda nc: nc[0])[1]


def row_to_entry(row: list[Detection]) -> ScoreEntry | None:
    """Fallback per-row parser (used when column clustering isn't available).

    Takes the rightmost ``STAT_COLUMN_COUNT`` numbers as the stat block and
    reads Kills/Deaths by their configured index. Works when every stat cell was
    detected; the column-based :func:`parse_detections` is more robust to
    dropped digits and is the primary path.
    """
    numbers, names = _read_row(row)
    if len(numbers) < config.STAT_COLUMN_COUNT:
        return None

    numbers.sort(key=lambda n: n[0])                  # left -> right
    stat_block = numbers[-config.STAT_COLUMN_COUNT:]  # [Score, Kills, Deaths, Ping]
    kills = stat_block[config.KILLS_COLUMN_INDEX][1]
    deaths = stat_block[config.DEATHS_COLUMN_INDEX][1]

    username = _pick_username(names, stat_block[0][0])
    if username is None:
        return None
    return ScoreEntry(username=username, kills=kills, deaths=deaths)


def _cluster_columns(xs: list[float], gap: float) -> list[tuple[float, int]]:
    """Cluster sorted x-centers into columns, splitting on gaps > ``gap``.

    Returns ``(mean_x, member_count)`` per column, left to right. The count lets
    callers drop sparse phantom columns (e.g. a stray misread number) and keep
    only the real, densely-populated stat columns.
    """
    if not xs:
        return []
    xs = sorted(xs)
    columns: list[list[float]] = [[xs[0]]]
    for x in xs[1:]:
        if x - columns[-1][-1] > gap:
            columns.append([x])
        else:
            columns[-1].append(x)
    return [(sum(c) / len(c), len(c)) for c in columns]


def _row_text(row: list[Detection]) -> str:
    """Everything OCR read on one row, left to right."""
    return " ".join(text.strip() for _bbox, text, _conf in row if text.strip())


def _looks_like_a_player_row(
    numbers: list[tuple[float, int]], stat_centers: list[float], tol: float
) -> bool:
    """True if this row has numbers sitting in the stat columns.

    Used to tell a *failed player row* from ordinary scoreboard chrome (the
    "Score Kills Deaths Ping" header, buttons, the room title). Chrome has
    nothing in the numeric columns, so it isn't reported as a lost player,
    while a player row that merely lost a digit still has the rest.
    """
    hits = sum(
        1 for centre in stat_centers
        if any(abs(x - centre) <= tol for x, _v in numbers)
    )
    return hits >= 2


def parse_detections(detections: list[Detection]) -> ParseResult:
    """Parse all detections into player rows using global column alignment.

    Numeric columns (Score / Kills / Deaths / Ping) sit at consistent x-
    positions across every row, so we cluster the x-centers of all numeric
    tokens into columns and read each row's Kills/Deaths from the correct
    column. This is robust to a stat cell being missed in one row (which would
    otherwise shift a naive "last N numbers" read) and to leading level numbers
    or numeric clan tags. Falls back to :func:`row_to_entry` when there aren't
    enough columns to align confidently.
    """
    rows = group_into_rows(detections)
    if not rows:
        return ParseResult()

    # Typical glyph height sets the column-gap and matching tolerances.
    heights = [_height(b) for b, _t, _c in detections] or [20.0]
    median_h = statistics.median(heights) or 20.0

    # Read every row once (per-piece x-positions), then pool all numeric
    # x-centers to discover the columns.
    row_data = [_read_row(row) for row in rows]
    numeric_xs = [x for numbers, _names in row_data for x, _v in numbers]
    columns = _cluster_columns(numeric_xs, gap=median_h * 1.2)

    # Keep only densely-populated columns — real stat columns have roughly one
    # number per player row, while OCR noise forms tiny 1–2 member clusters.
    min_members = max(2, round(0.3 * len(rows)))
    populated = [c for c in columns if c[1] >= min_members]

    # Not enough structure to align columns — use the simpler per-row parser.
    if len(populated) < config.STAT_COLUMN_COUNT:
        fallback = ParseResult()
        for row in rows:
            entry = row_to_entry(row)
            if entry is not None:
                fallback.entries.append(entry)
        return fallback

    # The trailing stat block is the rightmost STAT_COLUMN_COUNT columns.
    stat_centers = [c[0] for c in populated[-config.STAT_COLUMN_COUNT:]]
    kills_center = stat_centers[config.KILLS_COLUMN_INDEX]
    deaths_center = stat_centers[config.DEATHS_COLUMN_INDEX]
    score_center = stat_centers[0]
    tol = median_h * 1.5

    def nearest(numbers: list[tuple[float, int]], center: float) -> int | None:
        cands = [(abs(x - center), v) for x, v in numbers if abs(x - center) <= tol]
        return min(cands)[1] if cands else None

    result = ParseResult()
    for row, (numbers, names) in zip(rows, row_data):
        kills = nearest(numbers, kills_center)
        deaths = nearest(numbers, deaths_center)
        username = _pick_username(names, score_center - tol)

        if kills is not None and deaths is not None and username is not None:
            result.entries.append(
                ScoreEntry(username=username, kills=kills, deaths=deaths)
            )
            continue

        # Skip rather than record bad data — but if this was a player row,
        # say so instead of quietly returning a short scoreboard.
        if not _looks_like_a_player_row(numbers, stat_centers, tol):
            continue  # scoreboard chrome (header, buttons) — expected
        reason = ("no_username" if kills is not None and deaths is not None
                  else "incomplete_stats")
        result.dropped.append(DroppedRow(reason=reason, text=_row_text(row)))
    return result


class OCREngine:
    """Lazily-initialized wrapper around an EasyOCR reader."""

    def __init__(self) -> None:
        self._reader = None  # type: ignore[assignment]

    def _ensure_reader(self):
        if self._reader is None:
            import easyocr  # heavy; only import when OCR is actually needed

            log.info("Initializing EasyOCR reader (gpu=%s)…", config.OCR_USE_GPU)
            self._reader = easyocr.Reader(
                config.OCR_LANGUAGES, gpu=config.OCR_USE_GPU, verbose=False
            )
        return self._reader

    @staticmethod
    def preprocess(image_bytes: bytes):
        """Decode and clean up a screenshot for OCR.

        Returns a single-channel (grayscale) NumPy image. Raises ValueError if
        the bytes cannot be decoded as an image.
        """
        import cv2  # lazy: keeps the parsing logic importable without OpenCV
        import numpy as np

        buffer = np.frombuffer(image_bytes, dtype=np.uint8)
        image = cv2.imdecode(buffer, cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("Could not decode the attachment as an image.")

        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)

        # Upscale so glyphs are large enough to recognize (at least ~2x, and
        # more for small screenshots). The dim Deaths column especially benefits.
        height, width = gray.shape[:2]
        scale = max(2.0, 1600 / max(height, width))
        gray = cv2.resize(gray, None, fx=scale, fy=scale,
                          interpolation=cv2.INTER_CUBIC)

        # Percentile contrast stretch: maps the 2nd–98th percentile of pixel
        # values to the full 0–255 range, lifting the low-contrast light-gray
        # text off the dark scoreboard background without clipping outliers.
        lo, hi = np.percentile(gray, 2), np.percentile(gray, 98)
        stretched = np.clip((gray - lo) * 255.0 / max(1.0, hi - lo), 0, 255)
        return stretched.astype(np.uint8)

    def extract(self, image_bytes: bytes) -> OCRResult:
        """Run the full OCR pipeline on raw image bytes.

        Blocking — call via ``asyncio.to_thread`` from async code.
        """
        processed = self.preprocess(image_bytes)
        reader = self._ensure_reader()

        # detail=1 returns bounding boxes; paragraph=False keeps rows separate.
        # Tuned params (config.OCR_READTEXT_PARAMS) recover faint digits.
        detections: list[Detection] = reader.readtext(
            processed, detail=1, paragraph=False, **config.OCR_READTEXT_PARAMS
        )

        # Column-aligned parsing (robust to dropped digits), then de-dup any
        # repeated username (usually a misread row).
        parsed = parse_detections(detections)
        entries: list[ScoreEntry] = []
        seen: set[str] = set()
        dropped = list(parsed.dropped)
        for entry in parsed.entries:
            key = entry.username.lower()
            if key in seen:
                # Two rows read as the same name: one of them is a real player
                # whose name was misread, so this is a lost row, not a no-op.
                dropped.append(DroppedRow(
                    reason="duplicate_name",
                    text=f"{entry.username} {entry.kills} {entry.deaths}",
                ))
                continue
            seen.add(key)
            entries.append(entry)

        raw_fragments = [text for _bbox, text, _conf in detections]
        if dropped:
            log.warning(
                "OCR extracted %d player rows from %d fragments, but LOST %d "
                "row(s): %s", len(entries), len(detections), len(dropped),
                "; ".join(f"[{d.reason}] {d.text!r}" for d in dropped),
            )
        else:
            log.info("OCR extracted %d player rows from %d fragments",
                     len(entries), len(detections))
        return OCRResult(entries=entries, raw_fragments=raw_fragments,
                         dropped=dropped)


# A single shared engine instance for the whole process.
engine = OCREngine()
