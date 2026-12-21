"""Admin document generator: validates the request, then builds a
real-data report as a neutral structure of headings/tables.

Sections are defined once in SECTION_REGISTRY below -- each entry is a
(title, builder) pair, where the builder returns a neutral section dict
(see _build_summary_section/_build_tallies_section) that
app/services/document_renderers.py turns into PDF/Word/Excel. Adding a
new section later means adding one entry here; the renderers never
change.

Real-data rules (same convention as app/services/viewer_tallies.py):
test categories (Category.is_test) and fake test transactions (a
reference starting "TEST" AND a hubtel_session_id starting "TEST-", the
scripts/add_test_vote.py convention) are excluded everywhere in this
report. A real Hubtel transaction's reference never starts with "TEST",
so this exclusion can never drop a real vote.
"""

import re
from datetime import datetime, timezone

from app.extensions import db
from app.models.category import Category
from app.models.nominee import Nominee
from app.models.transaction import Transaction
from app.models.vote import Vote

ALLOWED_FORMATS = ("pdf", "docx", "xlsx")


class Amount:
    """Marks a neutral-structure cell value as a whole-pesewas money
    amount, so the renderers (app/services/document_renderers.py) format
    it as "GHS 12,345.00" -- or, for Excel, write it as a real numeric
    cell with a currency number format -- instead of as a plain count.
    Every other cell value is a plain str, int or float."""
    __slots__ = ("pesewas",)

    def __init__(self, pesewas):
        self.pesewas = pesewas

TEST_REFERENCE_PREFIX = "TEST"
TEST_SESSION_PREFIX = "TEST-"

FILENAME_SAFE_PATTERN = re.compile(r"[^A-Za-z0-9 ._-]")


def _exclude_fake_test_transactions(query):
    """Same filter as viewer_tallies.py's _exclude_fake_test_transactions:
    drops a transaction only when BOTH its reference and hubtel_session_id
    match the add_test_vote.py convention."""
    return query.filter(
        db.not_(
            db.and_(
                Transaction.reference.like(f"{TEST_REFERENCE_PREFIX}%"),
                Transaction.hubtel_session_id.like(f"{TEST_SESSION_PREFIX}%"),
            )
        )
    )


def _real_vote_totals_for_categories(category_ids):
    """{nominee_id: votes}, real paid votes only, for nominees in the
    given categories."""
    query = (
        db.session.query(Vote.nominee_id, db.func.sum(Vote.quantity))
        .join(Transaction, Vote.transaction_id == Transaction.id)
        .join(Nominee, Vote.nominee_id == Nominee.id)
        .filter(Nominee.category_id.in_(category_ids))
    )
    query = _exclude_fake_test_transactions(query)
    rows = query.group_by(Vote.nominee_id).all()
    return {nominee_id: int(total) for nominee_id, total in rows}


def _real_success_totals_for_categories(category_ids):
    """(successful_payment_count, total_amount_pesewas), real transactions
    only, for the given categories."""
    query = (
        db.session.query(
            db.func.count(Transaction.id),
            db.func.coalesce(db.func.sum(Transaction.amount_pesewas), 0),
        )
        .join(Nominee, Transaction.nominee_id == Nominee.id)
        .filter(Nominee.category_id.in_(category_ids))
        .filter(Transaction.status == "success")
    )
    query = _exclude_fake_test_transactions(query)
    count, amount = query.one()
    return int(count), int(amount)


def _rank_category_nominees(category_id, vote_totals):
    """Nominees to list for one category: every nominee with real votes,
    plus every active nominee (even with 0 votes). Standard competition
    ranking (ties share a rank), percent is this nominee's share of the
    category's own real vote total (0.0 when that total is 0)."""
    nominees_with_votes_ids = {nominee_id for nominee_id, votes in vote_totals.items() if votes > 0}
    category_nominees = Nominee.query.filter_by(category_id=category_id).all()
    included = [
        nominee for nominee in category_nominees
        if nominee.is_active or nominee.id in nominees_with_votes_ids
    ]

    ordered = sorted(
        included,
        key=lambda nominee: (-vote_totals.get(nominee.id, 0), nominee.full_name.lower(), nominee.id),
    )
    votes_in_order = [vote_totals.get(nominee.id, 0) for nominee in ordered]
    category_total_votes = sum(votes_in_order)

    ranked = []
    rank = 0
    previous_votes = None
    for position, nominee in enumerate(ordered, start=1):
        votes = votes_in_order[position - 1]
        if votes != previous_votes:
            rank = position
        previous_votes = votes
        percent = round(votes * 100 / category_total_votes, 1) if category_total_votes else 0.0

        display_name = nominee.full_name
        if not nominee.is_active and votes > 0:
            display_name += " (inactive)"

        ranked.append({
            "rank": rank, "code": nominee.code, "name": display_name,
            "votes": votes, "percent": percent,
        })

    return ranked, category_total_votes


def _build_summary_section(categories, options):
    """options is the request's sections.summary dict, e.g.
    {"enabled": true, "total_votes": true, "total_amount": true, "successful_payments": true}.
    Covers all selected categories combined."""
    category_ids = [category.id for category in categories]
    vote_totals = _real_vote_totals_for_categories(category_ids)
    total_votes = sum(vote_totals.values())
    successful_payments, total_amount_pesewas = _real_success_totals_for_categories(category_ids)

    rows = []
    if options.get("total_votes"):
        rows.append(["Total votes", total_votes])
    if options.get("total_amount"):
        rows.append(["Total amount", Amount(total_amount_pesewas)])
    if options.get("successful_payments"):
        rows.append(["Successful payments", successful_payments])

    if not rows:
        return None

    return {
        "key": "summary",
        "title": "Summary",
        "elements": [{"type": "table", "headers": ["Metric", "Value"], "rows": rows, "total_row": None}],
    }


def _build_tallies_section(categories, options):
    """options is the request's sections.tallies dict, e.g.
    {"enabled": true, "rank": true, "code": true, "votes": true, "percent": true}.
    One table per selected category; "Name" is always shown."""
    headers = []
    if options.get("rank"):
        headers.append("Rank")
    if options.get("code"):
        headers.append("Code")
    headers.append("Name")
    if options.get("votes"):
        headers.append("Votes")
    if options.get("percent"):
        headers.append("Percent")

    category_ids = [category.id for category in categories]
    vote_totals = _real_vote_totals_for_categories(category_ids)

    elements = []
    for category in categories:
        ranked, category_total_votes = _rank_category_nominees(category.id, vote_totals)

        elements.append({"type": "heading", "text": category.name})

        rows = []
        for nominee in ranked:
            row = []
            if options.get("rank"):
                row.append(nominee["rank"])
            if options.get("code"):
                row.append(nominee["code"])
            row.append(nominee["name"])
            if options.get("votes"):
                row.append(nominee["votes"])
            if options.get("percent"):
                row.append(nominee["percent"])
            rows.append(row)

        total_row = None
        if options.get("votes"):
            total_row = [""] * len(headers)
            total_row[headers.index("Name")] = "Total"
            total_row[headers.index("Votes")] = category_total_votes

        elements.append({"type": "table", "headers": headers, "rows": rows, "total_row": total_row})

    if not elements:
        return None

    return {"key": "tallies", "title": "Category Tallies", "elements": elements}


# One entry per section, in the order they appear in the document. A new
# section is added here, with its own builder -- the renderers only ever
# read the neutral {"key", "title", "elements"} shape this registry's
# builders produce.
SECTION_REGISTRY = {
    "summary": {"title": "Summary", "builder": _build_summary_section},
    "tallies": {"title": "Category Tallies", "builder": _build_tallies_section},
}


def _section_has_ticked_item(options):
    return isinstance(options, dict) and any(value for key, value in options.items() if key != "enabled" and value)


def validate_document_request(data):
    """Validate the POST /api/admin/documents body.

    Returns (errors, parsed): errors is a list of strings (empty when
    valid). When valid, parsed is {"format", "categories", "sections_config"}
    -- categories is the already-looked-up, already-test-filtered list of
    Category rows, ready to hand to build_document_data()."""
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
        # Test categories are silently dropped here, never reported as an
        # error on their own -- only "none of these ids are usable" is.
        categories = (
            Category.query.filter(Category.id.in_(category_ids), Category.is_test.is_(False))
            .order_by(Category.name).all()
        )
        if not categories:
            errors.append("at least one non-test category id is required")

    sections_config = data.get("sections")
    if not isinstance(sections_config, dict):
        errors.append("sections must be an object")
        sections_config = {}

    has_enabled_section = any(
        isinstance(sections_config.get(key), dict)
        and sections_config[key].get("enabled")
        and _section_has_ticked_item(sections_config[key])
        for key in SECTION_REGISTRY
    )
    if not has_enabled_section:
        errors.append("at least one enabled section with at least one ticked item is required")

    if errors:
        return errors, None

    return [], {"format": fmt, "categories": categories, "sections_config": sections_config}


def build_document_data(categories, sections_config):
    """Build the neutral document structure the renderers consume:
    {"generated_at": <UTC datetime>, "categories": [Category...], "sections": [section, ...]}.
    Skips any section that isn't enabled or has nothing ticked."""
    sections = []
    for key, registry_entry in SECTION_REGISTRY.items():
        options = sections_config.get(key)
        if not isinstance(options, dict) or not options.get("enabled") or not _section_has_ticked_item(options):
            continue
        section = registry_entry["builder"](categories, options)
        if section:
            sections.append(section)

    return {
        "generated_at": datetime.now(timezone.utc),
        "categories": categories,
        "sections": sections,
    }


def generate_filename(fmt, generated_at):
    """e.g. "Youth awards report 2026-12-21 13-16.pdf" -- generated_at is
    GMT (UTC), and the result only ever contains letters, digits, spaces,
    dots, underscores and hyphens."""
    stamp = generated_at.strftime("%Y-%m-%d %H-%M")
    name = f"Youth awards report {stamp}.{fmt}"
    return FILENAME_SAFE_PATTERN.sub("", name)
