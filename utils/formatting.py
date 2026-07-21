"""
Presentation helpers: turn database/OCR objects into the exact text and
Discord embeds shown to users.

The per-player block matches the format requested by the server:

    Player: Astro - @astro
    KDC: 386 - 207
    KDR: 1.86
"""

from __future__ import annotations

import discord

from database import AggregateStats, PlayerStats, compute_kdr


def _mention(discord_id: str | None, fallback: str) -> str:
    """Render a Discord mention if we have an id, else an @-prefixed name."""
    if discord_id:
        return f"<@{discord_id}>"
    return f"@{fallback}"


def format_submission_lines(
    entries: list[dict],
    discord_ids: dict[str, str | None] | None = None,
) -> str:
    """Format freshly-extracted entries into the multi-line block.

    ``discord_ids`` maps ``username.lower()`` -> discord id for any linked
    players so their mentions render as real pings.
    """
    discord_ids = discord_ids or {}
    blocks: list[str] = []
    for entry in entries:
        username = entry["username"]
        kills = int(entry["kills"])
        deaths = int(entry["deaths"])
        kdr = compute_kdr(kills, deaths)
        mention = _mention(discord_ids.get(username.lower()), username)
        blocks.append(
            f"Player: {username} - {mention}\n"
            f"KDC: {kills} - {deaths}\n"
            f"KDR: {kdr:.2f}"
        )
    return "\n\n".join(blocks)


def build_match_embed(
    entries: list[dict],
    totals: dict[str, PlayerStats],
    submitter: discord.abc.User,
    submission_id: int | None = None,
    dropped: list | None = None,
) -> discord.Embed:
    """Embed for an auto-processed scoreboard.

    For each player it shows this match's K/D, the updated cumulative K/D, and
    the new KDR. ``totals`` maps ``username.lower()`` -> updated PlayerStats.

    ``dropped`` lists player rows OCR couldn't read. When it's non-empty the
    embed says so loudly: a scoreboard of 12 recorded as 9 with a green tick is
    worse than a visible failure, because nobody knows to re-upload it.
    """
    dropped = dropped or []
    if dropped:
        embed = discord.Embed(
            title="⚠️ Match Recorded — but rows were missed",
            description=(f"Parsed **{len(entries)}** player(s), and **failed "
                         f"to read {len(dropped)}**. The stats below are "
                         f"incomplete — `/undo` and re-upload a sharper, "
                         f"uncropped screenshot to fix it."),
            color=discord.Color.orange(),
        )
    else:
        embed = discord.Embed(
            title="✅ Match Recorded",
            description=f"Parsed **{len(entries)}** player(s).",
            color=discord.Color.green(),
        )

    for entry in entries:
        username = entry["username"]
        m_k, m_d = int(entry["kills"]), int(entry["deaths"])
        stats = totals.get(username.lower())
        mention = _mention(stats.discord_id if stats else None, username)

        if stats is not None:
            value = (
                f"{mention}\n"
                f"This match: **{m_k}** K / **{m_d}** D\n"
                f"Total: **{stats.kills}** K / **{stats.deaths}** D "
                f"(KDR **{stats.kdr:.2f}**, {stats.matches} matches)"
            )
        else:  # extremely unlikely, but never crash the reply
            value = (f"{mention}\nThis match: **{m_k}** K / **{m_d}** D\n"
                     f"KDR **{compute_kdr(m_k, m_d):.2f}**")
        embed.add_field(name=username, value=value, inline=False)

    if dropped:
        from ocr import DROP_REASONS
        lines = []
        for d in dropped[:5]:
            why = DROP_REASONS.get(d.reason, d.reason)
            snippet = d.text[:60] + ("…" if len(d.text) > 60 else "")
            lines.append(f"• {why} — OCR saw: `{snippet or '(nothing)'}`")
        if len(dropped) > 5:
            lines.append(f"• …and {len(dropped) - 5} more")
        embed.add_field(name=f"⚠️ {len(dropped)} row(s) not recorded",
                        value="\n".join(lines), inline=False)

    footer = f"Submitted by {submitter.display_name}"
    if submission_id is not None:
        footer = f"Submission #{submission_id} • " + footer
    embed.set_footer(text=footer)
    return embed


def build_player_embed(player: PlayerStats) -> discord.Embed:
    """Embed for the /player lookup command."""
    mention = _mention(player.discord_id, player.display_name)
    embed = discord.Embed(
        title=f"🎯 {player.display_name}",
        description=mention,
        color=discord.Color.blurple(),
    )
    embed.add_field(name="Kills", value=str(player.kills))
    embed.add_field(name="Deaths", value=str(player.deaths))
    embed.add_field(name="KDR", value=f"{player.kdr:.2f}")
    embed.add_field(name="Matches", value=str(player.matches))
    return embed


def _account_lines(accounts: list[PlayerStats]) -> str:
    """Per-account breakdown, kept inside Discord's 1024-char field limit."""
    lines = [
        f"**{p.display_name}** — {p.kills}K / {p.deaths}D "
        f"(KDR {p.kdr:.2f}, {p.matches} matches)"
        for p in accounts
    ]
    value = "\n".join(lines)
    if len(value) <= 1024:
        return value

    kept: list[str] = []
    size = 0
    for line in lines:
        if size + len(line) + 1 > 950:
            break
        kept.append(line)
        size += len(line) + 1
    return "\n".join(kept) + f"\n…and {len(lines) - len(kept)} more"


def build_aggregate_embed(
    target: discord.abc.User, agg: AggregateStats
) -> discord.Embed:
    """Embed for one Discord user's stats summed across their linked accounts."""
    embed = discord.Embed(
        title=f"🎯 {target.display_name}",
        description=(f"{target.mention} — combined across "
                     f"**{len(agg.accounts)}** linked accounts"),
        color=discord.Color.blurple(),
    )
    embed.add_field(name="Kills", value=str(agg.kills))
    embed.add_field(name="Deaths", value=str(agg.deaths))
    embed.add_field(name="KDR", value=f"{agg.kdr:.2f}")
    embed.add_field(name="Matches", value=str(agg.matches))
    embed.add_field(name="Accounts", value=_account_lines(agg.accounts),
                    inline=False)
    return embed


def _chunk_lines(lines: list[str], limit: int = 1000) -> list[list[str]]:
    """Pack lines into groups that each fit in an embed field."""
    chunks: list[list[str]] = []
    current: list[str] = []
    size = 0
    for line in lines:
        if current and size + len(line) + 1 > limit:
            chunks.append(current)
            current, size = [], 0
        current.append(line)
        size += len(line) + 1
    if current:
        chunks.append(current)
    return chunks


#: Embeds cap at 6000 chars overall, so stop well short and tell the user to
#: narrow with `search` rather than silently dropping the tail.
_MAX_ROSTER_FIELDS = 5


def build_players_embed(
    players: list[PlayerStats], search: str | None = None
) -> discord.Embed:
    """Compact A–Z roster of every recorded username.

    Sorted alphabetically on purpose: OCR misreads of one name land next to
    each other ("Asto" beside "Astro"), which is what makes them easy to spot.
    """
    embed = discord.Embed(color=discord.Color.blurple())
    if not players:
        embed.title = "📋 Registered players"
        embed.description = (f"No usernames match **{search}**."
                             if search else "No players recorded yet.")
        return embed

    embed.title = f"📋 Registered players ({len(players)})"
    if search:
        embed.title = f"📋 Players matching “{search}” ({len(players)})"

    width = min(20, max(len(p.display_name) for p in players))
    lines = [
        f"{p.display_name[:20]:<{width}} {p.matches:>3}m"
        f"{' 🔗' if p.discord_id else ''}"
        for p in players
    ]

    chunks = _chunk_lines(lines)
    for chunk in chunks[:_MAX_ROSTER_FIELDS]:
        # A zero-width space: the field needs a name, but a visible one would
        # just add noise between the columns.
        embed.add_field(name="​", value="```\n" + "\n".join(chunk) + "\n```",
                        inline=False)

    shown = sum(len(c) for c in chunks[:_MAX_ROSTER_FIELDS])
    if shown < len(players):
        embed.add_field(
            name="​",
            value=f"…and **{len(players) - shown}** more — narrow it down with "
                  f"`/players search:<text>`.",
            inline=False,
        )
    embed.set_footer(text="🔗 = linked to a Discord account · Nm = matches played")
    return embed


def build_duplicates_embed(report, limit: int = 10) -> discord.Embed:
    """Embed for /duplicates — suspected OCR splits, worst offender first."""
    embed = discord.Embed(color=discord.Color.orange())

    if not report.suspects:
        embed.title = "🔍 No likely splits found"
        embed.description = (
            "Every similarly-named pair is either already linked or has been "
            "seen playing in the same match."
        )
    else:
        embed.title = f"🔍 Suspected split players ({len(report.suspects)})"
        embed.description = (
            "These look like one player recorded under two names. Each pair is "
            "similarly spelled **and** has never appeared on the same "
            "scoreboard — so they can't be two people in the same match.\n"
            "Check each one before acting; near-identical names really can be "
            "different players."
        )
        for s in report.suspects[:limit]:
            m, c = s.misread, s.correct
            embed.add_field(
                name=f"{m.display_name} → {c.display_name}",
                value=(
                    f"{s.reason}\n"
                    f"`{m.display_name}` {m.kills}K/{m.deaths}D · {m.matches}m\n"
                    f"`{c.display_name}` {c.kills}K/{c.deaths}D · {c.matches}m\n"
                    f"{s.suggestion}"
                ),
                inline=False,
            )
        if len(report.suspects) > limit:
            embed.add_field(
                name="​",
                value=f"…and **{len(report.suspects) - limit}** more.",
                inline=False,
            )

    if report.ruled_out:
        embed.set_footer(
            text=f"{report.ruled_out} similar pair(s) ruled out — they've "
                 f"shared a scoreboard, so they're different players."
        )
    return embed


def build_leaderboard_embed(page, title: str) -> discord.Embed:
    """Embed listing leaderboard rows, one per linked Discord user.

    Each player is shown as their Discord mention with every linked account's
    stats summed. Mentions inside an embed render as names without pinging.
    Unlinked accounts don't appear at all — see ``LeaderboardPage``.
    """
    embed = discord.Embed(title=f"🏆 {title}", color=discord.Color.gold())

    if not page.entries:
        # Distinguish "nobody is linked" from "nothing recorded" — otherwise an
        # empty board looks broken when it's really just waiting on /link add.
        if page.unlinked_held_back:
            embed.description = (
                f"No linked players to rank yet.\n\n"
                f"**{page.unlinked_held_back}** account(s) have stats but "
                f"aren't linked to anyone. Pair them with `/link add` and "
                f"they'll appear here — `/duplicates` finds the ones OCR split "
                f"in two."
            )
        else:
            embed.description = "No matches have been recorded yet."
        return embed

    lines = []
    medals = {0: "🥇", 1: "🥈", 2: "🥉"}
    for i, e in enumerate(page.entries):
        rank = medals.get(i, f"`#{i + 1}`")
        who = f"<@{e.discord_id}>"
        # Name the accounts behind a merged row so the numbers are checkable.
        if len(e.accounts) > 1:
            who += " *(" + " + ".join(a.display_name for a in e.accounts) + ")*"
        lines.append(
            f"{rank} {who} — KDR **{e.kdr:.2f}** "
            f"({e.kills}K / {e.deaths}D, {e.matches} matches)"
        )

    body = "\n".join(lines)
    if len(body) > 4096:  # embed description cap
        while len(body) > 4000 and lines:
            lines.pop()
            body = "\n".join(lines) + "\n…"
    embed.description = body

    footer = "Linked accounts are combined into one entry."
    if page.unlinked_held_back:
        footer += (f" {page.unlinked_held_back} unlinked account(s) not shown "
                   f"— /link add to include them.")
    embed.set_footer(text=footer)
    return embed


def build_scheduled_leaderboard_embed(page) -> discord.Embed:
    """Clean, professional Top-10 leaderboard for the scheduled webhook."""
    embed = discord.Embed(
        title="🏆 Jailbird KD Leaderboard",
        color=0xF1C40F,
    )

    if not page.entries:
        if page.unlinked_held_back:
            embed.description = (
                "No linked players ranked yet.\n\n"
                f"**{page.unlinked_held_back}** account(s) have stats but "
                "aren't linked. Use `/link add` to include them."
            )
        else:
            embed.description = "No matches recorded yet."
        embed.set_footer(text="Auto-updates every 5 minutes")
        return embed

    medals = {0: "🥇", 1: "🥈", 2: "🥉"}
    lines: list[str] = []

    for i, e in enumerate(page.entries):
        medal = medals.get(i, f"`#{i+1}`")
        mention = f"<@{e.discord_id}>" if e.discord_id else e.label

        line = (
            f"{medal} **{mention}**\n"
            f"　　`{e.kdr:.2f}` KDR  ·  **{e.kills:,}**K / **{e.deaths:,}**D  ·  {e.matches} matches"
        )
        if len(e.accounts) > 1:
            alts = ", ".join(a.display_name for a in e.accounts if a.display_name != e.label)
            if alts:
                line += f"\n　　*+ {alts}*"
        lines.append(line)

    embed.description = "\n\n".join(lines)

    footer = "Linked accounts combined"
    if page.unlinked_held_back:
        footer += f" · {page.unlinked_held_back} unlinked hidden"
    footer += " · Auto-updates every 5 minutes"
    embed.set_footer(text=footer)
    embed.timestamp = discord.utils.utcnow()
    return embed
