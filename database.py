"""
SQLite persistence layer for the Jailbird scrim bot.

The public methods are ``async`` and offload the blocking SQLite work to a
worker thread via :func:`asyncio.to_thread`, so database access never stalls
the Discord event loop. A single shared connection is guarded by a lock to
keep writes serialized and consistent.

Schema
------
players
    roblox_key   TEXT PRIMARY KEY  -- normalized (lowercase) username
    display_name TEXT              -- username as first seen / most recent
    discord_id   TEXT              -- linked Discord user id (nullable)
    kills        INTEGER
    deaths       INTEGER
    matches      INTEGER
    kdr          REAL

submissions
    id           INTEGER PRIMARY KEY AUTOINCREMENT
    data_hash    TEXT UNIQUE       -- hash of the extracted match data
    image_hash   TEXT              -- perceptual hash of the screenshot
    submitter_id TEXT              -- Discord id of the uploader
    created_at   TEXT              -- ISO-8601 UTC timestamp
    payload      TEXT              -- JSON list of {username, kills, deaths}
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable


def compute_kdr(kills: int, deaths: int) -> float:
    """Kills ÷ deaths, rounded to 2 dp. Deaths of 0 count as 1 to avoid /0."""
    return round(kills / deaths, 2) if deaths > 0 else round(float(kills), 2)


def normalize_key(username: str) -> str:
    """Canonical ``roblox_key`` for a username: trimmed, then lowercased.

    Matching is deliberately case-insensitive — the scoreboard's capitalisation
    isn't reliably read. Trimming matters just as much: stray whitespace from a
    slash-command argument or an OCR read would otherwise key a separate,
    effectively unreachable player row.
    """
    return username.strip().lower()


@dataclass(slots=True)
class PlayerStats:
    """A single row from the ``players`` table."""

    roblox_key: str
    display_name: str
    discord_id: str | None
    kills: int
    deaths: int
    matches: int
    kdr: float


@dataclass(slots=True)
class AggregateStats:
    """Combined stats across every Roblox account linked to one Discord user.

    A player may hold several accounts for two different reasons: genuine alts,
    or OCR reading one username inconsistently (e.g. "Koghz" and "Koqhz").
    Linking each to the same Discord account puts their real numbers back
    together without touching the underlying per-account rows.
    """

    #: The individual accounts, best KDR first.
    accounts: list[PlayerStats]
    kills: int
    deaths: int
    matches: int
    kdr: float
    #: The Discord user these accounts belong to, or None when this is a single
    #: unlinked account standing on its own.
    discord_id: str | None = None

    @property
    def label(self) -> str:
        """Human name for this group: the account with the most matches."""
        return max(self.accounts, key=lambda p: p.matches).display_name

    @classmethod
    def from_players(cls, players: Iterable[PlayerStats]) -> "AggregateStats":
        accounts = sorted(players, key=lambda p: (-p.kdr, -p.kills))
        kills = sum(p.kills for p in accounts)
        deaths = sum(p.deaths for p in accounts)
        # KDR is recomputed from the summed totals rather than averaged across
        # accounts, so a 1-match alt can't skew it like a mean would.
        return cls(
            accounts=accounts,
            kills=kills,
            deaths=deaths,
            matches=sum(p.matches for p in accounts),
            kdr=compute_kdr(kills, deaths),
            discord_id=next((p.discord_id for p in accounts if p.discord_id), None),
        )


@dataclass(slots=True)
class LinkResult:
    """Outcome of linking a Roblox username to a Discord account."""

    #: 'created' (player didn't exist, pre-registered), 'linked' (existing
    #: player had no link), 'relinked' (link moved off another account), or
    #: 'noop' (already linked to this account).
    status: str
    player: PlayerStats
    #: The Discord id this username was linked to before, if any.
    previous_discord_id: str | None


@dataclass(slots=True)
class LeaderboardPage:
    """The leaderboard: one row per linked Discord user."""

    entries: list[AggregateStats]
    #: Accounts left off because nobody has linked them yet. Reported rather
    #: than silently dropped — it's the nudge to go run /link add.
    unlinked_held_back: int


@dataclass(slots=True)
class AdjustResult:
    """Outcome of correcting a Discord user's combined stats."""

    #: 'ok', 'not_linked' (no accounts), or 'impossible' (see ``detail``).
    status: str
    #: The account that absorbed the correction, as it looked beforehand.
    before: PlayerStats | None = None
    #: Their accounts and totals afterwards.
    aggregate: AggregateStats | None = None
    #: Why the target totals couldn't be reached, when status == 'impossible'.
    detail: str | None = None


@dataclass(slots=True)
class SubmissionRecord:
    """A single row from the ``submissions`` table."""

    id: int
    data_hash: str
    image_hash: str | None
    submitter_id: str
    created_at: str
    entries: list[dict]


class Database:
    """Async wrapper around a single SQLite connection."""

    def __init__(self, path: Path | str) -> None:
        self._path = str(path)
        # Create the parent directory if needed (e.g. a "data/" folder used for
        # a mounted Docker volume), so SQLite can create the file there.
        parent = Path(self._path).parent
        if parent and not parent.exists():
            parent.mkdir(parents=True, exist_ok=True)
        # check_same_thread=False because asyncio.to_thread may hand the
        # connection to different worker threads; the lock serializes access.
        self._conn = sqlite3.connect(self._path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        # WAL + reasonable durability: safe on crash, fast under load
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._conn.execute("PRAGMA foreign_keys=ON;")
        self._conn.execute("PRAGMA temp_store=MEMORY;")
        # ~64MB page cache — keeps large rosters/leaderboards snappy
        self._conn.execute("PRAGMA cache_size=-65536;")
        self._conn.execute("PRAGMA mmap_size=268435456;")  # 256MB mmap when OS allows
        self._lock = threading.Lock()
        self._create_schema()

    # -- schema --------------------------------------------------------------

    def _create_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS players (
                    roblox_key   TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    discord_id   TEXT,
                    kills        INTEGER NOT NULL DEFAULT 0,
                    deaths       INTEGER NOT NULL DEFAULT 0,
                    matches      INTEGER NOT NULL DEFAULT 0,
                    kdr          REAL    NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS submissions (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    data_hash    TEXT UNIQUE NOT NULL,
                    image_hash   TEXT,
                    submitter_id TEXT NOT NULL,
                    created_at   TEXT NOT NULL,
                    payload      TEXT NOT NULL
                );

                -- Indexes for the common lookup paths. Safe on every startup
                -- (IF NOT EXISTS) and keep queries fast as the roster grows.
                CREATE INDEX IF NOT EXISTS idx_players_discord_id
                    ON players(discord_id);
                CREATE INDEX IF NOT EXISTS idx_players_kdr
                    ON players(kdr DESC, kills DESC);
                CREATE INDEX IF NOT EXISTS idx_players_matches
                    ON players(matches);
                CREATE INDEX IF NOT EXISTS idx_submissions_image_hash
                    ON submissions(image_hash);
                CREATE INDEX IF NOT EXISTS idx_submissions_submitter
                    ON submissions(submitter_id);
                CREATE INDEX IF NOT EXISTS idx_submissions_created
                    ON submissions(created_at DESC);
                """
            )

    # -- low-level helpers (run inside worker threads) -----------------------

    def _find_duplicate_sync(
        self, data_hash: str, image_hash: str | None
    ) -> SubmissionRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM submissions WHERE data_hash = ?", (data_hash,)
            ).fetchone()
            if row is None and image_hash:
                row = self._conn.execute(
                    "SELECT * FROM submissions WHERE image_hash = ?", (image_hash,)
                ).fetchone()
        return self._row_to_submission(row) if row else None

    def _apply_submission_sync(
        self,
        entries: list[dict],
        data_hash: str,
        image_hash: str | None,
        submitter_id: str,
    ) -> SubmissionRecord:
        """Insert a submission and fold its entries into cumulative stats."""
        created_at = datetime.now(timezone.utc).isoformat()
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO submissions
                    (data_hash, image_hash, submitter_id, created_at, payload)
                VALUES (?, ?, ?, ?, ?)
                """,
                (data_hash, image_hash, submitter_id, created_at,
                 json.dumps(entries)),
            )
            submission_id = int(cur.lastrowid)

            for entry in entries:
                key = normalize_key(entry["username"])
                display = entry["username"].strip()
                kills = int(entry["kills"])
                deaths = int(entry["deaths"])
                existing = self._conn.execute(
                    "SELECT kills, deaths, matches FROM players WHERE roblox_key = ?",
                    (key,),
                ).fetchone()
                if existing is None:
                    total_k, total_d, matches = kills, deaths, 1
                    self._conn.execute(
                        """
                        INSERT INTO players
                            (roblox_key, display_name, kills, deaths, matches, kdr)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (key, display, total_k, total_d, matches,
                         compute_kdr(total_k, total_d)),
                    )
                else:
                    total_k = existing["kills"] + kills
                    total_d = existing["deaths"] + deaths
                    matches = existing["matches"] + 1
                    self._conn.execute(
                        """
                        UPDATE players
                        SET kills = ?, deaths = ?, matches = ?, kdr = ?,
                            display_name = ?
                        WHERE roblox_key = ?
                        """,
                        (total_k, total_d, matches, compute_kdr(total_k, total_d),
                         display, key),
                    )

        return SubmissionRecord(
            id=submission_id,
            data_hash=data_hash,
            image_hash=image_hash,
            submitter_id=submitter_id,
            created_at=created_at,
            entries=entries,
        )

    def _rollback_submission_row(self, record: SubmissionRecord) -> None:
        """Apply the inverse of a submission to player totals (caller holds lock)."""
        for entry in record.entries:
            key = normalize_key(entry["username"])
            existing = self._conn.execute(
                "SELECT kills, deaths, matches, discord_id FROM players "
                "WHERE roblox_key = ?",
                (key,),
            ).fetchone()
            if existing is None:
                continue
            total_k = max(0, existing["kills"] - int(entry["kills"]))
            total_d = max(0, existing["deaths"] - int(entry["deaths"]))
            matches = max(0, existing["matches"] - 1)
            if matches == 0 and existing["discord_id"] is None:
                self._conn.execute(
                    "DELETE FROM players WHERE roblox_key = ?", (key,)
                )
            elif matches == 0:
                self._conn.execute(
                    """
                    UPDATE players
                    SET kills = 0, deaths = 0, matches = 0, kdr = 0
                    WHERE roblox_key = ?
                    """,
                    (key,),
                )
            else:
                self._conn.execute(
                    """
                    UPDATE players
                    SET kills = ?, deaths = ?, matches = ?, kdr = ?
                    WHERE roblox_key = ?
                    """,
                    (total_k, total_d, matches,
                     compute_kdr(total_k, total_d), key),
                )
        self._conn.execute(
            "DELETE FROM submissions WHERE id = ?", (record.id,)
        )

    def _undo_last_sync(
        self, submitter_id: str | None
    ) -> SubmissionRecord | None:
        """Reverse the most recent submission (optionally by one submitter)."""
        with self._lock, self._conn:
            if submitter_id is None:
                row = self._conn.execute(
                    "SELECT * FROM submissions ORDER BY id DESC LIMIT 1"
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT * FROM submissions WHERE submitter_id = ? "
                    "ORDER BY id DESC LIMIT 1",
                    (submitter_id,),
                ).fetchone()
            if row is None:
                return None
            record = self._row_to_submission(row)
            self._rollback_submission_row(record)
        return record

    def _undo_by_id_sync(
        self, submission_id: int, submitter_id: str | None
    ) -> SubmissionRecord | None:
        """Reverse a specific submission by id (optional submitter ownership check)."""
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT * FROM submissions WHERE id = ?",
                (int(submission_id),),
            ).fetchone()
            if row is None:
                return None
            record = self._row_to_submission(row)
            if submitter_id is not None and record.submitter_id != submitter_id:
                return None  # not owned
            self._rollback_submission_row(record)
        return record

    def _get_player_sync(self, username: str) -> PlayerStats | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM players WHERE roblox_key = ?",
                (normalize_key(username),),
            ).fetchone()
        return self._row_to_player(row) if row else None

    def _get_players_sync(self, usernames: Iterable[str]) -> dict[str, PlayerStats]:
        """Fetch several players in one round-trip. Keys are normalized."""
        keys = list({normalize_key(u) for u in usernames if u})
        if not keys:
            return {}
        placeholders = ",".join("?" * len(keys))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM players WHERE roblox_key IN ({placeholders})",
                keys,
            ).fetchall()
        return {row["roblox_key"]: self._row_to_player(row) for row in rows}

    def _link_discord_sync(self, username: str, discord_id: str) -> LinkResult:
        """Attach a Discord id to a player, creating the player if needed.

        Creating on demand lets a roster be linked *before* anyone appears on a
        scoreboard. Such a player starts at 0 matches, which keeps them off the
        leaderboard (min_matches >= 1) until they actually play.
        """
        key = normalize_key(username)
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT discord_id FROM players WHERE roblox_key = ?", (key,)
            ).fetchone()

            if row is None:
                self._conn.execute(
                    """
                    INSERT INTO players (roblox_key, display_name, discord_id)
                    VALUES (?, ?, ?)
                    """,
                    (key, username.strip(), discord_id),
                )
                status, previous = "created", None
            else:
                previous = row["discord_id"]
                if previous == discord_id:
                    status = "noop"
                else:
                    status = "relinked" if previous else "linked"
                    # display_name is left alone: it reflects what OCR read on
                    # the scoreboard. Use /rename to fix capitalization.
                    self._conn.execute(
                        "UPDATE players SET discord_id = ? WHERE roblox_key = ?",
                        (discord_id, key),
                    )

            new_row = self._conn.execute(
                "SELECT * FROM players WHERE roblox_key = ?", (key,)
            ).fetchone()

        return LinkResult(
            status=status,
            player=self._row_to_player(new_row),
            previous_discord_id=previous,
        )

    def _unlink_discord_sync(self, username: str) -> str:
        """Detach a player's Discord link. Returns the outcome status."""
        key = normalize_key(username)
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT discord_id, matches FROM players WHERE roblox_key = ?",
                (key,),
            ).fetchone()
            if row is None:
                return "not_found"
            if row["discord_id"] is None:
                return "not_linked"

            self._conn.execute(
                "UPDATE players SET discord_id = NULL WHERE roblox_key = ?", (key,)
            )
            # A 0-match player only ever existed to hold the link, so once the
            # link is gone there's nothing left worth keeping.
            if row["matches"] == 0:
                self._conn.execute(
                    "DELETE FROM players WHERE roblox_key = ?", (key,)
                )
        return "unlinked"

    def _players_for_discord_sync(self, discord_id: str) -> list[PlayerStats]:
        """Every player linked to one Discord id (a user may have alts)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM players WHERE discord_id = ? "
                "ORDER BY kdr DESC, kills DESC",
                (discord_id,),
            ).fetchall()
        return [self._row_to_player(r) for r in rows]

    def _all_links_sync(self) -> list[PlayerStats]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM players WHERE discord_id IS NOT NULL "
                "ORDER BY display_name COLLATE NOCASE"
            ).fetchall()
        return [self._row_to_player(r) for r in rows]

    def _set_stats_sync(
        self, username: str, kills: int, deaths: int, matches: int | None
    ) -> str:
        """Overwrite a player's cumulative stats (moderator correction).

        Creates the player if they don't exist. Returns 'updated' or 'created'.
        """
        key = normalize_key(username)
        with self._lock, self._conn:
            existing = self._conn.execute(
                "SELECT matches FROM players WHERE roblox_key = ?", (key,)
            ).fetchone()
            if existing is None:
                final_matches = matches if matches is not None else 1
                self._conn.execute(
                    """
                    INSERT INTO players
                        (roblox_key, display_name, kills, deaths, matches, kdr)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (key, username.strip(), kills, deaths, final_matches,
                     compute_kdr(kills, deaths)),
                )
                return "created"

            final_matches = matches if matches is not None else existing["matches"]
            self._conn.execute(
                """
                UPDATE players
                SET kills = ?, deaths = ?, matches = ?, kdr = ?, display_name = ?
                WHERE roblox_key = ?
                """,
                (kills, deaths, final_matches, compute_kdr(kills, deaths),
                 username.strip(), key),
            )
            return "updated"

    def _set_stats_for_discord_sync(
        self, discord_id: str, kills: int, deaths: int, matches: int | None
    ) -> AdjustResult:
        """Make a Discord user's *combined* stats equal the given totals.

        A total has to be stored somewhere, so the difference is applied to
        their main account (the one with the most matches) and their other
        accounts are left exactly as they are. That keeps per-account history
        intact and still makes /player and /leaderboard show the right numbers.
        """
        with self._lock, self._conn:
            rows = self._conn.execute(
                "SELECT * FROM players WHERE discord_id = ?", (discord_id,)
            ).fetchall()
            if not rows:
                return AdjustResult(status="not_linked")

            accounts = [self._row_to_player(r) for r in rows]
            primary = max(accounts, key=lambda p: (p.matches, p.kills))
            others = [a for a in accounts if a.roblox_key != primary.roblox_key]

            # What the main account must hold for the totals to come out right.
            new_kills = kills - sum(o.kills for o in others)
            new_deaths = deaths - sum(o.deaths for o in others)
            new_matches = (primary.matches if matches is None
                           else matches - sum(o.matches for o in others))

            if new_kills < 0 or new_deaths < 0 or new_matches < 0:
                other_names = ", ".join(o.display_name for o in others)
                return AdjustResult(
                    status="impossible",
                    detail=(
                        f"Their other account(s) ({other_names}) already hold "
                        f"{sum(o.kills for o in others)}K / "
                        f"{sum(o.deaths for o in others)}D across "
                        f"{sum(o.matches for o in others)} match(es), which is "
                        f"more than the totals you asked for. Adjust an "
                        f"individual account with `username:` instead."
                    ),
                )

            self._conn.execute(
                """
                UPDATE players
                SET kills = ?, deaths = ?, matches = ?, kdr = ?
                WHERE roblox_key = ?
                """,
                (new_kills, new_deaths, new_matches,
                 compute_kdr(new_kills, new_deaths), primary.roblox_key),
            )

            updated = [self._row_to_player(r) for r in self._conn.execute(
                "SELECT * FROM players WHERE discord_id = ?", (discord_id,)
            ).fetchall()]

        return AdjustResult(
            status="ok",
            before=primary,
            aggregate=AggregateStats.from_players(updated),
        )

    def _add_stats_sync(
        self, username: str, kills: int, deaths: int, matches: int
    ) -> str:
        """Add deltas onto a player's cumulative stats (moderator top-up).

        Unlike _set_stats_sync, the values are *added* to whatever the player
        already has — the quick fix for kills/deaths OCR missed, without having
        to look up and re-type the running totals. Creates the player if they
        don't exist. Returns 'updated' or 'created'.
        """
        key = normalize_key(username)
        with self._lock, self._conn:
            existing = self._conn.execute(
                "SELECT kills, deaths, matches FROM players WHERE roblox_key = ?",
                (key,),
            ).fetchone()
            if existing is None:
                self._conn.execute(
                    """
                    INSERT INTO players
                        (roblox_key, display_name, kills, deaths, matches, kdr)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (key, username.strip(), kills, deaths, matches,
                     compute_kdr(kills, deaths)),
                )
                return "created"

            new_kills = existing["kills"] + kills
            new_deaths = existing["deaths"] + deaths
            new_matches = existing["matches"] + matches
            self._conn.execute(
                """
                UPDATE players
                SET kills = ?, deaths = ?, matches = ?, kdr = ?, display_name = ?
                WHERE roblox_key = ?
                """,
                (new_kills, new_deaths, new_matches,
                 compute_kdr(new_kills, new_deaths), username.strip(), key),
            )
            return "updated"

    def _add_stats_for_discord_sync(
        self, discord_id: str, kills: int, deaths: int, matches: int
    ) -> AdjustResult:
        """Add deltas onto a Discord user's *combined* stats.

        The top-up lands on their main account (the one with the most matches),
        leaving other accounts untouched — same placement as
        _set_stats_for_discord_sync. Because we only ever add, there is no
        'impossible' outcome here.
        """
        with self._lock, self._conn:
            rows = self._conn.execute(
                "SELECT * FROM players WHERE discord_id = ?", (discord_id,)
            ).fetchall()
            if not rows:
                return AdjustResult(status="not_linked")

            accounts = [self._row_to_player(r) for r in rows]
            primary = max(accounts, key=lambda p: (p.matches, p.kills))

            new_kills = primary.kills + kills
            new_deaths = primary.deaths + deaths
            new_matches = primary.matches + matches
            self._conn.execute(
                """
                UPDATE players
                SET kills = ?, deaths = ?, matches = ?, kdr = ?
                WHERE roblox_key = ?
                """,
                (new_kills, new_deaths, new_matches,
                 compute_kdr(new_kills, new_deaths), primary.roblox_key),
            )

            updated = [self._row_to_player(r) for r in self._conn.execute(
                "SELECT * FROM players WHERE discord_id = ?", (discord_id,)
            ).fetchall()]

        return AdjustResult(
            status="ok",
            before=primary,
            aggregate=AggregateStats.from_players(updated),
        )

    def _remove_stats_sync(
        self, username: str, kills: int, deaths: int, matches: int
    ) -> str:
        """Subtract deltas from a player's cumulative stats (moderator undo-add).

        Floors at zero so totals never go negative. Returns 'updated',
        'not_found', or 'noop' (player exists but already at zero for the
        requested fields).
        """
        key = normalize_key(username)
        with self._lock, self._conn:
            existing = self._conn.execute(
                "SELECT kills, deaths, matches FROM players WHERE roblox_key = ?",
                (key,),
            ).fetchone()
            if existing is None:
                return "not_found"

            new_kills = max(0, existing["kills"] - kills)
            new_deaths = max(0, existing["deaths"] - deaths)
            new_matches = max(0, existing["matches"] - matches)

            if (new_kills == existing["kills"]
                    and new_deaths == existing["deaths"]
                    and new_matches == existing["matches"]):
                return "noop"

            self._conn.execute(
                """
                UPDATE players
                SET kills = ?, deaths = ?, matches = ?, kdr = ?, display_name = ?
                WHERE roblox_key = ?
                """,
                (new_kills, new_deaths, new_matches,
                 compute_kdr(new_kills, new_deaths), username.strip(), key),
            )
            return "updated"

    def _remove_stats_for_discord_sync(
        self, discord_id: str, kills: int, deaths: int, matches: int
    ) -> AdjustResult:
        """Subtract deltas from a Discord user's *combined* stats.

        Lands on their main account (most matches), same as /add and /adjust.
        Floors at zero.
        """
        with self._lock, self._conn:
            rows = self._conn.execute(
                "SELECT * FROM players WHERE discord_id = ?", (discord_id,)
            ).fetchall()
            if not rows:
                return AdjustResult(status="not_linked")

            accounts = [self._row_to_player(r) for r in rows]
            primary = max(accounts, key=lambda p: (p.matches, p.kills))

            new_kills = max(0, primary.kills - kills)
            new_deaths = max(0, primary.deaths - deaths)
            new_matches = max(0, primary.matches - matches)

            self._conn.execute(
                """
                UPDATE players
                SET kills = ?, deaths = ?, matches = ?, kdr = ?
                WHERE roblox_key = ?
                """,
                (new_kills, new_deaths, new_matches,
                 compute_kdr(new_kills, new_deaths), primary.roblox_key),
            )

            updated = [self._row_to_player(r) for r in self._conn.execute(
                "SELECT * FROM players WHERE discord_id = ?", (discord_id,)
            ).fetchall()]

        return AdjustResult(
            status="ok",
            before=primary,
            aggregate=AggregateStats.from_players(updated),
        )

    def _rename_player_sync(self, old: str, new: str) -> str:
        """Rename a player, merging into the target if it already exists.

        Returns one of: 'not_found', 'renamed', 'merged', 'noop'.
        Also rewrites the username inside stored submission payloads so that a
        later /undo still reverses the (now-renamed) player correctly.
        """
        old_key, new_key = normalize_key(old), normalize_key(new)
        new_display = new.strip()
        with self._lock, self._conn:
            old_row = self._conn.execute(
                "SELECT * FROM players WHERE roblox_key = ?", (old_key,)
            ).fetchone()
            if old_row is None:
                return "not_found"

            if old_key == new_key:
                # Same handle, just fixing capitalization / display.
                self._conn.execute(
                    "UPDATE players SET display_name = ? WHERE roblox_key = ?",
                    (new_display, old_key),
                )
                status = "noop"
            else:
                new_row = self._conn.execute(
                    "SELECT * FROM players WHERE roblox_key = ?", (new_key,)
                ).fetchone()
                if new_row is None:
                    # Simple key change.
                    self._conn.execute(
                        "UPDATE players SET roblox_key = ?, display_name = ? "
                        "WHERE roblox_key = ?",
                        (new_key, new_display, old_key),
                    )
                    status = "renamed"
                else:
                    # Merge old totals into the existing target row.
                    total_k = new_row["kills"] + old_row["kills"]
                    total_d = new_row["deaths"] + old_row["deaths"]
                    matches = new_row["matches"] + old_row["matches"]
                    discord_id = new_row["discord_id"] or old_row["discord_id"]
                    self._conn.execute(
                        """
                        UPDATE players
                        SET kills = ?, deaths = ?, matches = ?, kdr = ?,
                            display_name = ?, discord_id = ?
                        WHERE roblox_key = ?
                        """,
                        (total_k, total_d, matches,
                         compute_kdr(total_k, total_d), new_display, discord_id,
                         new_key),
                    )
                    self._conn.execute(
                        "DELETE FROM players WHERE roblox_key = ?", (old_key,)
                    )
                    status = "merged"

            # Rewrite historical submission payloads so undo stays consistent.
            for row in self._conn.execute(
                "SELECT id, payload FROM submissions"
            ).fetchall():
                entries = json.loads(row["payload"])
                changed = False
                for entry in entries:
                    if normalize_key(entry["username"]) == old_key:
                        entry["username"] = new_display
                        changed = True
                if changed:
                    self._conn.execute(
                        "UPDATE submissions SET payload = ? WHERE id = ?",
                        (json.dumps(entries), row["id"]),
                    )
        return status

    def _leaderboard_sync(self, limit: int, min_matches: int) -> list[PlayerStats]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM players
                WHERE matches >= ?
                ORDER BY kdr DESC, kills DESC
                LIMIT ?
                """,
                (min_matches, limit),
            ).fetchall()
        return [self._row_to_player(r) for r in rows]

    def _grouped_leaderboard_sync(
        self, limit: int, min_matches: int
    ) -> LeaderboardPage:
        """Leaderboard ranked by person: one row per linked Discord user.

        Accounts linked to the same Discord user are summed into one row, so a
        player with alts — or whose name OCR reads two ways — appears once with
        their real totals.

        Accounts nobody has linked are left off entirely. Most of them are OCR
        misread stubs rather than people, so ranking them alongside real
        players would be noise at best and misleading at worst.

        No hard ceiling on total matches stored — ``limit`` only controls how
        many *rows are returned*, not how many the database can hold.
        """
        limit = max(1, min(int(limit), 100_000))
        min_matches = max(0, int(min_matches))

        with self._lock:
            # Only load what we need: linked for ranking, unlinked count for footer
            linked_rows = self._conn.execute(
                "SELECT * FROM players WHERE discord_id IS NOT NULL"
            ).fetchall()
            held_back = self._conn.execute(
                """
                SELECT COUNT(*) AS n FROM players
                WHERE discord_id IS NULL AND matches >= ?
                """,
                (min_matches,),
            ).fetchone()["n"]

        groups: dict[str, list[PlayerStats]] = {}
        for r in linked_rows:
            p = self._row_to_player(r)
            groups.setdefault(p.discord_id, []).append(p)  # type: ignore[arg-type]

        entries = [AggregateStats.from_players(g) for g in groups.values()]
        entries = [e for e in entries if e.matches >= min_matches]
        entries.sort(key=lambda e: (-e.kdr, -e.kills))
        return LeaderboardPage(
            entries=entries[:limit], unlinked_held_back=int(held_back)
        )

    def _submission_rosters_sync(self) -> list[set[str]]:
        """The set of normalized usernames on each recorded scoreboard.

        Two names that never share a scoreboard are good candidates for being
        one misread player — real rivals turn up in the same match eventually.
        """
        with self._lock:
            rows = self._conn.execute("SELECT payload FROM submissions").fetchall()
        return [
            {normalize_key(e["username"]) for e in json.loads(r["payload"])}
            for r in rows
        ]

    def _all_players_sync(self) -> list[PlayerStats]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM players ORDER BY kdr DESC, kills DESC"
            ).fetchall()
        return [self._row_to_player(r) for r in rows]

    def _recent_submissions_sync(self, limit: int = 10) -> list[SubmissionRecord]:
        limit = max(1, min(100, int(limit)))
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM submissions ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._row_to_submission(r) for r in rows]

    def _get_submission_sync(self, submission_id: int) -> SubmissionRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM submissions WHERE id = ?",
                (int(submission_id),),
            ).fetchone()
        return self._row_to_submission(row) if row else None

    def _count_stats_sync(self) -> dict[str, int]:
        """Quick totals for presence / /server overview."""
        with self._lock:
            players = self._conn.execute(
                "SELECT COUNT(*) AS n FROM players"
            ).fetchone()["n"]
            linked = self._conn.execute(
                "SELECT COUNT(*) AS n FROM players WHERE discord_id IS NOT NULL"
            ).fetchone()["n"]
            matches = self._conn.execute(
                "SELECT COUNT(*) AS n FROM submissions"
            ).fetchone()["n"]
            kills = self._conn.execute(
                "SELECT COALESCE(SUM(kills), 0) AS n FROM players"
            ).fetchone()["n"]
        return {
            "players": int(players),
            "linked": int(linked),
            "matches": int(matches),
            "kills": int(kills),
        }

    def _rank_for_discord_sync(self, discord_id: str, min_matches: int = 1) -> int | None:
        """1-based KDR rank among linked players (no hard cap on roster size)."""
        page = self._grouped_leaderboard_sync(limit=100_000, min_matches=min_matches)
        for i, e in enumerate(page.entries):
            if e.discord_id == discord_id:
                return i + 1
        return None

    def _submission_count_sync(self) -> int:
        with self._lock:
            return int(
                self._conn.execute("SELECT COUNT(*) AS n FROM submissions")
                .fetchone()["n"]
            )

    # -- row mappers ---------------------------------------------------------

    @staticmethod
    def _row_to_player(row: sqlite3.Row) -> PlayerStats:
        return PlayerStats(
            roblox_key=row["roblox_key"],
            display_name=row["display_name"],
            discord_id=row["discord_id"],
            kills=row["kills"],
            deaths=row["deaths"],
            matches=row["matches"],
            kdr=row["kdr"],
        )

    @staticmethod
    def _row_to_submission(row: sqlite3.Row) -> SubmissionRecord:
        return SubmissionRecord(
            id=row["id"],
            data_hash=row["data_hash"],
            image_hash=row["image_hash"],
            submitter_id=row["submitter_id"],
            created_at=row["created_at"],
            entries=json.loads(row["payload"]),
        )

    # -- public async API ----------------------------------------------------

    async def find_duplicate(
        self, data_hash: str, image_hash: str | None
    ) -> SubmissionRecord | None:
        """Return an existing submission with the same data/image hash, if any."""
        return await asyncio.to_thread(
            self._find_duplicate_sync, data_hash, image_hash
        )

    async def apply_submission(
        self,
        entries: list[dict],
        data_hash: str,
        image_hash: str | None,
        submitter_id: str,
    ) -> SubmissionRecord:
        """Persist a new submission and update cumulative player stats."""
        return await asyncio.to_thread(
            self._apply_submission_sync,
            entries, data_hash, image_hash, submitter_id,
        )

    async def undo_last(
        self, submitter_id: str | None = None
    ) -> SubmissionRecord | None:
        """Reverse the latest submission, returning what was undone (or None)."""
        return await asyncio.to_thread(self._undo_last_sync, submitter_id)

    async def undo_by_id(
        self, submission_id: int, submitter_id: str | None = None
    ) -> SubmissionRecord | None:
        """Reverse a specific submission by id.

        If ``submitter_id`` is set, only undoes when that user submitted it.
        Returns None if missing or not owned.
        """
        return await asyncio.to_thread(
            self._undo_by_id_sync, submission_id, submitter_id
        )

    async def get_player(self, username: str) -> PlayerStats | None:
        """Fetch a single player's cumulative stats by username."""
        return await asyncio.to_thread(self._get_player_sync, username)

    async def get_players(self, usernames: Iterable[str]) -> dict[str, PlayerStats]:
        """Fetch several players by username in a single query.

        Returns a mapping of *normalized* key → PlayerStats for those that exist.
        """
        return await asyncio.to_thread(self._get_players_sync, usernames)

    async def link_discord(self, username: str, discord_id: str) -> LinkResult:
        """Attach a Discord user id to a player, creating them if they're new."""
        return await asyncio.to_thread(self._link_discord_sync, username, discord_id)

    async def unlink_discord(self, username: str) -> str:
        """Remove a player's Discord link.

        Returns 'not_found'|'not_linked'|'unlinked'.
        """
        return await asyncio.to_thread(self._unlink_discord_sync, username)

    async def players_for_discord(self, discord_id: str) -> list[PlayerStats]:
        """Every Roblox player linked to a given Discord user."""
        return await asyncio.to_thread(self._players_for_discord_sync, discord_id)

    async def all_links(self) -> list[PlayerStats]:
        """Every player that has a Discord account linked."""
        return await asyncio.to_thread(self._all_links_sync)

    async def set_stats(
        self, username: str, kills: int, deaths: int, matches: int | None = None
    ) -> str:
        """Overwrite a player's cumulative stats. Returns 'updated'|'created'."""
        return await asyncio.to_thread(
            self._set_stats_sync, username, kills, deaths, matches
        )

    async def set_stats_for_discord(
        self, discord_id: str, kills: int, deaths: int,
        matches: int | None = None,
    ) -> AdjustResult:
        """Make a Discord user's combined stats equal the given totals."""
        return await asyncio.to_thread(
            self._set_stats_for_discord_sync, discord_id, kills, deaths, matches
        )

    async def add_stats(
        self, username: str, kills: int, deaths: int, matches: int
    ) -> str:
        """Add deltas to a player's cumulative stats. Returns 'updated'|'created'."""
        return await asyncio.to_thread(
            self._add_stats_sync, username, kills, deaths, matches
        )

    async def add_stats_for_discord(
        self, discord_id: str, kills: int, deaths: int, matches: int
    ) -> AdjustResult:
        """Add deltas to a Discord user's combined stats (lands on main account)."""
        return await asyncio.to_thread(
            self._add_stats_for_discord_sync, discord_id, kills, deaths, matches
        )

    async def remove_stats(
        self, username: str, kills: int, deaths: int, matches: int
    ) -> str:
        """Subtract deltas from a player's stats (floors at 0). Returns
        'updated'|'not_found'|'noop'."""
        return await asyncio.to_thread(
            self._remove_stats_sync, username, kills, deaths, matches
        )

    async def remove_stats_for_discord(
        self, discord_id: str, kills: int, deaths: int, matches: int
    ) -> AdjustResult:
        """Subtract deltas from a Discord user's combined stats (lands on main)."""
        return await asyncio.to_thread(
            self._remove_stats_for_discord_sync, discord_id, kills, deaths, matches
        )

    async def rename_player(self, old: str, new: str) -> str:
        """Rename/merge a player. Returns 'not_found'|'renamed'|'merged'|'noop'."""
        return await asyncio.to_thread(self._rename_player_sync, old, new)

    async def leaderboard(
        self, limit: int = 10, min_matches: int = 1
    ) -> list[PlayerStats]:
        """Top players ordered by KDR then kills."""
        return await asyncio.to_thread(self._leaderboard_sync, limit, min_matches)

    async def grouped_leaderboard(
        self, limit: int = 10, min_matches: int = 1
    ) -> LeaderboardPage:
        """Top linked players by KDR, with each user's accounts summed."""
        return await asyncio.to_thread(
            self._grouped_leaderboard_sync, limit, min_matches
        )

    async def submission_rosters(self) -> list[set[str]]:
        """Normalized usernames per recorded scoreboard (for duplicate hunting)."""
        return await asyncio.to_thread(self._submission_rosters_sync)

    async def all_players(self) -> list[PlayerStats]:
        """Every player row, for /export."""
        return await asyncio.to_thread(self._all_players_sync)

    async def recent_submissions(self, limit: int = 10) -> list[SubmissionRecord]:
        """Most recent scoreboard submissions (newest first)."""
        return await asyncio.to_thread(self._recent_submissions_sync, limit)

    async def get_submission(self, submission_id: int) -> SubmissionRecord | None:
        """Fetch one submission by id, or None if it doesn't exist."""
        return await asyncio.to_thread(self._get_submission_sync, submission_id)

    async def count_stats(self) -> dict[str, int]:
        """Aggregate counts for presence and overview."""
        return await asyncio.to_thread(self._count_stats_sync)

    async def rank_for_discord(
        self, discord_id: str, min_matches: int = 1
    ) -> int | None:
        """1-based leaderboard rank for a Discord user, or None if unranked."""
        return await asyncio.to_thread(
            self._rank_for_discord_sync, discord_id, min_matches
        )

    async def submission_count(self) -> int:
        """Total number of recorded scoreboards (no upper limit)."""
        return await asyncio.to_thread(self._submission_count_sync)

    def close(self) -> None:
        """Close the underlying connection (call on shutdown)."""
        with self._lock:
            self._conn.close()
