"""
Shared autocomplete for slash-command username arguments.

Typing the username *exactly* as OCR read it is the awkward part of /link,
/rename and /adjust — a mangled name like "MRCRYjuq" or a near-twin like
"Koqhz" vs "Koghz" is easy to get wrong, and a typo doesn't error: /link add
would silently pre-register the typo as a brand-new player.

Attaching this to a username argument turns recall into recognition — Discord
shows the matching recorded names as you type and you pick one.
"""

from __future__ import annotations

import discord
from discord import app_commands

from database import PlayerStats

#: Discord renders at most 25 autocomplete suggestions.
_MAX_CHOICES = 25


def _label(player: PlayerStats) -> str:
    """Choice text: the name plus enough context to pick the right twin."""
    matches = f"{player.matches} match{'' if player.matches == 1 else 'es'}"
    suffix = f"{matches}, linked" if player.discord_id else matches
    # Discord caps choice names at 100 characters.
    return f"{player.display_name} — {suffix}"[:100]


async def username_autocomplete(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    """Suggest recorded Roblox usernames, closest match first."""
    players: list[PlayerStats] = await interaction.client.db.all_players()  # type: ignore[attr-defined]
    needle = current.strip().lower()

    if needle:
        players = [p for p in players if needle in p.display_name.lower()]
        # Prefix matches first — typing "ast" should offer Asto/Astro ahead of
        # a name that merely contains "ast" in the middle.
        players.sort(key=lambda p: (
            not p.display_name.lower().startswith(needle),
            p.display_name.lower(),
        ))
    else:
        # Nothing typed yet: most-active players first, then A–Z.
        players.sort(key=lambda p: (-p.matches, p.display_name.lower()))

    return [
        app_commands.Choice(name=_label(p), value=p.display_name)
        for p in players[:_MAX_CHOICES]
    ]
