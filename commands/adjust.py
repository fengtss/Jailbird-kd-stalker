"""
/adjust — moderator correction of a player's cumulative stats.

Use when the bot mis-reads a scoreboard and someone's totals need fixing. The
values given are the new *absolute* totals, not deltas.

Two ways to aim it:

* ``user:`` — corrects that Discord member's **combined** totals across every
  Roblox account linked to them. This is usually what you want: it's the number
  /player and /leaderboard show.
* ``username:`` — corrects one Roblox account, linked or not.

Requires the *Manage Server* permission.
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from utils import build_aggregate_embed, build_player_embed, username_autocomplete, log_action


class AdjustCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="adjust",
        description="(Mod) Correct a player's cumulative kills/deaths.",
    )
    @app_commands.describe(
        user="Discord member — corrects their combined totals across all "
             "linked accounts.",
        username="Or a single Roblox account to correct instead.",
        kills="New cumulative kills total.",
        deaths="New cumulative deaths total.",
        matches="Optional: new matches-played total (leave blank to keep).",
    )
    @app_commands.autocomplete(username=username_autocomplete)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def adjust(
        self,
        interaction: discord.Interaction,
        kills: app_commands.Range[int, 0, 1_000_000],
        deaths: app_commands.Range[int, 0, 1_000_000],
        user: discord.Member | None = None,
        username: str | None = None,
        matches: app_commands.Range[int, 0, 1_000_000] | None = None,
    ) -> None:
        if (user is None) == (username is None):
            await interaction.response.send_message(
                "Give me either a Discord `user` or a Roblox `username` — "
                "exactly one.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True)
        if user is not None:
            await self._adjust_user(interaction, user, kills, deaths, matches)
        else:
            await self._adjust_account(
                interaction, username, kills, deaths, matches  # type: ignore[arg-type]
            )

    async def _adjust_user(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        kills: int,
        deaths: int,
        matches: int | None,
    ) -> None:
        result = await self.bot.db.set_stats_for_discord(
            str(user.id), kills, deaths, matches
        )

        if result.status == "not_linked":
            await interaction.followup.send(
                f"⚠️ {user.mention} has no Roblox account linked, so there's "
                f"nothing to adjust. Link one with `/link add` first, or "
                f"correct an account directly with `username:`.",
                ephemeral=True,
            )
            return
        if result.status == "impossible":
            await interaction.followup.send(
                f"⚠️ Can't set {user.mention}'s combined totals to "
                f"**{kills}K / {deaths}D**. {result.detail}",
                ephemeral=True,
            )
            return

        agg, before = result.aggregate, result.before
        embed = build_aggregate_embed(user, agg)
        embed.title = f"🛠️ Adjusted: {user.display_name}"

        # Be explicit about which account absorbed the change — the totals are
        # what was asked for, but the change had to land somewhere.
        note = (f"Set {user.mention}'s combined totals to **{agg.kills}K / "
                f"{agg.deaths}D** (KDR {agg.kdr:.2f}).")
        if len(agg.accounts) > 1:
            note += (f"\nApplied to **{before.display_name}** (their main "
                     f"account): {before.kills}K/{before.deaths}D → "
                     f"{_after(agg, before)}. Their other account(s) are "
                     f"unchanged.")
        await interaction.followup.send(content=note, embed=embed)

        await log_action(
            action="adjust",
            moderator=interaction.user,
            target=f"{user.mention} (`{user}`)",
            before=f"{before.kills}K / {before.deaths}D · {before.matches}m",
            after=f"{agg.kills}K / {agg.deaths}D · {agg.matches}m",
            details=f"Set absolute totals → {agg.kills}K / {agg.deaths}D",
        )

    async def _adjust_account(
        self,
        interaction: discord.Interaction,
        username: str,
        kills: int,
        deaths: int,
        matches: int | None,
    ) -> None:
        status = await self.bot.db.set_stats(username, kills, deaths, matches)
        player = await self.bot.db.get_player(username)

        verb = "Created" if status == "created" else "Updated"
        embed = build_player_embed(player)
        embed.title = f"🛠️ {verb}: {player.display_name}"

        content = None
        if player.discord_id:
            # Their combined total is what /player and /leaderboard show, so
            # say so rather than let the mod think this was the whole picture.
            accounts = await self.bot.db.players_for_discord(player.discord_id)
            if len(accounts) > 1:
                content = (f"ℹ️ This is one of <@{player.discord_id}>'s "
                           f"{len(accounts)} linked accounts — their combined "
                           f"totals changed too. Use `user:` to set the "
                           f"combined figure directly.")
        await interaction.followup.send(content=content, embed=embed)

        await log_action(
            action="adjust",
            moderator=interaction.user,
            target=f"**{player.display_name}**",
            after=f"{player.kills}K / {player.deaths}D · {player.matches}m",
            details=f"Set absolute totals → {player.kills}K / {player.deaths}D",
        )

    @adjust.error
    async def adjust_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        # Friendly message when a non-moderator tries to use the command.
        if isinstance(error, app_commands.MissingPermissions):
            msg = "🔒 You need the **Manage Server** permission to adjust stats."
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        else:
            raise error


def _after(agg, before) -> str:
    """How the adjusted account reads now."""
    now = next((a for a in agg.accounts if a.roblox_key == before.roblox_key),
               None)
    return f"{now.kills}K/{now.deaths}D" if now else "updated"


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(AdjustCog(bot))
