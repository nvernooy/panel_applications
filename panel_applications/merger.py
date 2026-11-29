"""Stitch the downloaded PDFs into a single document with per-source bookmarks."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError

from .attachments import SavedAttachment

logger = logging.getLogger(__name__)


@dataclass
class MergeResult:
    """Outcome of a merge run."""

    output_path: Path | None
    merged: list[Path] = field(default_factory=list)
    skipped: list[tuple[Path, str]] = field(default_factory=list)
    duplicates: list[tuple[Path, Path]] = field(default_factory=list)
    page_count: int = 0

    @property
    def merged_count(self) -> int:
        return len(self.merged)


def output_filename(since: datetime, until: datetime) -> str:
    return f"panel_applications_{since:%Y%m%d}_{until:%Y%m%d}.pdf"


def merge_pdfs(
    attachments: list[SavedAttachment],
    output_path: Path,
    *,
    add_bookmarks: bool = True,
) -> MergeResult:
    """Append every attachment to one PDF, ordered oldest message first.

    Unreadable or encrypted files are skipped rather than failing the whole run.
    """
    result = MergeResult(output_path=None)
    if not attachments:
        logger.info("Nothing to merge")
        return result

    ordered = sorted(attachments, key=lambda item: (item.message.received_at, item.path.name))
    writer = PdfWriter()
    seen: dict[str, Path] = {}

    for attachment in ordered:
        digest = hashlib.sha256(attachment.path.read_bytes()).hexdigest()
        if digest in seen:
            logger.info("Skipping %s: identical to %s", attachment.path, seen[digest])
            result.duplicates.append((attachment.path, seen[digest]))
            continue

        try:
            reader = PdfReader(attachment.path)
            if reader.is_encrypted:
                # Empty password covers the common "owner password only" case.
                if reader.decrypt("") == 0:
                    raise PdfReadError("encrypted and password protected")
            pages_before = len(writer.pages)
            writer.append(reader)
        except (PdfReadError, OSError, ValueError) as exc:
            logger.warning("Skipping %s: %s", attachment.path, exc)
            result.skipped.append((attachment.path, str(exc)))
            continue

        if add_bookmarks and len(writer.pages) > pages_before:
            writer.add_outline_item(
                f"{attachment.message.label} - {attachment.original_filename}",
                pages_before,
            )
        seen[digest] = attachment.path
        result.merged.append(attachment.path)

    if not result.merged:
        logger.warning("Every attachment failed to merge")
        return result

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("wb") as handle:
        writer.write(handle)
    result.page_count = len(writer.pages)
    writer.close()

    result.output_path = output_path
    logger.info(
        "Merged %d file(s) into %s (%d pages, %d skipped, %d duplicate)",
        result.merged_count,
        output_path,
        result.page_count,
        len(result.skipped),
        len(result.duplicates),
    )
    return result


def timestamped_name(prefix: str = "panel_applications") -> str:
    return f"{prefix}_{datetime.now(UTC):%Y%m%dT%H%M%SZ}.pdf"
