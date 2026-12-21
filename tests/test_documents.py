"""Tests for POST /api/admin/documents (app/routes/documents_admin.py,
app/services/documents.py, app/services/document_renderers.py).

Note on roles: the task that asked for this endpoint mentions a
"committee" role getting 403, but this codebase's AdminUser.role only
has "admin" and "viewer" (app/models/admin_user.py) -- there is no
committee role to test against, so only "viewer" is checked here.
"""

from io import BytesIO

import openpyxl
from docx import Document as DocxDocument
from pypdf import PdfReader

from app.extensions import db
from app.models.category import Category
from app.models.nominee import Nominee
from app.models.transaction import Transaction
from app.models.vote import Vote

ALL_SECTIONS = {
    "summary": {"enabled": True, "total_votes": True, "total_amount": True, "successful_payments": True},
    "tallies": {"enabled": True, "rank": True, "code": True, "votes": True, "percent": True},
}


def _add_nominee(category_id, code, full_name, phone="233241234567", is_active=True):
    nominee = Nominee(category_id=category_id, code=code, full_name=full_name, phone=phone, is_active=is_active)
    db.session.add(nominee)
    db.session.commit()
    return nominee


def _add_paid_vote(nominee_id, quantity, reference, hubtel_session_id=None, unit_fee_pesewas=100):
    transaction = Transaction(
        reference=reference, channel="web", nominee_id=nominee_id, phone="233241234567",
        quantity=quantity, unit_fee_pesewas=unit_fee_pesewas, amount_pesewas=unit_fee_pesewas * quantity,
        status="success", hubtel_session_id=hubtel_session_id,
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
    for section in doc.sections:
        for paragraph in section.footer.paragraphs:
            lines.append(paragraph.text)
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


# (a) a viewer gets 403, an admin gets 200 for all three formats.

def test_viewer_gets_403(viewer_logged_in_client, active_category):
    response = viewer_logged_in_client.post("/api/admin/documents", json={
        "format": "pdf", "category_ids": [active_category], "sections": ALL_SECTIONS,
    })
    assert response.status_code == 403


def test_admin_gets_200_for_pdf(app, logged_in_client, active_category):
    with app.app_context():
        nominee = _add_nominee(active_category, "A01", "Leader")
        _add_paid_vote(nominee.id, 3, "VLEADER01")

    response = logged_in_client.post("/api/admin/documents", json={
        "format": "pdf", "category_ids": [active_category], "sections": ALL_SECTIONS,
    })
    assert response.status_code == 200
    assert response.mimetype == "application/pdf"


def test_admin_gets_200_for_docx(app, logged_in_client, active_category):
    with app.app_context():
        nominee = _add_nominee(active_category, "A01", "Leader")
        _add_paid_vote(nominee.id, 3, "VLEADER02")

    response = logged_in_client.post("/api/admin/documents", json={
        "format": "docx", "category_ids": [active_category], "sections": ALL_SECTIONS,
    })
    assert response.status_code == 200
    assert "wordprocessingml" in response.mimetype


def test_admin_gets_200_for_xlsx(app, logged_in_client, active_category):
    with app.app_context():
        nominee = _add_nominee(active_category, "A01", "Leader")
        _add_paid_vote(nominee.id, 3, "VLEADER03")

    response = logged_in_client.post("/api/admin/documents", json={
        "format": "xlsx", "category_ids": [active_category], "sections": ALL_SECTIONS,
    })
    assert response.status_code == 200
    assert "spreadsheetml" in response.mimetype


# (b) unticked sections and columns are absent from the generated content.

def test_unticked_summary_metric_absent(app, logged_in_client, active_category):
    with app.app_context():
        nominee = _add_nominee(active_category, "A01", "Leader")
        _add_paid_vote(nominee.id, 3, "VLEADER04")

    response = logged_in_client.post("/api/admin/documents", json={
        "format": "docx", "category_ids": [active_category],
        "sections": {
            "summary": {"enabled": True, "total_votes": True, "total_amount": False, "successful_payments": False},
            "tallies": {"enabled": False},
        },
    })
    text = _extract_docx_text(response.data)
    assert "Total votes" in text
    assert "Total amount" not in text
    assert "Successful payments" not in text


def test_unticked_tallies_column_absent(app, logged_in_client, active_category):
    with app.app_context():
        nominee = _add_nominee(active_category, "A01", "Leader")
        _add_paid_vote(nominee.id, 3, "VLEADER05")

    response = logged_in_client.post("/api/admin/documents", json={
        "format": "xlsx", "category_ids": [active_category],
        "sections": {
            "summary": {"enabled": False},
            "tallies": {"enabled": True, "rank": False, "code": True, "votes": False, "percent": False},
        },
    })
    text = _extract_xlsx_text(response.data)
    assert "Code" in text
    assert "Rank" not in text
    assert "Votes" not in text
    assert "Percent" not in text


def test_tallies_section_absent_when_not_enabled(app, logged_in_client, active_category):
    with app.app_context():
        nominee = _add_nominee(active_category, "A01", "Leader")
        _add_paid_vote(nominee.id, 3, "VLEADER06")

    response = logged_in_client.post("/api/admin/documents", json={
        "format": "docx", "category_ids": [active_category],
        "sections": {
            "summary": {"enabled": True, "total_votes": True},
            "tallies": {"enabled": False},
        },
    })
    text = _extract_docx_text(response.data)
    assert "Category Tallies" not in text


# (c) test categories, TEST-marked transactions and phone numbers never
# appear in the content, in any of the three formats.

PHONE = "233249999999"


def test_real_data_never_leaks_test_category_fake_vote_or_phone(app, logged_in_client, active_category):
    with app.app_context():
        test_category = Category(name="Hidden Test Category", code_letter="Z", is_test=True)
        db.session.add(test_category)
        db.session.commit()
        ghost = _add_nominee(test_category.id, "Z01", "Ghost Nominee", phone=PHONE)
        _add_paid_vote(ghost.id, 5, "VGHOST01")

        leader = _add_nominee(active_category, "A01", "Leader", phone=PHONE)
        _add_paid_vote(leader.id, 3, "VLEADER07")
        # A fake test vote (scripts/add_test_vote.py convention) on a REAL
        # category -- must never appear or move any total.
        _add_paid_vote(leader.id, 100, "TESTFAKE01", hubtel_session_id="TEST-abc123")

        test_category_id = test_category.id

    for fmt, extractor in (("pdf", _extract_pdf_text), ("docx", _extract_docx_text), ("xlsx", _extract_xlsx_text)):
        response = logged_in_client.post("/api/admin/documents", json={
            "format": fmt,
            "category_ids": [active_category, test_category_id],
            "sections": ALL_SECTIONS,
        })
        assert response.status_code == 200
        text = extractor(response.data)

        assert PHONE not in text
        assert "Ghost Nominee" not in text
        assert "Hidden Test Category" not in text
        assert "103" not in text  # 3 real + 100 fake would be 103 -- only 3 is correct
        assert "TESTFAKE01" not in text


# (d) invalid input returns 400.

def test_no_categories_returns_400(logged_in_client):
    response = logged_in_client.post("/api/admin/documents", json={
        "format": "pdf", "category_ids": [], "sections": ALL_SECTIONS,
    })
    assert response.status_code == 400


def test_missing_body_returns_400(logged_in_client):
    response = logged_in_client.post("/api/admin/documents")
    assert response.status_code == 400


def test_nothing_ticked_returns_400(logged_in_client, active_category):
    response = logged_in_client.post("/api/admin/documents", json={
        "format": "pdf", "category_ids": [active_category],
        "sections": {
            "summary": {"enabled": True, "total_votes": False, "total_amount": False, "successful_payments": False},
            "tallies": {"enabled": False},
        },
    })
    assert response.status_code == 400


def test_unknown_format_returns_400(logged_in_client, active_category):
    response = logged_in_client.post("/api/admin/documents", json={
        "format": "csv", "category_ids": [active_category], "sections": ALL_SECTIONS,
    })
    assert response.status_code == 400


def test_test_only_category_id_returns_400(app, logged_in_client):
    with app.app_context():
        test_category = Category(name="Hidden", code_letter="Z", is_test=True)
        db.session.add(test_category)
        db.session.commit()
        test_category_id = test_category.id

    response = logged_in_client.post("/api/admin/documents", json={
        "format": "pdf", "category_ids": [test_category_id], "sections": ALL_SECTIONS,
    })
    assert response.status_code == 400
