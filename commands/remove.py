"""
/remove — moderator subtraction of kills/deaths from a player's totals.

The opposite of /add. Use when you accidentally /add'd the wrong numbers
(e.g. /add 3 8 and meant something else) and just want to take those same
amounts back off. Totals never go below zero.

Two ways to aim it:

* ``user:`` — subtracts from that Discord member's **combined** totals. The
  change lands on their main account (the one with the most matches).
* ``username:`` — subtracts from one Roblox account, linked or not.

``matches`` defaults to **1**. Pass ``matches:0`` to only touch kills/deaths.

Requires the *Manage Server* permission.
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from utils import build_aggregate_embed, build_player_embed, username_autocomplete, log_action


class RemoveCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="remove",
        description="(Mod) Subtract kills/deaths from a player's totals (undo a bad /add).",
    )
    @app_commands.describe(
        user="Discord member — subtracts from their combined totals across all "
             "linked accounts.",
        username="Or a single Roblox account to subtract from instead.",
        kills="Kills to remove.",
        deaths="Deaths to remove.",
        matches="Matches to remove (default 1). Use 0 to only remove kills/deaths.",
    )
    @app_commands.autocomplete(username=username_autocomplete)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def remove(
        self,
        interaction: discord.Interaction,
        kills: app_commands.Range[int, 0, 1_000_000],
        deaths: app_commands.Range[int, 0, 1_000_000],
        user: discord.Member | None = None,
        username: str | None = None,
        matches: app_commands.Range[int, 0, 1_000_000] = 1,
    ) -> None:
        if (user is None) == (username is None):
            await interaction.response.send_message(
                "Give me either a Discord `user` or a Roblox `username` — "
                "exactly one.",
                ephemeral=True,
            )
            return
        if kills == 0 and deaths == 0 and matches == 0:
            await interaction.response.send_message(
                "Nothing to remove — set at least one of `kills`, `deaths`, or "
                "`matches` above 0.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True)
        if user is not None:
            await self._remove_user(interaction, user, kills, deaths, matches)
        else:
            await self._remove_account(
                interaction, username, kills, deaths, matches  # type: ignore[arg-type]
            )

    async def _remove_user(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        kills: int,
        deaths: int,
        matches: int,
    ) -> None:
        result = await self.bot.db.remove_stats_for_discord(
            str(user.id), kills, deaths, matches
        )

        if result.status == "not_linked":
            await interaction.followup.send(
                f"⚠️ {user.mention} has no Roblox account linked, so there's "
                f"nothing to remove from. Link one with `/link add` first, or "
                f"target an account directly with `username:`.",
                ephemeral=True,
            )
            return

        agg, before = result.aggregate, result.before
        embed = build_aggregate_embed(user, agg)
        embed.title = f"➖ Removed: {user.display_name}"

        note = (f"Removed {_delta(kills, deaths, matches)} from {user.mention} — "
                f"combined totals now **{agg.kills}K / {agg.deaths}D** "
                f"(KDR {agg.kdr:.2f}).")
        if len(agg.accounts) > 1:
            note += (f"\nApplied to **{before.display_name}** (their main "
                     f"account): {before.kills}K/{before.deaths}D → "
                     f"{_after(agg, before)}. Their other account(s) are "
                     f"unchanged.")
        await interaction.followup.send(content=note, embed=embed)

        await log_action(
            action="remove",
            moderator=interaction.user,
            target=f"{user.mention} (`{user}`)",
            changes={"kills": -kills, "deaths": -deaths, "matches": -matches},
            before=f"{before.kills}K / {before.deaths}D · {before.matches}m",
            after=f"{agg.kills}K / {agg.deaths}D · {agg.matches}m",
        )

    async def _remove_account(
        self,
        interaction: discord.Interaction,
        username: str,
        kills: int,
        deaths: int,
        matches: int,
    ) -> None:
        status = await self.bot.db.remove_stats(username, kills, deaths, matches)

        if status == "not_found":
            await interaction.followup.send(
                f"🔍 No player named **{username}** exists in the database.",
                ephemeral=True,
            )
            return
        if status == "noop":
            await interaction.followup.send(
                f"**{username}** already has 0 in the fields you tried to "
                f"remove — nothing changed.",
                ephemeral=True,
            )
            return

        player = await self.bot.db.get_player(username)
        embed = build_player_embed(player)
        embed.title = f"➖ Updated: {player.display_name}"

        content = f"Removed {_delta(kills, deaths, matches)} from **{player.display_name}**."
        if player.discord_id:
            accounts = await self.bot.db.players_for_discord(player.discord_id)
            if len(accounts) > 1:
                content += (f"\nℹ️ This is one of <@{player.discord_id}>'s "
                            f"{len(accounts)} linked accounts — their combined "
                            f"totals changed too. Use `user:` to subtract from "
                            f"the combined figure directly.")
        await interaction.followup.send(content=content, embed=embed)

        await log_action(
            action="remove",
            moderator=interaction.user,
            target=f"**{player.display_name}**",
            changes={"kills": -kills, "deaths": -deaths, "matches": -matches},
            after=f"{player.kills}K / {player.deaths}D · {player.matches}m",
        )

    @remove.error
    async def remove_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        if isinstance(error, app_commands.MissingPermissions):
            msg = "🔒 You need the **Manage Server** permission to remove stats."
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        else:
            raise error


def _delta(kills: int, deaths: int, matches: int) -> str:
    """Human summary of what's being removed, skipping the zero parts."""
    parts = []
    if kills:
        parts.append(f"**-{kills}K**")
    if deaths:
        parts.append(f"**-{deaths}D**")
    if matches:
        parts.append(f"**-{matches} match{'es' if matches != 1 else ''}**")
    return " / ".join(parts)


def _after(agg, before) -> str:
    """How the subtracted account reads now."""
    now = next((a for a in agg.accounts if a.roblox_key == before.roblox_key),
               None)
    return f"{now.kills}K/{now.deaths}D" if now else "updated"


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(RemoveCog(bot))
