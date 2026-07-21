"""
Central configuration for the Jailbird scrim bot.

All tunables are read from environment variables (loaded from a local ``.env``
file when present) so that no secrets live in source control.
"""

from __future__ import annotations

import os
from pathlib import Path

try:
    from dotenv import load_dotenv
    # Load variables from a .env file in the project root, if one exists.
    load_dotenv()
except ModuleNotFoundError:
    # python-dotenv is optional: real environment variables still work without
    # it. (It's listed in requirements.txt for the convenience of a .env file.)
    pass

# --- Core project paths -----------------------------------------------------

BASE_DIR: Path = Path(__file__).resolve().parent

# --- Discord ----------------------------------------------------------------

#: Bot token. Required — the bot cannot start without it.
DISCORD_TOKEN: str | None = os.getenv("DISCORD_TOKEN")

#: Optional Discord webhook URL for the staff audit log.
#: When set, every mod action (/add, /remove, /adjust, /rename, /link, /force,
#: /undo) is posted here as a clean embed so changes can't be hidden.
#: Create one in Discord: Channel Settings → Integrations → Webhooks → New.
WEBHOOK_URL: str | None = os.getenv("WEBHOOK_URL", "").strip() or None

#: Optional separate webhook for the automatic Top-10 leaderboard posts.
#: When set, the bot posts a clean ranked leaderboard here on startup and
#: then every LEADERBOARD_INTERVAL_HOURS (default 5 minutes). Leave blank to disable.
LEADERBOARD_WEBHOOK_URL: str | None = (
    os.getenv("LEADERBOARD_WEBHOOK_URL", "").strip() or None
)

#: Optional webhook for the live bot status panel (Online / Offline).
STATUS_WEBHOOK_URL: str | None = (
    os.getenv("STATUS_WEBHOOK_URL", "").strip() or None
)

#: If set, slash commands are copied to this guild for near-instant updates.
#: Leave unset (None) to publish commands globally.
_guild_raw = os.getenv("GUILD_ID", "").strip()
GUILD_ID: int | None = int(_guild_raw) if _guild_raw.isdigit() else None

#: Comma-separated Discord user IDs allowed to use /host (restart/stop).
#: Example: HOST_USER_ID=123456789,987654321
_host_raw = os.getenv("HOST_USER_ID", "").strip()
HOST_USER_IDS: set[int] = {
    int(x) for x in _host_raw.split(",") if x.strip().isdigit()
}

# --- Database ---------------------------------------------------------------

#: Location of the SQLite database file.
DATABASE_PATH: Path = BASE_DIR / os.getenv("DATABASE_PATH", "scrims.db")

# --- Backups ----------------------------------------------------------------


def _env_number(name: str, default: float) -> float:
    """Read a numeric env var, falling back to ``default`` if unset/garbage."""
    raw = os.getenv(name, "").strip()
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


#: Where timestamped database snapshots are written. Defaults to a "backups"
#: folder NEXT TO the database rather than a fixed path, so the Docker volume
#: already mounted for the database (docker-compose.yml) carries the backups
#: too — otherwise they'd vanish with the container.
_backup_raw = os.getenv("BACKUP_DIR", "").strip()
BACKUP_DIR: Path = (
    BASE_DIR / _backup_raw if _backup_raw else DATABASE_PATH.parent / "backups"
)

#: Hours between automatic snapshots. 0 (or less) disables automatic backups;
#: `python backup.py` still works by hand.
BACKUP_INTERVAL_HOURS: float = _env_number("BACKUP_INTERVAL_HOURS", 24.0)

#: Hours between automatic leaderboard posts. Default 48 (every 2 days).
LEADERBOARD_INTERVAL_HOURS: float = _env_number("LEADERBOARD_INTERVAL_HOURS", 5/60)

#: How many snapshots to retain — older ones are pruned. 0 keeps everything.
#: At the default 24h/14, that's a fortnight of daily snapshots (~350 KB).
BACKUP_KEEP: int = int(_env_number("BACKUP_KEEP", 14))

# --- OCR --------------------------------------------------------------------

#: Whether EasyOCR should attempt to use a CUDA GPU.
OCR_USE_GPU: bool = os.getenv("OCR_USE_GPU", "0").strip() in {"1", "true", "True"}

#: Languages passed to the EasyOCR reader. Roblox usernames are ASCII.
OCR_LANGUAGES: list[str] = ["en"]

#: Detections below this confidence are discarded (drops garbage from icons
#: like the platform/monitor glyph and the ≡ row-menu button).
MIN_OCR_CONFIDENCE: float = 0.22

#: Max screenshots OCR'd at once. EasyOCR is CPU-bound and a single reader is
#: safest used serially, so bursts of uploads queue instead of thrashing the
#: CPU. Raise cautiously (e.g. to 2) only if you have spare cores / a GPU.
OCR_MAX_CONCURRENCY: int = int(os.getenv("OCR_MAX_CONCURRENCY", "1"))

#: EasyOCR detection tuning. Lower text/low-text thresholds recover faint digits
#: (the dim Deaths column on the Jailbird scoreboard); the contrast options help
#: on the dark UI. Tuned against real scoreboards — change with care.
OCR_READTEXT_PARAMS: dict = {
    "text_threshold": 0.35,   # lower = catch fainter text
    "low_text": 0.15,
    "mag_ratio": 1.8,         # higher internal upscale for small glyphs
    "contrast_ths": 0.05,
    "adjust_contrast": 0.8,
    "width_ths": 0.6,         # allow tighter box merging
    "height_ths": 0.6,
}

# --- Scoreboard column layout (Roblox Jailbird) -----------------------------
# The Jailbird scoreboard's trailing numeric columns are, left to right:
#   [ Score ⭐, Kills 🎯, Deaths 💀, Ping 📶 ]
# A leading level/ID number precedes the username and must be ignored. We
# locate the stats by taking the rightmost STAT_COLUMN_COUNT numbers in a row,
# which makes parsing immune to that leading number and to numeric clan tags.

#: How many trailing numeric columns make up the stat block.
STAT_COLUMN_COUNT: int = 4

#: 0-based index of the Kills column within the trailing stat block.
KILLS_COLUMN_INDEX: int = 1

#: 0-based index of the Deaths column within the trailing stat block.
DEATHS_COLUMN_INDEX: int = 2

# --- Gang / clan tags -------------------------------------------------------

#: Gang tags that render immediately before a username on the scoreboard.
#:
#: Usually EasyOCR reads "MRCRY juq" as two tokens and the parser keeps the
#: rightmost, so tags need no special handling. But when it merges them into a
#: single "MRCRYjuq" token there's no whitespace left to split on, and the tag
#: ends up welded to the name — creating a second, bogus player. Listing the
#: tags here lets the parser peel a known one off the front.
#:
#: Comma-separated and case-insensitive, e.g. GANG_TAGS=MRCRY,SEER,puppyboy
#: A tag is only stripped when what remains is still a valid Roblox username.
GANG_TAGS: list[str] = [
    tag.strip() for tag in os.getenv("GANG_TAGS", "").split(",") if tag.strip()
]

# --- Behavioural tunables ---------------------------------------------------

#: Attachments larger than this (bytes) are rejected before download (8 MB).
MAX_IMAGE_BYTES: int = 8 * 1024 * 1024

#: Max scoreboard uploads per user inside SUBMISSION_RATE_WINDOW_SECONDS.
#: Stops OCR spam without hurting real scrims (6 / 2 min is generous).
SUBMISSION_RATE_LIMIT: int = int(os.getenv("SUBMISSION_RATE_LIMIT", "6"))
SUBMISSION_RATE_WINDOW_SECONDS: float = _env_number("SUBMISSION_RATE_WINDOW_SECONDS", 120.0)

#: Downscale screenshots whose longest side exceeds this (pixels) before OCR.
#: Large 4K captures are slow and don't improve text accuracy on scoreboards.
OCR_MAX_SIDE: int = int(_env_number("OCR_MAX_SIDE", 2200))


#: Accepted image content-types for /submit attachments.
ALLOWED_CONTENT_TYPES: set[str] = {
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/webp",
}

# --- Scrim channel ----------------------------------------------------------

#: The bot watches ONLY this channel. Every image posted here is OCR'd and
#: recorded automatically; messages elsewhere (or without an image) are ignored.
#: Right-click the channel in Discord (Developer Mode on) -> Copy Channel ID.
_scrim_raw = os.getenv("SCRIM_CHANNEL_ID", "").strip()
SCRIM_CHANNEL_ID: int | None = int(_scrim_raw) if _scrim_raw.isdigit() else None


def validate() -> None:
    """Raise a helpful error if required configuration is missing."""
    if not DISCORD_TOKEN:
        raise RuntimeError(
            "DISCORD_TOKEN is not set. Copy .env.example to .env and add your "
            "bot token, or export DISCORD_TOKEN in the environment."
        )
