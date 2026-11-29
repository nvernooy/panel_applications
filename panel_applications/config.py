"""Runtime configuration, loaded from environment variables (optionally a .env file)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# Read-only is enough: run state is tracked locally, we never mutate the mailbox.
GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]

# "form" as a whole word, so "information" or "platform" don't match.
DEFAULT_ATTACHMENT_PATTERN = r"panel|(?<![a-z])forms?(?![a-z])"

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _path(env_key: str, default: str) -> Path:
    return Path(os.getenv(env_key, default)).expanduser()


def _int(env_key: str, default: int) -> int:
    raw = os.getenv(env_key)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{env_key} must be an integer, got {raw!r}") from exc


class ConfigError(Exception):
    """Raised when the environment is missing or holds invalid configuration."""


@dataclass(frozen=True)
class Settings:
    """Everything the pipeline needs to know about where things live."""

    mailbox: str
    """Recipient address to filter on, e.g. panel@cibra.co.za."""

    extra_query: str
    """Free-form Gmail search terms appended to the generated query."""

    interval_days: int
    """Look-back window used when there is no previous run recorded."""

    credentials_file: Path
    """OAuth client secrets downloaded from the Google Cloud console."""

    token_file: Path
    """Cached user credentials, written after the first interactive auth."""

    state_file: Path
    """Last-run timestamp and processed message IDs."""

    download_dir: Path
    """Where individual PDF attachments are written."""

    output_dir: Path
    """Where merged PDFs are written."""

    max_messages: int
    """Safety cap on how many messages a single run will process."""

    attachment_pattern: str
    """Case-insensitive regex a PDF filename must match to be downloaded."""

    @classmethod
    def from_env(cls, env_file: Path | None = None) -> Settings:
        load_dotenv(env_file or PROJECT_ROOT / ".env")

        data_dir = _path("DATA_DIR", str(PROJECT_ROOT / "data"))
        settings = cls(
            mailbox=os.getenv("MAILBOX", "panel@cibra.co.za"),
            extra_query=os.getenv("GMAIL_EXTRA_QUERY", ""),
            interval_days=_int("INTERVAL_DAYS", 7),
            credentials_file=_path("CREDENTIALS_FILE", str(PROJECT_ROOT / "credentials.json")),
            token_file=_path("TOKEN_FILE", str(data_dir / "token.json")),
            state_file=_path("STATE_FILE", str(data_dir / "state.json")),
            download_dir=_path("DOWNLOAD_DIR", str(data_dir / "attachments")),
            output_dir=_path("OUTPUT_DIR", str(data_dir / "merged")),
            max_messages=_int("MAX_MESSAGES", 500),
            attachment_pattern=os.getenv("ATTACHMENT_PATTERN", DEFAULT_ATTACHMENT_PATTERN),
        )
        settings.validate()
        return settings

    def validate(self) -> None:
        if not self.mailbox:
            raise ConfigError("MAILBOX must be set")
        if self.interval_days < 1:
            raise ConfigError("INTERVAL_DAYS must be >= 1")
        if self.max_messages < 1:
            raise ConfigError("MAX_MESSAGES must be >= 1")
        try:
            re.compile(self.attachment_pattern)
        except re.error as exc:
            raise ConfigError(f"ATTACHMENT_PATTERN is not a valid regex: {exc}") from exc

    def ensure_directories(self) -> None:
        for directory in (
            self.token_file.parent,
            self.state_file.parent,
            self.download_dir,
            self.output_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
