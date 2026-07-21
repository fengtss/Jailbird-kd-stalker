"""
Safe self-update from git.

Flow:
1. Confirm the bot folder is a git checkout
2. Snapshot the database
3. git fetch + git pull --ff-only
4. Caller restarts the process

Never force-pushes, never resets hard, never touches uncommitted work
beyond reporting it.
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
from dataclasses import dataclass
from pathlib import Path

import config

log = logging.getLogger(__name__)

ROOT = config.BASE_DIR


@dataclass
class UpdateResult:
    ok: bool
    message: str
    changed: bool = False
    backup_ok: bool = False


def _run(args: list[str], timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def is_git_repo() -> bool:
    return (ROOT / ".git").is_dir()


async def run_update(*, do_backup) -> UpdateResult:
    """
    Perform a safe update.

    ``do_backup`` is an async callable that returns True on success.
    """
    if not is_git_repo():
        return UpdateResult(
            ok=False,
            message=(
                "This bot folder is not a git repository.\n"
                "Clone the project with git to enable `/host update`."
            ),
        )

    # Refuse to pull if there are local uncommitted changes
    status = await asyncio.to_thread(_run, ["git", "status", "--porcelain"])
    if status.returncode != 0:
        return UpdateResult(
            ok=False,
            message=f"Could not read git status:\n```\n{status.stderr.strip() or status.stdout.strip()}\n```",
        )
    if status.stdout.strip():
        return UpdateResult(
            ok=False,
            message=(
                "Local files have uncommitted changes — update aborted for safety.\n"
                "Commit or stash them first, then try again."
            ),
        )

    # Backup first
    backup_ok = False
    try:
        backup_ok = bool(await do_backup())
    except Exception:
        log.exception("Backup during update failed")
        backup_ok = False

    if not backup_ok:
        # Still allow update, but warn
        log.warning("Proceeding with update without a successful backup.")

    # Fetch + fast-forward only (never overwrites local commits)
    fetch = await asyncio.to_thread(_run, ["git", "fetch", "--all", "--prune"])
    if fetch.returncode != 0:
        return UpdateResult(
            ok=False,
            backup_ok=backup_ok,
            message=f"git fetch failed:\n```\n{fetch.stderr.strip() or fetch.stdout.strip()}\n```",
        )

    # Detect whether we're already up to date
    head = await asyncio.to_thread(_run, ["git", "rev-parse", "HEAD"])
    upstream = await asyncio.to_thread(
        _run, ["git", "rev-parse", "@{u}"]
    )
    if (
        head.returncode == 0
        and upstream.returncode == 0
        and head.stdout.strip() == upstream.stdout.strip()
    ):
        return UpdateResult(
            ok=True,
            changed=False,
            backup_ok=backup_ok,
            message="Already up to date — no changes to pull.",
        )

    pull = await asyncio.to_thread(_run, ["git", "pull", "--ff-only"])
    if pull.returncode != 0:
        return UpdateResult(
            ok=False,
            backup_ok=backup_ok,
            message=(
                "git pull --ff-only failed (local branch may have diverged):\n"
                f"```\n{pull.stderr.strip() or pull.stdout.strip()}\n```"
            ),
        )

    summary = (pull.stdout or pull.stderr or "Updated.").strip()
    return UpdateResult(
        ok=True,
        changed=True,
        backup_ok=backup_ok,
        message=f"Update applied:\n```\n{summary[:1500]}\n```",
    )
