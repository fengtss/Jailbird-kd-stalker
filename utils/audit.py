"""
Staff audit log via Discord webhook.

When WEBHOOK_URL is set, every moderator action is posted as a clean embed
so the team can see who changed what (and by how much). Silent if the
webhook is missing or fails — never blocks the actual command.
"""

from __future__ import annotations

import logging
from typing import Any

import aiohttp
import discord

import config

log = logging.getLogger(__name__)

# Colours that make the action type obvious at a glance in the log channel.
_COLOURS = {
    "add":     discord.Color.green(),
    "remove":  discord.Color.red(),
    "adjust":  discord.Color.blue(),
    "rename":  discord.Color.purple(),
    "link":    discord.Color.blurple(),
    "unlink":  discord.Color.dark_grey(),
    "force":   discord.Color.orange(),
    "undo":    discord.Color.dark_orange(),
    "host_restart": discord.Color.gold(),
    "host_stop": discord.Color.red(),
    "host_maintenance": discord.Color.gold(),
    "host_online": discord.Color.green(),
}


async def log_action(
    *,
    action: str,
    moderator: discord.abc.User,
    target: str,
    details: str | None = None,
    changes: dict[str, Any] | None = None,
    before: str | None = None,
    after: str | None = None,
) -> None:
    """Post a staff audit embed to the configured webhook.

    Parameters
    ----------
    action:
        Short key used for colour + title (add / remove / adjust / rename …).
    moderator:
        Who ran the command.
    target:
        Who or what was affected (mention, username, submission id, etc.).
    details:
        Extra free-text line (optional).
    changes:
        Dict of numeric deltas, e.g. {"kills": +5, "deaths": -2, "matches": 1}.
    before / after:
        Human-readable totals before and after the change.
    """
    if not config.WEBHOOK_URL:
        return

    colour = _COLOURS.get(action, discord.Color.light_grey())
    title = {
        "add":    "➕ Stats Added",
        "remove": "➖ Stats Removed",
        "adjust": "🛠️ Stats Adjusted",
        "rename": "✏️ Player Renamed",
        "link":   "🔗 Account Linked",
        "unlink": "🔓 Account Unlinked",
        "force":  "⚠️ Force Recorded",
        "undo":   "↩️ Submission Undone",
        "host_restart": "♻️ Bot Restart",
        "host_stop": "🛑 Bot Stop",
        "host_maintenance": "🟡 Maintenance On",
        "host_online": "🟢 Maintenance Off",
    }.get(action, f"📋 {action.title()}")

    embed = discord.Embed(title=title, color=colour)
    embed.add_field(name="Moderator", value=f"{moderator.mention} (`{moderator}`)", inline=True)
    embed.add_field(name="Target", value=target, inline=True)

    if changes:
        parts = []
        for key, val in changes.items():
            if val == 0:
                continue
            sign = "+" if isinstance(val, (int, float)) and val > 0 else ""
            parts.append(f"**{sign}{val}** {key}")
        if parts:
            embed.add_field(name="Changes", value=" · ".join(parts), inline=False)

    if before or after:
        embed.add_field(
            name="Totals",
            value=f"{before or '?'}  →  {after or '?'}",
            inline=False,
        )

    if details:
        embed.add_field(name="Details", value=details, inline=False)

    embed.set_footer(text=f"User ID: {moderator.id}")
    embed.timestamp = discord.utils.utcnow()

    try:
        async with aiohttp.ClientSession() as session:
            webhook = discord.Webhook.from_url(config.WEBHOOK_URL, session=session)
            await webhook.send(embed=embed, username="Jailbird Audit Log")
    except Exception:
        # Never let a logging failure break the actual command.
        log.exception("Failed to send audit webhook")
