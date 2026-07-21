"""
/link — pair Roblox in-game usernames with Discord accounts.

Once a username is linked, every place the bot names that player (match embeds,
/player, /link list) renders a real Discord mention instead of a plain @name.

Subcommands:
    /link add <username> <member>   (Mod) create or move a link
    /link remove <username>         (Mod) drop a link
    /link who [member]              who is this Discord user in-game?
    /link list                      every link on the server

Creating and removing links requires the *Manage Server* permission, so players
can't claim someone else's stats. The read-only lookups are open to everyone.

A username does NOT have to exist in the database yet — /link add will
pre-register it, so a full roster can be linked before the first scrim. A
pre-registered player starts at 0 matches and stays off the leaderboard until
they actually appear on a scoreboard.

One Discord user may hold several Roblox usernames (alts); stats are still
tracked separately per username.
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from database import AggregateStats
from utils import build_aggregate_embed, build_player_embed, username_autocomplete, log_action


class LinkCog(commands.GroupCog, name="link",
              description="Pair Roblox usernames with Discord accounts."):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # -- mod-only mutations --------------------------------------------------

    @app_commands.command(
        name="add",
        description="(Mod) Link a Roblox username to a Discord member.",
    )
    @app_commands.describe(
        username="Start typing to pick a recorded username — or type a new one "
                 "to pre-register it.",
        member="The Discord member to link it to.",
    )
    @app_commands.autocomplete(username=username_autocomplete)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def add(
        self,
        interaction: discord.Interaction,
        username: str,
        member: discord.Member,
    ) -> None:
        await interaction.response.defer(thinking=True)

        result = await self.bot.db.link_discord(username, str(member.id))
        player = result.player

        if result.status == "noop":
            note = (f"**{player.display_name}** is already linked to "
                    f"{member.mention}. Nothing changed.")
        elif result.status == "created":
            note = (f"🔗 Pre-registered **{username}** and linked them to "
                    f"{member.mention}. They'll appear on the leaderboard once "
                    f"they show up on a scoreboard.")
        elif result.status == "relinked":
            note = (f"🔗 Moved **{player.display_name}** from "
                    f"<@{result.previous_discord_id}> to {member.mention}.")
        else:  # linked
            note = f"🔗 Linked **{player.display_name}** to {member.mention}."

        embed = build_player_embed(player)
        embed.title = f"🔗 {player.display_name}"
        await interaction.followup.send(content=note, embed=embed)

        await log_action(
            action="link",
            moderator=interaction.user,
            target=f"**{player.display_name}** → {member.mention}",
            details=note,
        )

    @app_commands.command(
        name="remove",
        description="(Mod) Unlink a Roblox username from its Discord member.",
    )
    @app_commands.describe(username="The Roblox username to unlink.")
    @app_commands.autocomplete(username=username_autocomplete)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def remove(
        self, interaction: discord.Interaction, username: str
    ) -> None:
        await interaction.response.defer(thinking=True)

        status = await self.bot.db.unlink_discord(username)
        if status == "not_found":
            await interaction.followup.send(
                f"🔍 No player named **{username}** exists in the database.",
                ephemeral=True,
            )
        elif status == "not_linked":
            await interaction.followup.send(
                f"**{username}** isn't linked to a Discord account.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                f"🔓 Unlinked **{username}**. Their stats are untouched."
            )
            await log_action(
                action="unlink",
                moderator=interaction.user,
                target=f"**{username}**",
                details="Link removed — stats untouched",
            )

    # -- open lookups --------------------------------------------------------

    @app_commands.command(
        name="who",
        description="Show which Roblox username(s) a Discord member plays as.",
    )
    @app_commands.describe(
        member="The Discord member to look up (defaults to you).",
    )
    async def who(
        self,
        interaction: discord.Interaction,
        member: discord.Member | None = None,
    ) -> None:
        await interaction.response.defer(thinking=True)

        target = member or interaction.user
        players = await self.bot.db.players_for_discord(str(target.id))

        if not players:
            who = "You have" if member is None else f"{target.mention} has"
            await interaction.followup.send(
                f"🔍 {who} no Roblox username linked. A moderator can set one "
                f"with `/link add`.",
                ephemeral=True,
            )
            return

        # A single link reads better as the full stat card.
        if len(players) == 1:
            embed = build_player_embed(players[0])
            embed.description = f"{target.mention} plays as **{players[0].display_name}**"
            await interaction.followup.send(embed=embed)
            return

        # Same view /player gives, so the combined totals match wherever you look.
        await interaction.followup.send(
            embed=build_aggregate_embed(
                target, AggregateStats.from_players(players)
            )
        )

    @app_commands.command(
        name="list",
        description="List every Roblox username linked to a Discord account.",
    )
    async def list_links(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)

        players = await self.bot.db.all_links()
        if not players:
            await interaction.followup.send(
                "No players are linked yet. A moderator can link one with "
                "`/link add`.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title="🔗 Linked players",
            color=discord.Color.blurple(),
        )
        lines = [f"**{p.display_name}** — <@{p.discord_id}>" for p in players]

        # Embed descriptions cap at 4096 chars; page into fields if the roster
        # outgrows it rather than letting Discord reject the whole reply.
        body = "\n".join(lines)
        if len(body) <= 4096:
            embed.description = body
        else:
            chunk: list[str] = []
            size = 0
            for line in lines:
                if size + len(line) + 1 > 1024:
                    embed.add_field(name="​", value="\n".join(chunk),
                                    inline=False)
                    chunk, size = [], 0
                chunk.append(line)
                size += len(line) + 1
            if chunk:
                embed.add_field(name="​", value="\n".join(chunk),
                                inline=False)

        embed.set_footer(text=f"{len(players)} linked player(s)")
        await interaction.followup.send(embed=embed)

    # -- errors --------------------------------------------------------------

    async def cog_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        if isinstance(error, app_commands.MissingPermissions):
            msg = ("🔒 You need the **Manage Server** permission to change "
                   "player links. Try `/link who` or `/link list` instead.")
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        else:
            raise error


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(LinkCog(bot))
