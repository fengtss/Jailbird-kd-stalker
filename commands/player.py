"""
/player — look up cumulative stats.

The primary lookup is by **Discord user**: one player may hold several Roblox
accounts — genuine alts, or the same name read inconsistently by OCR (e.g.
"Koghz" and "Koqhz") — so their kills and deaths are summed across every
account linked to them via /link.

`username` remains as a fallback for players who aren't linked to Discord yet.
Looking up a username that *is* linked shows the owner's combined stats, so you
get the whole picture no matter which account you happen to name.

Username matching ignores capitalisation and surrounding whitespace.
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from database import AggregateStats, PlayerStats
from utils import build_aggregate_embed, build_player_embed, username_autocomplete


class PlayerCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="player",
        description="Show a player's combined stats across their linked accounts.",
    )
    @app_commands.describe(
        user="Discord member — sums every Roblox account linked to them "
             "(defaults to you).",
        username="Look up one Roblox username instead — for unlinked players.",
    )
    @app_commands.autocomplete(username=username_autocomplete)
    async def player(
        self,
        interaction: discord.Interaction,
        user: discord.Member | None = None,
        username: str | None = None,
    ) -> None:
        if user is not None and username is not None:
            await interaction.response.send_message(
                "Give me either a Discord `user` or a Roblox `username` — not "
                "both.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True)
        if username is not None:
            await self._by_username(interaction, username)
        else:
            # No arguments at all means "show me my own stats".
            await self._by_discord(interaction, user or interaction.user)

    # -- lookup paths --------------------------------------------------------

    async def _by_discord(
        self, interaction: discord.Interaction, target: discord.abc.User
    ) -> None:
        players = await self.bot.db.players_for_discord(str(target.id))
        if not players:
            subject = ("You have" if target.id == interaction.user.id
                       else f"{target.mention} has")
            await interaction.followup.send(
                f"🔍 {subject} no Roblox account linked yet. A moderator can "
                f"link one with `/link add`, or look up a Roblox username "
                f"directly with `/player username:<name>`.",
                ephemeral=True,
            )
            return
        await interaction.followup.send(embed=await self._embed_for(target, players))

    async def _by_username(
        self, interaction: discord.Interaction, username: str
    ) -> None:
        player = await self.bot.db.get_player(username)
        if player is None:
            await interaction.followup.send(
                f"🔍 No stats found for **{username.strip()}**. Capitalisation "
                f"doesn't matter, but the spelling must match what the "
                f"scoreboard read — try `/leaderboard` to see recorded names.",
                ephemeral=True,
            )
            return

        # If this account is linked, show the owner's whole picture rather than
        # just the one account the caller happened to name.
        if player.discord_id:
            accounts = await self.bot.db.players_for_discord(player.discord_id)
            owner = self._resolve_member(interaction, player.discord_id)
            if owner is not None and len(accounts) > 1:
                await interaction.followup.send(
                    content=(f"**{player.display_name}** is one of "
                             f"{owner.mention}'s {len(accounts)} linked "
                             f"accounts — showing their combined stats."),
                    embed=build_aggregate_embed(
                        owner, AggregateStats.from_players(accounts)
                    ),
                )
                return

        await interaction.followup.send(embed=build_player_embed(player))

    # -- helpers -------------------------------------------------------------

    @staticmethod
    def _resolve_member(
        interaction: discord.Interaction, discord_id: str
    ) -> discord.Member | None:
        """The linked member, or None if they've left the server."""
        if interaction.guild is None:
            return None
        try:
            return interaction.guild.get_member(int(discord_id))
        except ValueError:
            return None

    async def _rank_for(self, discord_id: str) -> int | None:
        """1-based KDR rank among linked players, or None if unranked."""
        return await self.bot.db.rank_for_discord(discord_id, min_matches=1)

    async def _embed_for(
        self, target: discord.abc.User, players: list[PlayerStats]
    ) -> discord.Embed:
        rank = await self._rank_for(str(target.id))
        if len(players) == 1:
            embed = build_player_embed(players[0], rank=rank)
            embed.description = f"{target.mention} — **{players[0].display_name}**"
            return embed
        return build_aggregate_embed(
            target, AggregateStats.from_players(players), rank=rank
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(PlayerCog(bot))
