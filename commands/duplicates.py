"""
/duplicates — find players OCR has split across two usernames.

Scans every scoreboard the bot has recorded (the stored submission payloads)
for pairs of accounts that are probably one person: similarly spelled, and
never seen on the same scoreboard. Reports them with the evidence and a
suggested fix; changes nothing on its own.

Requires *Manage Server* — it's a cleanup tool, and the reply is ephemeral.
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from duplicates import find_suspects
from utils import build_duplicates_embed


class DuplicatesCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="duplicates",
        description="(Mod) Find players recorded under two names by OCR.",
    )
    @app_commands.describe(
        sensitivity="How different two names may be. 1 = strict, 3 = loose "
                    "(more suggestions, more false alarms). Default 2.",
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.checks.cooldown(1, 15.0)
    async def duplicates(
        self,
        interaction: discord.Interaction,
        sensitivity: app_commands.Range[int, 1, 3] = 2,
    ) -> None:
        await interaction.response.defer(thinking=True, ephemeral=True)

        players = await self.bot.db.all_players()
        rosters = await self.bot.db.submission_rosters()
        report = find_suspects(players, rosters, max_distance=sensitivity)

        await interaction.followup.send(
            embed=build_duplicates_embed(report), ephemeral=True
        )

    @duplicates.error
    async def duplicates_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        if isinstance(error, app_commands.MissingPermissions):
            msg = ("🔒 You need the **Manage Server** permission to scan for "
                   "duplicates.")
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        else:
            raise error


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(DuplicatesCog(bot))
