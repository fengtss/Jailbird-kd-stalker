"""
Shared visual theme for every embed the bot sends.

Consistent colors and helpers keep the bot looking intentional instead of
a mix of random blurple/green/gold choices.
"""

from __future__ import annotations

import discord

# Brand palette
GOLD = 0xF1C40F
GREEN = 0x57F287
RED = 0xED4245
ORANGE = 0xE67E22
BLURPLE = 0x5865F2
DARK = 0x2B2D31
GREY = 0x95A5A6
YELLOW = 0xFEE75C

BRAND_NAME = "Jailbird KD Stalker"


def footer(text: str | None = None) -> str:
    if text:
        return f"{BRAND_NAME}  •  {text}"
    return BRAND_NAME


def stamp(embed: discord.Embed, *, text: str | None = None) -> discord.Embed:
    """Apply standard footer + timestamp."""
    embed.set_footer(text=footer(text))
    embed.timestamp = discord.utils.utcnow()
    return embed
