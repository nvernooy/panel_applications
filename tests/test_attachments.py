from panel_applications.attachments import select_parts
from panel_applications.config import DEFAULT_ATTACHMENT_PATTERN


def pdf(filename):
    return {"filename": filename, "mimeType": "application/pdf", "body": {}}


def test_select_parts_keeps_panel_form_and_ignores_motivation():
    payload = {
        "mimeType": "multipart/mixed",
        "parts": [
            {"mimeType": "text/plain", "filename": "", "body": {}},
            pdf("ERF506_Panel_Application.pdf"),
            pdf("Motivation Report.pdf"),
            {"mimeType": "multipart/alternative", "parts": [pdf("PANEL form signed.PDF")]},
        ],
    }

    selected, ignored = select_parts(payload, "panel")

    assert [p["filename"] for p in selected] == ["ERF506_Panel_Application.pdf", "PANEL form signed.PDF"]
    assert [p["filename"] for p in ignored] == ["Motivation Report.pdf"]


def test_empty_pattern_selects_every_pdf():
    payload = {"parts": [pdf("a.pdf"), pdf("motivation.pdf")]}

    selected, ignored = select_parts(payload, "")

    assert len(selected) == 2
    assert ignored == []


def test_default_pattern_matches_submission_forms_only():
    names = [
        "Submission-form-for-CIBRA-Panel.pdf",
        "ERF 717-Submission-form.pdf",
        "CIBRA FORM FOR SAHRA HQ.pdf",
        "ERF 1396_CIBRA MOTIVATION LETTER.pdf",
        "Photo report.pdf",
        "Site information.pdf",
        "Platform plans.pdf",
    ]
    selected, _ = select_parts({"parts": [pdf(n) for n in names]}, DEFAULT_ATTACHMENT_PATTERN)

    assert [p["filename"] for p in selected] == names[:3]
