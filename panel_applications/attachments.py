"""Walk Gmail MIME payloads, pull out PDF attachments and write them to disk."""

from __future__ import annotations

import base64
import binascii
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from .gmail_client import EmailMessage, download_attachment

logger = logging.getLogger(__name__)

PDF_MIME_TYPES = {"application/pdf", "application/x-pdf", "application/acrobat"}
PDF_MAGIC = b"%PDF-"
UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9._-]+")
MAX_FILENAME_LENGTH = 120


@dataclass(frozen=True)
class SavedAttachment:
    """A PDF attachment that was written to disk."""

    path: Path
    original_filename: str
    message: EmailMessage
    size_bytes: int


def iter_parts(payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Depth-first walk over a message payload, including nested multiparts."""
    yield payload
    for part in payload.get("parts", []) or []:
        yield from iter_parts(part)


def is_pdf_part(part: dict[str, Any]) -> bool:
    filename = part.get("filename") or ""
    if not filename:
        return False
    mime_type = (part.get("mimeType") or "").lower()
    return mime_type in PDF_MIME_TYPES or filename.lower().endswith(".pdf")


def safe_filename(name: str, fallback: str = "attachment.pdf") -> str:
    """Strip directory components and anything awkward for a filesystem."""
    cleaned = UNSAFE_CHARS.sub("_", Path(name).name).strip("._")
    if not cleaned:
        cleaned = fallback
    if not cleaned.lower().endswith(".pdf"):
        cleaned = f"{cleaned}.pdf"
    stem, suffix = cleaned[: -len(".pdf")], ".pdf"
    return f"{stem[:MAX_FILENAME_LENGTH]}{suffix}"


def unique_path(directory: Path, filename: str) -> Path:
    """Append a counter when a file of the same name already exists."""
    candidate = directory / filename
    if not candidate.exists():
        return candidate
    stem, suffix = candidate.stem, candidate.suffix
    for counter in range(1, 1000):
        candidate = directory / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
    raise RuntimeError(f"Could not find a free filename for {filename} in {directory}")


def download_pdf_attachments(
    service, message: EmailMessage, download_dir: Path
) -> list[SavedAttachment]:
    """Save every PDF attachment on a message into a per-message subdirectory."""
    parts = [part for part in iter_parts(message.payload) if is_pdf_part(part)]
    if not parts:
        logger.debug("Message %s has no PDF attachments", message.id)
        return []

    target_dir = download_dir / f"{message.received_at:%Y%m%d}_{message.id}"
    target_dir.mkdir(parents=True, exist_ok=True)

    saved: list[SavedAttachment] = []
    for part in parts:
        body = part.get("body", {})
        data = body.get("data")
        if not data and body.get("attachmentId"):
            data = download_attachment(service, message.id, body["attachmentId"])
        if not data:
            logger.warning("Attachment %r on %s has no data", part.get("filename"), message.id)
            continue

        try:
            content = base64.urlsafe_b64decode(data)
        except (binascii.Error, ValueError):
            logger.warning(
                "Could not decode %r on %s", part.get("filename"), message.id, exc_info=True
            )
            continue

        if not content.startswith(PDF_MAGIC):
            logger.warning(
                "Skipping %r on %s: not a PDF despite its name/type",
                part.get("filename"),
                message.id,
            )
            continue

        path = unique_path(target_dir, safe_filename(part.get("filename", "")))
        path.write_bytes(content)
        logger.info("Saved %s (%d bytes)", path, len(content))
        saved.append(
            SavedAttachment(
                path=path,
                original_filename=part.get("filename", path.name),
                message=message,
                size_bytes=len(content),
            )
        )

    return saved
