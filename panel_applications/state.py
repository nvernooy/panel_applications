"""Persisted run state so each run only picks up mail newer than the previous one."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

logger = logging.getLogger(__name__)

# Keeps the state file bounded; well above a week's worth of applications.
MAX_TRACKED_IDS = 5000


@dataclass
class RunState:
    """Last successful run plus the message IDs already handled."""

    last_run: datetime | None = None
    processed_ids: list[str] = field(default_factory=list)

    @property
    def processed(self) -> set[str]:
        return set(self.processed_ids)

    def record(self, message_ids: list[str], run_at: datetime) -> None:
        known = self.processed
        for message_id in message_ids:
            if message_id not in known:
                self.processed_ids.append(message_id)
                known.add(message_id)
        # Oldest entries fall off first.
        self.processed_ids = self.processed_ids[-MAX_TRACKED_IDS:]
        self.last_run = run_at


def load_state(path: Path) -> RunState:
    if not path.exists():
        logger.info("No state file at %s, treating this as a first run", path)
        return RunState()

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.warning("State file %s is unreadable, starting fresh", path, exc_info=True)
        return RunState()

    last_run_raw = raw.get("last_run")
    last_run = None
    if last_run_raw:
        try:
            last_run = datetime.fromisoformat(last_run_raw).astimezone(UTC)
        except ValueError:
            logger.warning("Ignoring invalid last_run %r in %s", last_run_raw, path)

    processed = [str(item) for item in raw.get("processed_ids", [])]
    return RunState(last_run=last_run, processed_ids=processed)


def save_state(path: Path, state: RunState) -> None:
    """Write atomically so an interrupted run cannot corrupt the state file."""
    payload = {
        "last_run": state.last_run.isoformat() if state.last_run else None,
        "processed_ids": state.processed_ids,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp_path.replace(path)
    logger.debug("Wrote state to %s", path)


def resolve_since(state: RunState, interval_days: int, override: datetime | None = None) -> datetime:
    """Determine the start of the fetch window."""
    if override is not None:
        return override.astimezone(UTC)
    if state.last_run is not None:
        return state.last_run
    return datetime.now(UTC) - timedelta(days=interval_days)
