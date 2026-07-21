"""
/players — list every Roblox username the bot has recorded stats for.

/leaderboard only shows the top N by KDR, and /export hands back a CSV you have
to download and open. This is the quick "what names does the bot actually know?"
lookup — the one you want before running /link, /rename, or /adjust, all of
which need a username spelled exactly as the scoreboard was read.

Listed A–Z rather than by rank, so OCR misreads of the same player sit next to
each other ("Asto" beside "Astro") and are easy to spot.

Replies are ephemeral: a 50-line roster would drown the scrim channel.
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from utils import build_players_embed


class PlayersCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="players",
        description="List every Roblox username the bot has stats for.",
    )
    @app_commands.describe(
        search="Only show usernames containing this text.",
        linked="Show only players linked to a Discord account (or only unlinked).",
    )
    @app_commands.choices(linked=[
        app_commands.Choice(name="Linked only", value="yes"),
        app_commands.Choice(name="Not linked only", value="no"),
    ])
    async def players(
        self,
        interaction: discord.Interaction,
        search: str | None = None,
        linked: app_commands.Choice[str] | None = None,
    ) -> None:
        await interaction.response.defer(thinking=True, ephemeral=True)

        players = await self.bot.db.all_players()

        if search:
            needle = search.strip().lower()
            players = [p for p in players if needle in p.display_name.lower()]
        if linked is not None:
            want_linked = linked.value == "yes"
            players = [p for p in players
                       if (p.discord_id is not None) == want_linked]

        # A–Z, case-insensitively, so misread pairs end up adjacent.
        players.sort(key=lambda p: p.display_name.lower())

        await interaction.followup.send(
            embed=build_players_embed(players, search), ephemeral=True
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(PlayersCog(bot))
