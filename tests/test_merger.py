from datetime import UTC, datetime
from pathlib import Path

from pypdf import PdfReader, PdfWriter

from panel_applications.attachments import SavedAttachment, safe_filename, unique_path
from panel_applications.gmail_client import EmailMessage, build_query
from panel_applications.merger import merge_pdfs


def make_pdf(path: Path, pages: int = 1) -> Path:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    with path.open("wb") as handle:
        writer.write(handle)
    return path


def make_attachment(path: Path, received_at: datetime, subject: str) -> SavedAttachment:
    message = EmailMessage(
        id=f"msg-{subject}",
        thread_id="t1",
        subject=subject,
        sender="applicant@example.com",
        received_at=received_at,
        payload={},
    )
    return SavedAttachment(
        path=path,
        original_filename=path.name,
        message=message,
        size_bytes=path.stat().st_size,
    )


def test_merge_orders_by_received_at_and_adds_bookmarks(tmp_path):
    later = make_attachment(
        make_pdf(tmp_path / "second.pdf", pages=2),
        datetime(2026, 7, 2, tzinfo=UTC),
        "second",
    )
    earlier = make_attachment(
        make_pdf(tmp_path / "first.pdf", pages=1),
        datetime(2026, 7, 1, tzinfo=UTC),
        "first",
    )

    output = tmp_path / "merged.pdf"
    result = merge_pdfs([later, earlier], output)

    assert result.output_path == output
    assert result.merged == [earlier.path, later.path]
    assert result.page_count == 3

    reader = PdfReader(output)
    assert len(reader.pages) == 3
    assert len(reader.outline) == 2


def test_merge_skips_unreadable_files(tmp_path):
    good = make_attachment(
        make_pdf(tmp_path / "good.pdf"), datetime(2026, 7, 1, tzinfo=UTC), "good"
    )
    broken_path = tmp_path / "broken.pdf"
    broken_path.write_bytes(b"%PDF-1.4 not really a pdf")
    broken = make_attachment(broken_path, datetime(2026, 7, 2, tzinfo=UTC), "broken")

    result = merge_pdfs([good, broken], tmp_path / "merged.pdf")

    assert result.merged == [good.path]
    assert [path for path, _ in result.skipped] == [broken_path]


def test_merge_with_no_attachments_writes_nothing(tmp_path):
    result = merge_pdfs([], tmp_path / "merged.pdf")

    assert result.output_path is None
    assert not (tmp_path / "merged.pdf").exists()


def test_safe_filename_strips_paths_and_forces_extension():
    assert safe_filename("../../etc/passwd") == "passwd.pdf"
    assert safe_filename("CV John Smith.pdf") == "CV_John_Smith.pdf"
    assert safe_filename("") == "attachment.pdf"


def test_unique_path_appends_counter(tmp_path):
    (tmp_path / "cv.pdf").touch()
    assert unique_path(tmp_path, "cv.pdf").name == "cv_1.pdf"


def test_build_query_widens_window_by_one_day():
    since = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
    query = build_query("panel@cibra.co.za", since, "-label:done")

    assert "to:panel@cibra.co.za" in query
    assert "filename:pdf" in query
    assert f"after:{int(since.timestamp()) - 86400}" in query
    assert query.endswith("-label:done")


def test_merge_drops_byte_identical_attachments(tmp_path):
    original = make_pdf(tmp_path / "form.pdf", pages=2)
    resent = tmp_path / "form_resent.pdf"
    resent.write_bytes(original.read_bytes())
    corrected = make_pdf(tmp_path / "form_v2.pdf", pages=3)

    result = merge_pdfs(
        [
            make_attachment(original, datetime(2026, 11, 27, 9, tzinfo=UTC), "first"),
            make_attachment(resent, datetime(2026, 11, 27, 10, tzinfo=UTC), "resend"),
            make_attachment(corrected, datetime(2026, 11, 27, 11, tzinfo=UTC), "correction"),
        ],
        tmp_path / "out.pdf",
    )

    assert result.merged == [original, corrected]
    assert result.duplicates == [(resent, original)]
    assert result.page_count == 5
