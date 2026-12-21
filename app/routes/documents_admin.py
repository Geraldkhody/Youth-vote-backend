from flask import Blueprint, current_app, jsonify, request, send_file

from app.auth_utils import admin_required
from app.services.document_renderers import render_docx, render_pdf, render_xlsx
from app.services.documents import build_document_data, generate_filename, validate_document_request

admin_documents_bp = Blueprint("admin_documents", __name__, url_prefix="/api/admin")

_RENDERERS = {"pdf": render_pdf, "docx": render_docx, "xlsx": render_xlsx}
_MIMETYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


@admin_documents_bp.post("/documents")
@admin_required
def generate_document():
    """Build a real-data report (PDF, Word or Excel) in memory, in this
    one request, and return it as a download. No audit log entry --
    this only reads data, it changes nothing. See
    app/services/documents.py for the section registry, validation and
    real-vs-test data rules."""
    errors, parsed = validate_document_request(request.get_json(silent=True))
    if errors:
        return jsonify(error="; ".join(errors)), 400

    try:
        document = build_document_data(parsed["categories"], parsed["sections_config"])
        file_buffer = _RENDERERS[parsed["format"]](document)
        filename = generate_filename(parsed["format"], document["generated_at"])
    except Exception:  # noqa: BLE001 -- must never leak a stack trace to the client
        current_app.logger.exception("document generation failed: format=%s", parsed["format"])
        return jsonify(error="Could not generate the document"), 500

    return send_file(
        file_buffer,
        mimetype=_MIMETYPES[parsed["format"]],
        as_attachment=True,
        download_name=filename,
    )
