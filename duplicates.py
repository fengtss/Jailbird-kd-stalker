"""
Find Roblox accounts that are probably the same person.

OCR splits one player across several rows — "Astro" read as "Asto", "Koghz" as
"Koqhz", or a gang tag welded on as "MRCRYjuq". Each split row holds a slice of
their real stats. This module hunts those pairs so they can be linked (or
renamed) instead of found by eye.

Evidence used
-------------
* **Similar spelling** — a small edit distance between the two usernames.
* **A contained name** — one username ends with the other ("MRCRYjuq"/"juq"),
  which is what a merged gang tag looks like.
* **Never on the same scoreboard** — the decisive signal. Two genuinely
  different players in the same league turn up in a match together sooner or
  later; a name and its misread never can, because they're the same row. Pairs
  that *have* shared a scoreboard are therefore ruled out entirely.

Nothing here changes data — it only proposes pairs for a human to confirm. Two
similarly-named players really can be different people, and silently merging
them would be far worse than leaving a split row.
"""

from __future__ import annotations

from dataclasses import dataclass

from database import PlayerStats


def levenshtein(a: str, b: str, cap: int = 3) -> int:
    """Edit distance between two strings, bailing out once it exceeds ``cap``.

    Returns ``cap + 1`` to mean "further apart than we care about".
    """
    if a == b:
        return 0
    if abs(len(a) - len(b)) > cap:
        return cap + 1

    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        current = [i]
        for j, cb in enumerate(b, start=1):
            current.append(min(
                previous[j] + 1,          # deletion
                current[j - 1] + 1,       # insertion
                previous[j - 1] + (ca != cb),  # substitution
            ))
        if min(current) > cap:
            return cap + 1
        previous = current
    return previous[-1]


@dataclass(slots=True)
class Suspect:
    """A pair of accounts that look like one player."""

    #: The likely-wrong row (fewer matches).
    misread: PlayerStats
    #: The likely-correct row (more matches).
    correct: PlayerStats
    reason: str

    @property
    def suggestion(self) -> str:
        """What a moderator should do about this pair, as displayable text.

        Prose rather than a literal command string: Discord slash commands
        can't be pasted into the box, so a copyable command would be useless.
        """
        # If either side is already linked, pull the other onto that account.
        owner = self.correct.discord_id or self.misread.discord_id
        if owner:
            stray = (self.misread if self.misread.discord_id is None
                     else self.correct)
            return f"`/link add` **{stray.display_name}** → <@{owner}>"
        return (f"`/rename` **{self.misread.display_name}** → "
                f"**{self.correct.display_name}**, or link both to one account")


@dataclass(slots=True)
class Report:
    suspects: list[Suspect]
    #: Similar pairs dismissed because they shared a scoreboard (so they're
    #: different people). Surfaced as a count so the filtering isn't invisible.
    ruled_out: int


def find_suspects(
    players: list[PlayerStats],
    rosters: list[set[str]],
    max_distance: int = 2,
) -> Report:
    """Pair up accounts that are probably one player.

    ``rosters`` is one set of normalized usernames per recorded scoreboard.
    Only pairs with at least one *unlinked* account are reported — if both are
    already linked, a moderator has ruled on them.
    """
    # Every pair of names that has shared a scoreboard.
    together: set[frozenset[str]] = set()
    for roster in rosters:
        names = sorted(roster)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                together.add(frozenset((a, b)))

    suspects: list[Suspect] = []
    ruled_out = 0

    for i, p in enumerate(players):
        for q in players[i + 1:]:
            # Both already linked -> a moderator has already decided.
            if p.discord_id and q.discord_id:
                continue

            reason = _why_similar(p, q, max_distance)
            if reason is None:
                continue

            if frozenset((p.roblox_key, q.roblox_key)) in together:
                ruled_out += 1  # seen in the same match -> different players
                continue

            # More matches = more likely the real spelling.
            correct, misread = ((p, q) if p.matches >= q.matches else (q, p))
            suspects.append(Suspect(misread=misread, correct=correct,
                                    reason=reason))

    # Most confident first: closest spelling, then biggest stat impact.
    suspects.sort(key=lambda s: (-s.misread.matches, s.misread.display_name))
    return Report(suspects=suspects, ruled_out=ruled_out)


def _why_similar(a: PlayerStats, b: PlayerStats, max_distance: int) -> str | None:
    """Why these two names might be the same player, or None if they're not."""
    distance = levenshtein(a.roblox_key, b.roblox_key, cap=max_distance)
    if distance <= max_distance:
        unit = "character" if distance == 1 else "characters"
        return f"{distance} {unit} apart"

    short, long_ = ((a, b) if len(a.roblox_key) <= len(b.roblox_key) else (b, a))
    # A merged gang tag looks exactly like this: "MRCRYjuq" ends with "juq".
    if len(short.roblox_key) >= 3 and long_.roblox_key.endswith(short.roblox_key):
        return (f"“{long_.display_name}” ends with “{short.display_name}” "
                f"— looks like a merged tag")
    return None
