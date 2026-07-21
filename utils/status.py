"""
Live bot status panel.

Maintains a single webhook message that shows Online, Offline, or Maintenance.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import aiohttp
import discord

import config

if TYPE_CHECKING:
    from discord.client import Client

log = logging.getLogger(__name__)

StatusKind = Literal["online", "offline", "maintenance"]

_STATE_FILE: Path = config.DATABASE_PATH.parent / "status_msg.json"
_MODE_FILE: Path = config.DATABASE_PATH.parent / "status_mode.json"
_started_at: datetime | None = None


def mark_started() -> None:
    global _started_at
    _started_at = datetime.now(timezone.utc)


def get_mode() -> StatusKind:
    try:
        data = json.loads(_MODE_FILE.read_text(encoding="utf-8"))
        mode = data.get("mode", "online")
        if mode in ("online", "offline", "maintenance"):
            return mode  # type: ignore[return-value]
    except Exception:
        pass
    return "online"


def set_mode(mode: StatusKind) -> None:
    try:
        _MODE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _MODE_FILE.write_text(
            json.dumps({"mode": mode}, indent=2),
            encoding="utf-8",
        )
    except Exception:
        log.exception("Could not save status mode")


def _load_msg_id() -> int | None:
    try:
        data = json.loads(_STATE_FILE.read_text(encoding="utf-8"))
        return int(data["message_id"])
    except Exception:
        return None


def _save_msg_id(message_id: int) -> None:
    try:
        _STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _STATE_FILE.write_text(
            json.dumps({"message_id": message_id}, indent=2),
            encoding="utf-8",
        )
    except Exception:
        log.exception("Could not persist status message ID")


def _format_uptime() -> str:
    if _started_at is None:
        return "—"
    seconds = int((datetime.now(timezone.utc) - _started_at).total_seconds())
    if seconds < 0:
        return "—"
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours >= 24:
        days, hours = divmod(hours, 24)
        return f"{days}d {hours}h {minutes}m"
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def build_status_embed(*, mode: StatusKind) -> discord.Embed:
    now = datetime.now(timezone.utc)
    heartbeat = f"<t:{int(now.timestamp())}:R>"

    if mode == "online":
        embed = discord.Embed(
            title="🟢  Online",
            description="```\n  Jailbird KD Stalker is operational\n```",
            color=0x57F287,
        )
        embed.add_field(name="Status", value="```Online```", inline=True)
        embed.add_field(name="Uptime", value=f"```{_format_uptime()}```", inline=True)
        embed.add_field(name="Heartbeat", value=heartbeat, inline=True)

    elif mode == "maintenance":
        embed = discord.Embed(
            title="🟡  Under Maintenance",
            description=(
                "```\n"
                "  Jailbird KD Stalker is being updated\n"
                "```\n"
                "Commands and OCR may be unavailable until this is cleared."
            ),
            color=0xFEE75C,
        )
        embed.add_field(name="Status", value="```Maintenance```", inline=True)
        embed.add_field(name="Heartbeat", value=heartbeat, inline=True)

    else:  # offline
        embed = discord.Embed(
            title="🔴  Offline",
            description="```\n  Jailbird KD Stalker is offline\n```",
            color=0xED4245,
        )
        embed.add_field(name="Status", value="```Offline```", inline=True)
        embed.add_field(name="Last seen", value=heartbeat, inline=True)

    embed.set_footer(text="Status Panel  •  Auto-updates while running")
    embed.timestamp = now
    return embed


async def update_status(
    *,
    mode: StatusKind | None = None,
    online: bool | None = None,
    bot: Client | None = None,
) -> None:
    """
    Create or edit the status panel.

    Prefer ``mode=``. The older ``online=True/False`` is still accepted
    for backwards compatibility.
    """
    if not config.STATUS_WEBHOOK_URL:
        return

    if mode is None:
        if online is True:
            mode = "online"
        elif online is False:
            mode = "offline"
        else:
            mode = get_mode()

    # Persist mode so periodic refreshes keep the right state
    if mode in ("online", "maintenance"):
        set_mode(mode)
    elif mode == "offline":
        set_mode("offline")

    embed = build_status_embed(mode=mode)
    avatar = bot.user.display_avatar.url if bot and bot.user else None

    try:
        async with aiohttp.ClientSession() as session:
            webhook = discord.Webhook.from_url(
                config.STATUS_WEBHOOK_URL, session=session
            )

            msg_id = _load_msg_id()
            if msg_id is not None:
                try:
                    await webhook.edit_message(msg_id, embed=embed)
                    return
                except discord.NotFound:
                    pass
                except Exception:
                    log.exception("Status panel edit failed")

            msg = await webhook.send(
                embed=embed,
                username="Jailbird Status",
                avatar_url=avatar,
                wait=True,
            )
            _save_msg_id(msg.id)
    except Exception:
        log.exception("Status panel update failed")
