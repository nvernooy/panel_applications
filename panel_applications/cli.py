"""Command line entry point."""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import __version__
from .config import ConfigError, Settings
from .gmail_client import GmailAuthError, authenticate
from .logging_setup import configure_logging
from .pipeline import format_report, run
from .state import load_state

logger = logging.getLogger(__name__)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="panel-applications",
        description="Fetch PDF attachments from a Gmail inbox and merge them into one file.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable debug logging")
    parser.add_argument("--env-file", type=Path, help="Path to a .env file (default: ./.env)")
    parser.add_argument("--log-file", type=Path, help="Also write logs to this file")

    subparsers = parser.add_subparsers(dest="command")

    fetch = subparsers.add_parser("fetch", help="Fetch, download and merge (default)")
    fetch.add_argument(
        "--since",
        type=_parse_since,
        help="Override the window start: an ISO date/datetime or a duration like 14d, 36h",
    )
    fetch.add_argument(
        "--days",
        type=int,
        help="Shorthand for --since <N>d; also used as the first-run window",
    )
    fetch.add_argument("--output", type=Path, help="Explicit path for the merged PDF")
    fetch.add_argument("--no-merge", action="store_true", help="Download only, skip merging")
    fetch.add_argument(
        "--dry-run",
        action="store_true",
        help="List what would be fetched without downloading or updating state",
    )

    subparsers.add_parser("auth", help="Run the interactive OAuth flow and cache the token")
    subparsers.add_parser("status", help="Show the current configuration and last run")

    return parser.parse_args(argv)


def _parse_since(value: str) -> datetime:
    """Accept `14d`, `36h`, `2026-07-01` or a full ISO 8601 timestamp."""
    text = value.strip()
    units = {"d": "days", "h": "hours", "m": "minutes", "w": "weeks"}
    if len(text) > 1 and text[-1].lower() in units and text[:-1].isdigit():
        return datetime.now(UTC) - timedelta(**{units[text[-1].lower()]: int(text[:-1])})
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"Could not parse {value!r} as a date or duration (try 14d or 2026-07-01)"
        ) from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    configure_logging(verbose=args.verbose, log_file=args.log_file)

    try:
        settings = Settings.from_env(args.env_file)
    except ConfigError as exc:
        logger.error("Configuration error: %s", exc)
        return 2

    command = args.command or "fetch"
    try:
        if command == "auth":
            return _cmd_auth(settings)
        if command == "status":
            return _cmd_status(settings)
        return _cmd_fetch(settings, args)
    except GmailAuthError as exc:
        logger.error("%s", exc)
        return 3
    except KeyboardInterrupt:
        logger.warning("Interrupted")
        return 130
    except Exception:
        logger.exception("Run failed")
        return 1


def _cmd_auth(settings: Settings) -> int:
    settings.ensure_directories()
    authenticate(settings, interactive=True)
    print(f"Credentials stored at {settings.token_file}")
    return 0


def _cmd_status(settings: Settings) -> int:
    state = load_state(settings.state_file)
    last_run = state.last_run.isoformat() if state.last_run else "never"
    print(
        f"Mailbox:      {settings.mailbox}\n"
        f"Interval:     {settings.interval_days} day(s)\n"
        f"Token:        {settings.token_file} "
        f"({'present' if settings.token_file.exists() else 'missing'})\n"
        f"State file:   {settings.state_file}\n"
        f"Last run:     {last_run}\n"
        f"Tracked IDs:  {len(state.processed_ids)}\n"
        f"Downloads:    {settings.download_dir}\n"
        f"Output:       {settings.output_dir}"
    )
    return 0


def _cmd_fetch(settings: Settings, args: argparse.Namespace) -> int:
    since = args.since
    if since is None and args.days:
        since = datetime.now(UTC) - timedelta(days=args.days)

    report = run(
        settings,
        since_override=since,
        dry_run=args.dry_run,
        merge=not args.no_merge,
        output=args.output,
    )
    print(format_report(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
