"""
/rename — migrate a player's stats when their Roblox username changes.

Roblox lets users change their username, so this moves all cumulative stats
from the old handle to the new one. If a player already exists under the new
name, the two records are merged (kills/deaths/matches summed). Requires the
*Manage Server* permission. Historical submission records are rewritten too, so
/undo keeps working after a rename.
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from utils import build_player_embed, username_autocomplete, log_action


class RenameCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="rename",
        description="(Mod) Move a player's stats to a new Roblox username.",
    )
    @app_commands.describe(
        old_username="The misread/old username to move stats away from.",
        new_username="The correct username — pick an existing one to merge "
                     "into it, or type a new one.",
    )
    @app_commands.autocomplete(
        old_username=username_autocomplete,
        new_username=username_autocomplete,
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def rename(
        self,
        interaction: discord.Interaction,
        old_username: str,
        new_username: str,
    ) -> None:
        await interaction.response.defer(thinking=True)

        status = await self.bot.db.rename_player(old_username, new_username)

        if status == "not_found":
            await interaction.followup.send(
                f"🔍 No player named **{old_username}** exists in the database.",
                ephemeral=True,
            )
            return

        player = await self.bot.db.get_player(new_username)
        embed = build_player_embed(player)
        if status == "merged":
            embed.title = f"🔀 Merged into: {player.display_name}"
            note = (f"**{old_username}**'s stats were merged into the existing "
                    f"**{new_username}**.")
        elif status == "renamed":
            embed.title = f"✏️ Renamed: {player.display_name}"
            note = f"**{old_username}** is now **{new_username}**."
        else:  # noop — same handle, display refreshed
            embed.title = f"✏️ Updated: {player.display_name}"
            note = f"Display name updated to **{new_username}**."
        await interaction.followup.send(content=note, embed=embed)

        await log_action(
            action="rename",
            moderator=interaction.user,
            target=f"**{old_username}** → **{new_username}**",
            details=note,
            after=f"{player.kills}K / {player.deaths}D · {player.matches}m",
        )

    @rename.error
    async def rename_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        if isinstance(error, app_commands.MissingPermissions):
            msg = "🔒 You need the **Manage Server** permission to rename players."
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        else:
            raise error


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(RenameCog(bot))
