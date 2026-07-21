"""
Post-match OCR-split suggestions.

After a scoreboard is recorded, check whether any of its usernames look like
a known OCR split of another account. If so, post a compact staff-facing
message with action buttons (rename / ignore).

Ignored pairs are remembered so they don't keep popping up.
Never auto-merges — a human must click.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING

import discord

import config
from duplicates import Suspect, find_suspects
from database import normalize_key

if TYPE_CHECKING:
    from database import Database, PlayerStats

log = logging.getLogger(__name__)

_IGNORE_FILE: Path = config.DATABASE_PATH.parent / "ignored_splits.json"


def _pair_key(a: str, b: str) -> str:
    """Stable key for a pair of normalized usernames."""
    x, y = sorted((normalize_key(a), normalize_key(b)))
    return f"{x}|{y}"


def _load_ignored() -> set[str]:
    try:
        data = json.loads(_IGNORE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return {str(x) for x in data}
        if isinstance(data, dict) and "pairs" in data:
            return {str(x) for x in data["pairs"]}
    except Exception:
        pass
    return set()


def _save_ignored(pairs: set[str]) -> None:
    try:
        _IGNORE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _IGNORE_FILE.write_text(
            json.dumps({"pairs": sorted(pairs)}, indent=2),
            encoding="utf-8",
        )
    except Exception:
        log.exception("Could not save ignored OCR splits")


def ignore_pair(name_a: str, name_b: str) -> None:
    """Remember that this pair should not be suggested again."""
    pairs = _load_ignored()
    pairs.add(_pair_key(name_a, name_b))
    _save_ignored(pairs)
    log.info("Ignored OCR-split pair: %s", _pair_key(name_a, name_b))


def is_ignored(name_a: str, name_b: str) -> bool:
    return _pair_key(name_a, name_b) in _load_ignored()


class SplitSuggestView(discord.ui.View):
    """Buttons for a single suggested OCR split."""

    def __init__(self, suspect: Suspect, *, timeout: float = 3600) -> None:
        super().__init__(timeout=timeout)
        self.suspect = suspect
        self._handled = False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        perms = getattr(interaction.user, "guild_permissions", None)
        if perms is not None and perms.manage_guild:
            return True
        await interaction.response.send_message(
            "🔒 Only moderators (Manage Server) can use these buttons.",
            ephemeral=True,
        )
        return False

    @discord.ui.button(
        label="Rename (merge)", style=discord.ButtonStyle.primary, emoji="🔀"
    )
    async def rename_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if self._handled:
            await interaction.response.send_message("Already handled.", ephemeral=True)
            return
        await interaction.response.defer()
        old = self.suspect.misread.display_name
        new = self.suspect.correct.display_name
        status = await interaction.client.db.rename_player(old, new)
        self._handled = True
        self._disable_all()

        # Once merged (or attempted), never suggest this pair again
        ignore_pair(old, new)

        if status in ("renamed", "merged"):
            note = f"✅ Merged **{old}** → **{new}** (`{status}`)."
            color = 0x57F287
        elif status == "noop":
            note = "Already the same player — nothing to do."
            color = 0x95A5A6
        else:
            note = f"❌ Could not rename (`{status}`)."
            color = 0xE74C3C

        embed = (
            interaction.message.embeds[0]
            if interaction.message.embeds
            else discord.Embed()
        )
        embed.color = color
        embed.add_field(name="Result", value=note, inline=False)
        await interaction.message.edit(embed=embed, view=self)
        self.stop()

    @discord.ui.button(
        label="Ignore", style=discord.ButtonStyle.secondary, emoji="🙈"
    )
    async def ignore_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if self._handled:
            await interaction.response.send_message("Already handled.", ephemeral=True)
            return
        self._handled = True
        self._disable_all()

        # Remember forever so this pair never pops up again
        ignore_pair(
            self.suspect.misread.display_name,
            self.suspect.correct.display_name,
        )

        embed = (
            interaction.message.embeds[0]
            if interaction.message.embeds
            else discord.Embed()
        )
        embed.color = 0x95A5A6
        embed.add_field(
            name="Result",
            value=(
                "Ignored — left as separate players.\n"
                "-# This pair won’t be suggested again."
            ),
            inline=False,
        )
        await interaction.response.edit_message(embed=embed, view=self)
        self.stop()

    def _disable_all(self) -> None:
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True

    async def on_timeout(self) -> None:
        self._disable_all()


def suspects_for_match(
    match_usernames: list[str],
    players: list[PlayerStats],
    rosters: list[set[str]],
    *,
    max_distance: int = 2,
) -> list[Suspect]:
    """Return OCR-split suspects for this match, excluding ignored pairs."""
    report = find_suspects(players, rosters, max_distance=max_distance)
    keys = {normalize_key(u) for u in match_usernames}
    ignored = _load_ignored()
    out: list[Suspect] = []
    for s in report.suspects:
        if s.misread.roblox_key not in keys and s.correct.roblox_key not in keys:
            continue
        if _pair_key(s.misread.roblox_key, s.correct.roblox_key) in ignored:
            continue
        out.append(s)
    return out[:3]


async def maybe_post_split_suggestions(
    *,
    channel: discord.abc.Messageable,
    db: Database,
    match_usernames: list[str],
    submission_id: int | None,
) -> None:
    """If this match introduced likely OCR splits, post suggestion embeds."""
    try:
        players = await db.all_players()
        rosters = await db.submission_rosters()
        suspects = suspects_for_match(match_usernames, players, rosters)
        if not suspects:
            return

        for s in suspects:
            embed = discord.Embed(
                title="🔍 Possible OCR split",
                description=(
                    f"**{s.misread.display_name}** looks like **{s.correct.display_name}**\n"
                    f"{s.reason}\n\n"
                    f"`{s.misread.display_name}` — {s.misread.kills}K / "
                    f"{s.misread.deaths}D · {s.misread.matches}m\n"
                    f"`{s.correct.display_name}` — {s.correct.kills}K / "
                    f"{s.correct.deaths}D · {s.correct.matches}m\n\n"
                    f"{s.suggestion}"
                ),
                color=0xE67E22,
            )
            if submission_id is not None:
                embed.set_footer(text=f"From submission #{submission_id} · Mods only")
            else:
                embed.set_footer(text="Mods only")

            view = SplitSuggestView(s)
            await channel.send(embed=embed, view=view)
    except Exception:
        log.exception("Failed to post OCR-split suggestions")
