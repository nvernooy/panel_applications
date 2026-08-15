"""Thin wrapper over the Gmail API: authentication, search and message retrieval."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from .config import GMAIL_SCOPES, Settings

logger = logging.getLogger(__name__)

PAGE_SIZE = 100


class GmailAuthError(Exception):
    """Raised when credentials are missing or cannot be refreshed."""


@dataclass(frozen=True)
class EmailMessage:
    """A single Gmail message with the parts we care about."""

    id: str
    thread_id: str
    subject: str
    sender: str
    received_at: datetime
    payload: dict[str, Any]

    @property
    def label(self) -> str:
        """Human-readable identifier used in logs and PDF bookmarks."""
        return f"{self.received_at:%Y-%m-%d} - {self.sender} - {self.subject}"


def authenticate(settings: Settings, *, interactive: bool = False) -> Credentials:
    """Load cached credentials, refreshing or running the OAuth flow when needed."""
    creds: Credentials | None = None
    if settings.token_file.exists():
        creds = Credentials.from_authorized_user_file(str(settings.token_file), GMAIL_SCOPES)

    if creds and creds.valid:
        return creds

    if creds and creds.expired and creds.refresh_token:
        logger.info("Refreshing expired Gmail credentials")
        creds.refresh(Request())
        _write_token(settings.token_file, creds)
        return creds

    if not interactive:
        raise GmailAuthError(
            f"No usable credentials at {settings.token_file}. "
            "Run `python -m panel_applications auth` once to authorise."
        )

    if not settings.credentials_file.exists():
        raise GmailAuthError(
            f"OAuth client secrets not found at {settings.credentials_file}. "
            "Download them from the Google Cloud console first."
        )

    logger.info("Starting interactive OAuth flow")
    flow = InstalledAppFlow.from_client_secrets_file(str(settings.credentials_file), GMAIL_SCOPES)
    creds = flow.run_local_server(port=0)
    _write_token(settings.token_file, creds)
    return creds


def _write_token(path: Path, creds: Credentials) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(creds.to_json(), encoding="utf-8")
    path.chmod(0o600)
    logger.debug("Stored credentials at %s", path)


def build_service(creds: Credentials):
    """Create the Gmail API client. cache_discovery is off to avoid noisy warnings."""
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def build_query(mailbox: str, since: datetime, extra: str = "") -> str:
    """Compose the Gmail search query for the fetch window.

    `after:` is only date-accurate in Gmail, so the window is widened by a day and
    messages are filtered precisely on internalDate afterwards.
    """
    after_epoch = int(since.timestamp()) - 86400
    terms = [
        f"to:{mailbox}",
        "has:attachment",
        "filename:pdf",
        f"after:{after_epoch}",
    ]
    if extra:
        terms.append(extra)
    return " ".join(terms)


def search_message_ids(service, query: str, max_messages: int) -> list[str]:
    """Page through search results up to max_messages."""
    message_ids: list[str] = []
    page_token: str | None = None

    while len(message_ids) < max_messages:
        request = service.users().messages().list(
            userId="me",
            q=query,
            maxResults=min(PAGE_SIZE, max_messages - len(message_ids)),
            pageToken=page_token,
        )
        response = _execute(request)
        message_ids.extend(item["id"] for item in response.get("messages", []))
        page_token = response.get("nextPageToken")
        if not page_token:
            break

    logger.info("Search matched %d message(s) for query: %s", len(message_ids), query)
    return message_ids


def fetch_messages(service, message_ids: list[str]) -> Iterator[EmailMessage]:
    """Fetch full messages one at a time, skipping any that fail."""
    for message_id in message_ids:
        request = service.users().messages().get(userId="me", id=message_id, format="full")
        try:
            raw = _execute(request)
        except HttpError:
            logger.warning("Could not fetch message %s, skipping", message_id, exc_info=True)
            continue
        yield _to_email_message(raw)


def download_attachment(service, message_id: str, attachment_id: str) -> str:
    """Return the base64url-encoded body of an attachment."""
    request = service.users().messages().attachments().get(
        userId="me", messageId=message_id, id=attachment_id
    )
    return _execute(request)["data"]


def _to_email_message(raw: dict[str, Any]) -> EmailMessage:
    headers = {
        header["name"].lower(): header["value"]
        for header in raw.get("payload", {}).get("headers", [])
    }
    received_at = datetime.fromtimestamp(int(raw.get("internalDate", 0)) / 1000, tz=UTC)
    return EmailMessage(
        id=raw["id"],
        thread_id=raw.get("threadId", ""),
        subject=headers.get("subject", "(no subject)").strip(),
        sender=headers.get("from", "(unknown sender)").strip(),
        received_at=received_at,
        payload=raw.get("payload", {}),
    )


def _execute(request) -> dict[str, Any]:
    """Execute an API request with the client library's built-in retry/backoff."""
    return request.execute(num_retries=3)
