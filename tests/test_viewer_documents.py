"""Tests for POST /api/viewer/documents and GET /api/viewer/documents/options
(app/routes/documents_viewer.py, app/services/viewer_documents.py).

Every figure in these files comes from compute_viewer_tallies()
(app/services/viewer_tallies.py), never the real admin tallies -- see
backend/CLAUDE.md. "committee" (the task's third role) doesn't exist in
this codebase's AdminUser.role (only "admin" and "viewer" --
app/models/admin_user.py), so the admin role stands in for it here,
same convention as tests/test_documents.py.
"""

from io import BytesIO

import openpyxl
from docx import Document as DocxDocument
from pypdf import PdfReader

from app.extensions import db
from app.models.nominee import Nominee
from app.models.transaction import Transaction
from app.models.vote import Vote
from app.services.viewer_reporting import update_viewer_reporting

NO_VOTES_SECTIONS = {
    "summary": {"enabled": True, "total_votes": True, "total_amount": True, "successful_payments": True},
    "tallies": {"enabled": True, "rank": True, "code": True, "votes": False, "percent": True},
}

WITH_VOTES_SECTIONS = {
    "summary": {"enabled": True, "total_votes": True, "total_amount": True, "successful_payments": True},
    "tallies": {"enabled": True, "rank": True, "code": True, "votes": True, "percent": True},
}


def _add_nominee(category_id, code, full_name, phone="233241234567"):
    nominee = Nominee(category_id=category_id, code=code, full_name=full_name, phone=phone, is_active=True)
    db.session.add(nominee)
    db.session.commit()
    return nominee


def _add_paid_vote(nominee_id, quantity, reference, unit_fee_pesewas=100):
    transaction = Transaction(
        reference=reference, channel="web", nominee_id=nominee_id, phone="233241234567",
        quantity=quantity, unit_fee_pesewas=unit_fee_pesewas, amount_pesewas=unit_fee_pesewas * quantity,
        status="success",
    )
    db.session.add(transaction)
    db.session.commit()
    vote = Vote(transaction_id=transaction.id, nominee_id=nominee_id, quantity=quantity)
    db.session.add(vote)
    db.session.commit()
    return transaction


def _extract_pdf_text(content):
    reader = PdfReader(BytesIO(content))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def _extract_docx_text(content):
    doc = DocxDocument(BytesIO(content))
    lines = [paragraph.text for paragraph in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                lines.append(cell.text)
    return "\n".join(lines)


def _extract_xlsx_text(content):
    workbook = openpyxl.load_workbook(BytesIO(content))
    lines = []
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                if cell.value is not None:
                    lines.append(str(cell.value))
    return "\n".join(lines)


# (a) committee (here: admin) gets 403, a viewer gets 200 for all three formats.

def test_admin_gets_403(logged_in_client, active_category):
    response = logged_in_client.post("/api/viewer/documents", json={
        "format": "pdf", "category_ids": [active_category], "sections": NO_VOTES_SECTIONS,
    })
    assert response.status_code == 403


def test_viewer_gets_200_for_pdf(viewer_logged_in_client, active_category):
    response = viewer_logged_in_client.post("/api/viewer/documents", json={
        "format": "pdf", "category_ids": [active_category], "sections": NO_VOTES_SECTIONS,
    })
    assert response.status_code == 200
    assert response.mimetype == "application/pdf"


def test_viewer_gets_200_for_docx(viewer_logged_in_client, active_category):
    response = viewer_logged_in_client.post("/api/viewer/documents", json={
        "format": "docx", "category_ids": [active_category], "sections": NO_VOTES_SECTIONS,
    })
    assert response.status_code == 200
    assert "wordprocessingml" in response.mimetype


def test_viewer_gets_200_for_xlsx(viewer_logged_in_client, active_category):
    response = viewer_logged_in_client.post("/api/viewer/documents", json={
        "format": "xlsx", "category_ids": [active_category], "sections": NO_VOTES_SECTIONS,
    })
    assert response.status_code == 200
    assert "spreadsheetml" in response.mimetype


# (b) demonstration view ON: notice + reduced total present, real total and
# the subtracted amount absent.

def test_demonstration_view_on_shows_notice_and_reduced_total_not_real(
    app, viewer_logged_in_client, active_category,
):
    with app.app_context():
        nominee = _add_nominee(active_category, "A01", "Leader")
        _add_paid_vote(nominee.id, 10, "VLEADER01")
        update_viewer_reporting(enabled=True, subtract_votes=3, subtract_payments=0)

    response = viewer_logged_in_client.post("/api/viewer/documents", json={
        "format": "pdf", "category_ids": [active_category], "sections": WITH_VOTES_SECTIONS,
    })
    assert response.status_code == 200
    text = _extract_pdf_text(response.data)

    assert "These figures are not the actual votes and amount. Contact the admin for the real details." in text
    assert "GHS 7.00" in text  # (10 real - 3 subtracted) * GHS 1.00/vote
    assert "GHS 10.00" not in text  # the real, un-subtracted total amount


# (c) demonstration view OFF (the default): no notice, no Votes column.

def test_demonstration_view_off_has_no_notice_and_no_votes_column(
    app, viewer_logged_in_client, active_category,
):
    with app.app_context():
        nominee = _add_nominee(active_category, "A01", "Leader")
        _add_paid_vote(nominee.id, 5, "VLEADER02")

    response = viewer_logged_in_client.post("/api/viewer/documents", json={
        "format": "docx", "category_ids": [active_category], "sections": NO_VOTES_SECTIONS,
    })
    assert response.status_code == 200
    text = _extract_docx_text(response.data)

    assert "Contact the admin" not in text
    assert "Votes" not in text
    assert "GHS 5.00" in text  # the real total amount, shown as-is when not adjusted


# (d) unticked sections and columns are absent.

def test_unticked_summary_metric_absent(viewer_logged_in_client, active_category):
    response = viewer_logged_in_client.post("/api/viewer/documents", json={
        "format": "docx", "category_ids": [active_category],
        "sections": {
            "summary": {"enabled": True, "total_votes": True, "total_amount": False, "successful_payments": False},
            "tallies": {"enabled": False},
        },
    })
    assert response.status_code == 200
    text = _extract_docx_text(response.data)
    assert "Total votes" in text
    assert "Total amount" not in text
    assert "Successful payments" not in text
    assert "Category Tallies" not in text


def test_unticked_tallies_column_absent(viewer_logged_in_client, active_category):
    response = viewer_logged_in_client.post("/api/viewer/documents", json={
        "format": "xlsx", "category_ids": [active_category],
        "sections": {
            "summary": {"enabled": False},
            "tallies": {"enabled": True, "rank": False, "code": True, "votes": False, "percent": False},
        },
    })
    assert response.status_code == 200
    text = _extract_xlsx_text(response.data)
    assert "Code" in text
    assert "Rank" not in text
    assert "Percent" not in text


# (e) invalid input returns 400.

def test_missing_body_returns_400(viewer_logged_in_client):
    response = viewer_logged_in_client.post("/api/viewer/documents")
    assert response.status_code == 400


def test_no_categories_returns_400(viewer_logged_in_client):
    response = viewer_logged_in_client.post("/api/viewer/documents", json={
        "format": "pdf", "category_ids": [], "sections": NO_VOTES_SECTIONS,
    })
    assert response.status_code == 400


def test_unknown_format_returns_400(viewer_logged_in_client, active_category):
    response = viewer_logged_in_client.post("/api/viewer/documents", json={
        "format": "csv", "category_ids": [active_category], "sections": NO_VOTES_SECTIONS,
    })
    assert response.status_code == 400


def test_nothing_ticked_returns_400(viewer_logged_in_client, active_category):
    response = viewer_logged_in_client.post("/api/viewer/documents", json={
        "format": "pdf", "category_ids": [active_category],
        "sections": {
            "summary": {"enabled": True, "total_votes": False, "total_amount": False, "successful_payments": False},
            "tallies": {"enabled": False},
        },
    })
    assert response.status_code == 400


def test_votes_requested_while_unavailable_returns_400(viewer_logged_in_client, active_category):
    # Demonstration view is off by default -- the table never carries
    # "votes" here, so ticking it must be rejected, not silently ignored.
    response = viewer_logged_in_client.post("/api/viewer/documents", json={
        "format": "pdf", "category_ids": [active_category], "sections": WITH_VOTES_SECTIONS,
    })
    assert response.status_code == 400
