"""Orchestrates a single run: search -> download -> merge -> persist state."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from .attachments import SavedAttachment, download_pdf_attachments
from .config import Settings
from .gmail_client import (
    EmailMessage,
    authenticate,
    build_query,
    build_service,
    fetch_messages,
    search_message_ids,
)
from .merger import MergeResult, merge_pdfs, output_filename
from .state import load_state, resolve_since, save_state

logger = logging.getLogger(__name__)


@dataclass
class RunReport:
    """Summary of what a run did, for logging and the CLI exit path."""

    since: datetime
    until: datetime
    messages_matched: int = 0
    messages_processed: int = 0
    attachments: list[SavedAttachment] = field(default_factory=list)
    merge: MergeResult | None = None
    dry_run: bool = False

    @property
    def attachment_count(self) -> int:
        return len(self.attachments)


def run(
    settings: Settings,
    *,
    since_override: datetime | None = None,
    dry_run: bool = False,
    merge: bool = True,
    output: Path | None = None,
    interactive_auth: bool = False,
) -> RunReport:
    settings.ensure_directories()

    state = load_state(settings.state_file)
    started_at = datetime.now(UTC)
    since = resolve_since(state, settings.interval_days, since_override)
    report = RunReport(since=since, until=started_at, dry_run=dry_run)
    logger.info("Fetching mail to %s received since %s", settings.mailbox, since.isoformat())

    service = build_service(authenticate(settings, interactive=interactive_auth))
    query = build_query(settings.mailbox, since, settings.extra_query)
    message_ids = search_message_ids(service, query, settings.max_messages)
    report.messages_matched = len(message_ids)

    # A manual window is a one-off: it neither skips nor records processed messages.
    already_seen = set() if since_override else state.processed
    new_ids = [message_id for message_id in message_ids if message_id not in already_seen]
    if len(new_ids) != len(message_ids):
        logger.info("Ignoring %d already-processed message(s)", len(message_ids) - len(new_ids))

    handled_ids: list[str] = []
    for message in fetch_messages(service, new_ids):
        if not _in_window(message, since):
            logger.debug("Message %s predates the window, skipping", message.id)
            continue

        report.messages_processed += 1
        if dry_run:
            logger.info("[dry-run] would download attachments from %s", message.label)
            handled_ids.append(message.id)
            continue

        report.attachments.extend(
            download_pdf_attachments(
                service, message, settings.download_dir, settings.attachment_pattern
            )
        )
        handled_ids.append(message.id)

    if dry_run:
        logger.info(
            "[dry-run] %d message(s) in window, state left unchanged", report.messages_processed
        )
        return report

    if merge:
        target = output or settings.output_dir / output_filename(since, started_at)
        report.merge = merge_pdfs(report.attachments, target)

    if since_override:
        logger.info("Manual --since window, state left unchanged")
        return report

    state.record(handled_ids, started_at)
    save_state(settings.state_file, state)
    return report


def _in_window(message: EmailMessage, since: datetime) -> bool:
    """Gmail's `after:` is date-granular, so enforce the exact cutoff here."""
    return message.received_at >= since


def format_report(report: RunReport) -> str:
    lines = [
        f"Window:     {report.since:%Y-%m-%d %H:%M} -> {report.until:%Y-%m-%d %H:%M} UTC",
        f"Messages:   {report.messages_processed} processed of {report.messages_matched} matched",
        f"PDFs:       {report.attachment_count} downloaded",
    ]
    if report.dry_run:
        lines.append("Dry run:    no files written, state unchanged")
    elif report.merge and report.merge.output_path:
        lines.append(
            f"Merged:     {report.merge.merged_count} file(s), "
            f"{report.merge.page_count} pages -> {report.merge.output_path}"
        )
        if report.merge.skipped:
            lines.append(f"Skipped:    {len(report.merge.skipped)} unreadable file(s)")
        if report.merge.duplicates:
            lines.append(f"Duplicates: {len(report.merge.duplicates)} identical file(s) dropped")
    elif report.merge:
        lines.append("Merged:     nothing to merge")
    return "\n".join(lines)
