from datetime import UTC, datetime, timedelta

from panel_applications.state import MAX_TRACKED_IDS, RunState, load_state, resolve_since, save_state


def test_state_roundtrip(tmp_path):
    path = tmp_path / "state.json"
    run_at = datetime(2026, 7, 1, 8, 0, tzinfo=UTC)
    state = RunState()
    state.record(["a", "b"], run_at)
    save_state(path, state)

    loaded = load_state(path)
    assert loaded.last_run == run_at
    assert loaded.processed_ids == ["a", "b"]


def test_record_deduplicates_within_the_tracked_window():
    state = RunState()
    state.record(["a", "b"], datetime.now(UTC))
    state.record(["b", "c"], datetime.now(UTC))

    assert state.processed_ids == ["a", "b", "c"]


def test_record_caps_the_tracked_id_list():
    state = RunState()
    state.record([f"id-{i}" for i in range(MAX_TRACKED_IDS + 10)], datetime.now(UTC))

    # Oldest IDs are evicted; the `since` timestamp remains the primary guard.
    assert len(state.processed_ids) == MAX_TRACKED_IDS
    assert state.processed_ids[-1] == f"id-{MAX_TRACKED_IDS + 9}"
    assert "id-0" not in state.processed


def test_corrupt_state_file_starts_fresh(tmp_path):
    path = tmp_path / "state.json"
    path.write_text("{not json", encoding="utf-8")

    state = load_state(path)
    assert state.last_run is None
    assert state.processed_ids == []


def test_resolve_since_prefers_override_then_last_run_then_interval():
    override = datetime(2026, 6, 1, tzinfo=UTC)
    last_run = datetime(2026, 7, 1, tzinfo=UTC)

    assert resolve_since(RunState(last_run=last_run), 7, override) == override
    assert resolve_since(RunState(last_run=last_run), 7) == last_run

    fallback = resolve_since(RunState(), 7)
    assert abs(fallback - (datetime.now(UTC) - timedelta(days=7))) < timedelta(seconds=5)
