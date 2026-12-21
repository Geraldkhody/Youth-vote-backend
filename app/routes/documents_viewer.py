from flask import Blueprint, current_app, jsonify, request, send_file

from app.auth_utils import viewer_required
from app.services.document_renderers import render_docx, render_pdf, render_xlsx
from app.services.viewer_documents import (
    build_viewer_document_data, generate_viewer_filename, get_viewer_document_options,
    validate_viewer_document_request,
)
from app.services.viewer_tallies import compute_viewer_tallies

viewer_documents_bp = Blueprint("viewer_documents", __name__, url_prefix="/api/viewer")

_RENDERERS = {"pdf": render_pdf, "docx": render_docx, "xlsx": render_xlsx}
_MIMETYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


@viewer_documents_bp.get("/documents/options")
@viewer_required
def get_viewer_document_options_route():
    return jsonify(get_viewer_document_options())


@viewer_documents_bp.post("/documents")
@viewer_required
def generate_viewer_document():
    """Build a viewer-safe report (PDF, Word or Excel) in memory, in this
    one request, and return it as a download. Every number in it comes
    from compute_viewer_tallies() (app/services/viewer_tallies.py) --
    never the real admin tallies -- so it can never show a real total,
    real count or the admin's subtracted amount. No audit log entry --
    this only reads data, it changes nothing, same as the admin
    document endpoint (app/routes/documents_admin.py)."""
    tallies = compute_viewer_tallies()

    errors, parsed = validate_viewer_document_request(request.get_json(silent=True), tallies)
    if errors:
        return jsonify(error="; ".join(errors)), 400

    try:
        document = build_viewer_document_data(tallies, parsed["categories"], parsed["sections_config"])
        file_buffer = _RENDERERS[parsed["format"]](document)
        filename = generate_viewer_filename(parsed["format"], document["generated_at"])
    except Exception:  # noqa: BLE001 -- must never leak a stack trace to the client
        current_app.logger.exception("document generation failed: format=%s", parsed["format"])
        return jsonify(error="Could not generate the document"), 500

    return send_file(
        file_buffer,
        mimetype=_MIMETYPES[parsed["format"]],
        as_attachment=True,
        download_name=filename,
    )
