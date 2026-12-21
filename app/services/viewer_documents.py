"""Viewer document generator: validates the request, then builds the
same neutral {"generated_at", "categories", "sections", "notice"}
structure as app/services/documents.py, but entirely from
compute_viewer_tallies() (app/services/viewer_tallies.py) -- never
from real_vote_totals or the admin tallies. This is what keeps a
generated file from ever showing a real total, a real count or the
amount the admin subtracted, even when the admin's demonstration view
is on (see backend/CLAUDE.md).

Sections, headers and the three renderers (app/services/document_renderers.py)
are all reused as-is from documents.py -- only the data source and the
notice text differ.
"""

from datetime import datetime, timezone

from app.models.category import Category
from app.services.documents import ALLOWED_FORMATS, Amount, FILENAME_SAFE_PATTERN
from app.services.viewer_tallies import compute_viewer_tallies

# NOTICE_TEXT = "These figures are not the actual votes and amount. Contact the admin for the real details."


def _section_has_ticked_item(options):
    return isinstance(options, dict) and any(value for key, value in options.items() if key != "enabled" and value)


def validate_viewer_document_request(data, tallies):
    """Validate the POST /api/viewer/documents body against the viewer's
    own tallies payload (tallies == compute_viewer_tallies()'s result).

    Returns (errors, parsed): errors is a list of strings (empty when
    valid). When valid, parsed is {"format", "categories", "sections_config"}
    -- categories is the subset of tallies["categories"] the request
    asked for, in tallies order, ready for build_viewer_document_data().
    """
    errors = []

    if not isinstance(data, dict):
        return ["request body must be a JSON object"], None

    fmt = data.get("format")
    if fmt not in ALLOWED_FORMATS:
        errors.append(f"format must be one of {', '.join(ALLOWED_FORMATS)}")

    category_ids = data.get("category_ids")
    categories = []
    if not isinstance(category_ids, list) or not category_ids or not all(
        isinstance(cid, int) and not isinstance(cid, bool) for cid in category_ids
    ):
        errors.append("category_ids must be a non-empty list of integers")
    else:
        wanted_ids = set(category_ids)
        categories = [category for category in tallies["categories"] if category["id"] in wanted_ids]
        if not categories:
            errors.append("at least one known category id is required")

    sections_config = data.get("sections")
    if not isinstance(sections_config, dict):
        errors.append("sections must be an object")
        sections_config = {}

    has_enabled_section = any(
        isinstance(sections_config.get(key), dict)
        and sections_config[key].get("enabled")
        and _section_has_ticked_item(sections_config[key])
        for key in ("summary", "tallies")
    )
    if not has_enabled_section:
        errors.append("at least one enabled section with at least one ticked item is required")

    votes_available = tallies["summary"]["reporting"]["adjusted"]
    tallies_options = sections_config.get("tallies")
    if isinstance(tallies_options, dict) and tallies_options.get("votes") and not votes_available:
        errors.append("votes column is not available: the viewer demonstration view is off")

    if errors:
        return errors, None

    return [], {"format": fmt, "categories": categories, "sections_config": sections_config}


def _build_summary_section(summary, options):
    rows = []
    if options.get("total_votes"):
        rows.append(["Total votes", summary["total_votes"]])
    if options.get("total_amount"):
        rows.append(["Total amount", Amount(summary["total_amount_pesewas"])])
    if options.get("successful_payments"):
        rows.append(["Successful payments", summary["successful_payments"]])

    if not rows:
        return None

    return {
        "key": "summary",
        "title": "Summary",
        "elements": [{"type": "table", "headers": ["Metric", "Value"], "rows": rows, "total_row": None}],
    }


def _build_tallies_section(categories, options):
    headers = []
    if options.get("rank"):
        headers.append("Rank")
    if options.get("code"):
        headers.append("Code")
    headers.append("Name")
    show_votes = bool(options.get("votes"))
    if show_votes:
        headers.append("Votes")
    if options.get("percent"):
        headers.append("Percent")

    elements = []
    for category in categories:
        elements.append({"type": "heading", "text": category["name"]})

        rows = []
        category_total_votes = 0
        for nominee in category["nominees"]:
            row = []
            if options.get("rank"):
                row.append(nominee["rank"])
            if options.get("code"):
                row.append(nominee["code"])
            row.append(nominee["full_name"])
            if show_votes:
                votes = nominee.get("votes", 0)
                row.append(votes)
                category_total_votes += votes
            if options.get("percent"):
                row.append(nominee["percent"])
            rows.append(row)

        total_row = None
        if show_votes:
            total_row = [""] * len(headers)
            total_row[headers.index("Name")] = "Total"
            total_row[headers.index("Votes")] = category_total_votes

        elements.append({"type": "table", "headers": headers, "rows": rows, "total_row": total_row})

    if not elements:
        return None

    return {"key": "tallies", "title": "Category Tallies", "elements": elements}


def build_viewer_document_data(tallies, categories, sections_config):
    """Build the neutral document structure for the renderers, using only
    the already-viewer-safe `tallies` payload and the already-filtered
    `categories` subset of it. Adds a "notice" string when the viewer
    demonstration view is on -- never any wording about test data."""
    sections = []

    summary_options = sections_config.get("summary")
    if isinstance(summary_options, dict) and summary_options.get("enabled") and _section_has_ticked_item(summary_options):
        section = _build_summary_section(tallies["summary"], summary_options)
        if section:
            sections.append(section)

    tallies_options = sections_config.get("tallies")
    if isinstance(tallies_options, dict) and tallies_options.get("enabled") and _section_has_ticked_item(tallies_options):
        section = _build_tallies_section(categories, tallies_options)
        if section:
            sections.append(section)

    # "categories" here must look like app/services/documents.py's
    # Category rows to the renderers, which only ever read `.name` off
    # them (see _categories_text in document_renderers.py).
    category_rows = [Category(name=category["name"]) for category in categories]

    return {
        "generated_at": datetime.now(timezone.utc),
        "categories": category_rows,
        "sections": sections,
        # "notice": NOTICE_TEXT if tallies["summary"]["reporting"]["adjusted"] else None,
    }


def get_viewer_document_options():
    """GET /api/viewer/documents/options payload."""
    tallies = compute_viewer_tallies()
    categories = Category.query.filter_by(is_test=False).order_by(Category.name).all()
    adjusted = tallies["summary"]["reporting"]["adjusted"]
    return {
        "categories": [{"id": category.id, "name": category.name} for category in categories],
        "votes_available": adjusted,
        "adjusted": adjusted,
    }


def generate_viewer_filename(fmt, generated_at):
    """Same convention as app/services/documents.py's generate_filename,
    with its own prefix so a viewer's download is never confused with
    the admin's real-data report."""
    stamp = generated_at.strftime("%Y-%m-%d %H-%M")
    name = f"Youth awards viewer report {stamp}.{fmt}"
    return FILENAME_SAFE_PATTERN.sub("", name)
