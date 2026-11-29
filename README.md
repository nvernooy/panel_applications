# panel_applications

Fetches mail sent to `panel@cibra.co.za` from Gmail, downloads the PDF attachments received
since the previous run, and stitches them into a single bookmarked PDF.

Designed to run unattended on a schedule (weekly by default). Each run records its own
timestamp, so the next run only picks up what arrived in between.

## How it works

```
cli.py ──> pipeline.run()
              ├─ state.load_state()        read last_run + processed message IDs
              ├─ gmail_client.authenticate / build_query / search_message_ids
              ├─ attachments.download_pdf_attachments()   per message
              ├─ merger.merge_pdfs()                      one output PDF
              └─ state.save_state()        only after a successful run
```

## Modules

| Module | Responsibility |
| --- | --- |
| `cli.py` | Argument parsing and the `fetch` / `auth` / `status` subcommands. |
| `config.py` | `Settings` dataclass loaded from environment or `.env`; paths and OAuth scope. |
| `state.py` | Reads/writes `state.json` (last run + processed message IDs), resolves the fetch window. Atomic writes. |
| `gmail_client.py` | OAuth handling, Gmail search query construction, message and attachment retrieval. |
| `attachments.py` | Walks MIME parts, identifies PDFs, sanitises filenames, writes them to disk. |
| `merger.py` | Merges the downloaded PDFs with `pypdf`, one outline bookmark per source file. |
| `pipeline.py` | Orchestrates a run and produces the summary report. |
| `logging_setup.py` | Console and optional file logging. |

## Setup

### 1. Google Cloud / Gmail API

1. Create (or pick) a project in the [Google Cloud console](https://console.cloud.google.com/).
2. Enable the **Gmail API**.
3. Configure the OAuth consent screen (External is fine; add the panel mailbox account as a
   test user if the app stays unpublished).
4. Create an **OAuth client ID** of type **Desktop app**, download the JSON and save it as
   `credentials.json` in the project root.

The app requests `gmail.readonly` only — it never modifies the mailbox.

> If the mailbox is a Google Workspace group alias rather than a real account, authorise with
> the account that actually receives the mail; the `to:` filter still matches the alias.

### 2. Environment

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env    # optional, defaults work out of the box
```

### 3. One-time authorisation

```bash
python -m panel_applications auth
```

This opens a browser and writes `data/token.json`. It is refreshed automatically on
subsequent runs, so the scheduled job never needs a browser.

On a headless host, run `auth` locally and copy `data/token.json` across, or forward the
callback port over SSH (`ssh -L 8080:localhost:8080 host`).

## Usage

```bash
# Normal run: everything since the last run (7 days on a first run)
python -m panel_applications fetch

# See what would happen without downloading or touching state
python -m panel_applications fetch --dry-run

# Explicit window: ignores and doesn't update state, so it's safe to repeat
python -m panel_applications fetch --since 30d
python -m panel_applications fetch --since 2026-07-01

# Download only, no merge
python -m panel_applications fetch --no-merge

# Specific output file
python -m panel_applications fetch --output ~/panel/june.pdf

# Current config and last run
python -m panel_applications status
```

`fetch` is the default subcommand, so bare `python -m panel_applications` also works.

Output:

```
Window:     2026-07-26 09:59 -> 2026-08-02 09:59 UTC
Messages:   12 processed of 12 matched
PDFs:       18 downloaded
Merged:     18 file(s), 74 pages -> data/merged/panel_applications_20260726_20260802.pdf
```

## Configuration

All settings are optional environment variables (see `.env.example`):

| Variable | Default | Purpose |
| --- | --- | --- |
| `MAILBOX` | `panel@cibra.co.za` | Address matched with `to:` in the Gmail query. |
| `GMAIL_EXTRA_QUERY` | – | Extra Gmail search terms, e.g. `-from:noreply@example.com`. |
| `INTERVAL_DAYS` | `7` | Look-back window on the first run only. |
| `CREDENTIALS_FILE` | `./credentials.json` | OAuth client secrets. |
| `DATA_DIR` | `./data` | Base for token, state, attachments and output. |
| `TOKEN_FILE` | `$DATA_DIR/token.json` | Cached user credentials (`chmod 600`). |
| `STATE_FILE` | `$DATA_DIR/state.json` | Last run timestamp and processed message IDs. |
| `DOWNLOAD_DIR` | `$DATA_DIR/attachments` | Individual PDFs, one subdirectory per message. |
| `OUTPUT_DIR` | `$DATA_DIR/merged` | Merged PDFs. |
| `MAX_MESSAGES` | `500` | Cap on messages handled per run. |
| `ATTACHMENT_PATTERN` | `panel\|(?<![a-z])forms?(?![a-z])` | Case-insensitive regex on the PDF filename; others (e.g. motivation reports) are ignored. Empty matches all. |

## Scheduling

Weekly cron, Mondays at 06:00:

```cron
0 6 * * 1 cd /home/niel/projects/panel_applications && \
  .venv/bin/python -m panel_applications fetch --log-file data/run.log >> data/cron.log 2>&1
```

Or as a systemd user timer (`~/.config/systemd/user/`):

```ini
# panel-applications.service
[Service]
Type=oneshot
WorkingDirectory=/home/niel/projects/panel_applications
ExecStart=/home/niel/projects/panel_applications/.venv/bin/python -m panel_applications fetch

# panel-applications.timer
[Timer]
OnCalendar=Mon 06:00
Persistent=true

[Install]
WantedBy=timers.target
```

`Persistent=true` catches up a missed run; the state file makes that safe.

## Behaviour notes

- **Incremental**: state is only written after a successful run, so a crashed run is retried
  in full next time. Message IDs are also tracked (last 5000) to avoid re-processing during
  the window overlap.
- **Window overlap**: Gmail's `after:` operator is date-granular, so the query widens the
  window by a day and the exact cutoff is enforced client-side on `internalDate`.
- **Ordering**: merged output is ordered oldest message first, then attachment filename.
- **Bookmarks**: each source PDF gets an outline entry of
  `<date> - <sender> - <subject> - <filename>`.
- **Attachment filter**: only PDFs whose filename matches `ATTACHMENT_PATTERN` are downloaded.
  A message with PDFs but no match is logged as a warning so it can be checked by hand.
- **Bad files**: attachments that are not really PDFs, are corrupt, or are password-protected
  are logged and skipped rather than failing the run.
- **Duplicates**: attachments with the same name on one message get `_1`, `_2` suffixes. PDFs that are byte-identical to one already merged in the run are left out of the merged file.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

Covers merging, ordering, bad-file handling, filename sanitisation, query construction and
state persistence. The Gmail API itself is not exercised.

## Not in scope

- Labelling or archiving processed mail (would need the `gmail.modify` scope).
- OCR, or page-level filtering. Only byte-identical PDFs are de-duplicated.
- Uploading the merged PDF anywhere.
