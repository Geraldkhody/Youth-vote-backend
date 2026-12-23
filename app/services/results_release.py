"""Per-category results release.

Replaces the old single voting_settings.final_results_published switch:
each category now has its own results_stage ("hidden", "public" or
"final" -- see app/models/category.py), so the public vote share (60%)
and the committee share (40%) can be released in two separate steps,
category by category. See app/services/committee_scoring.py for the
scoring formula this builds on.
"""

from app.extensions import db
from app.models.category import Category
from app.services.audit import log_audit
from app.services.committee_scoring import (
    SCORING_COMMITTEE_WEIGHT,
    SCORING_PUBLIC_WEIGHT,
    active_committee_members,
    compute_committee_scoring,
)

VALID_STAGES = ("hidden", "public", "final")


def _real_categories_query():
    """Categories eligible for a results stage: active and not a test
    category -- same "real categories" convention as
    compute_committee_scoring()."""
    return Category.query.filter_by(is_active=True, is_test=False)


def _incomplete_detail(entry, active_members):
    """Why entry's category can't be set to "final" yet: every active
    member missing a score, per nominee. entry may be None if the category
    isn't a real category at all (e.g. a test category)."""
    if entry is None:
        return {"missing_members": [], "incomplete_nominees": [], "reason": "category is not a real category"}
    if not active_members:
        return {"missing_members": [], "incomplete_nominees": [], "reason": "no active committee members"}

    member_names = {member.id: member.name for member in active_members}
    incomplete_nominees = []
    for item in entry["nominees"]:
        missing_ids = set(member_names) - set(item["member_scores"].keys())
        if missing_ids:
            incomplete_nominees.append({
                "nominee_id": item["nominee"].id,
                "code": item["nominee"].code,
                "full_name": item["nominee"].full_name,
                "missing_members": sorted(member_names[member_id] for member_id in missing_ids),
            })

    return {
        "missing_members": [{"id": member.id, "name": member.name} for member in entry["missing_members"]],
        "incomplete_nominees": incomplete_nominees,
        "reason": "category is not fully scored yet",
    }


def set_category_stage(category, stage, admin_id):
    """Set one category's results_stage. Raises ValueError for a bad stage
    name. Returns (ok, detail): "hidden" and "public" are always allowed
    (ok is always True); for "final", ok is False (with detail explaining
    why) unless the category is complete -- see
    compute_committee_scoring()'s "complete" flag."""
    if stage not in VALID_STAGES:
        raise ValueError(f"stage must be one of {', '.join(VALID_STAGES)}")

    if stage == "final":
        active_members = active_committee_members()
        scoring = compute_committee_scoring()
        entry = next((entry for entry in scoring if entry["category"].id == category.id), None)
        if entry is None or not entry["complete"]:
            return False, _incomplete_detail(entry, active_members)

    previous_stage = category.results_stage
    category.results_stage = stage
    log_audit(
        "category.results_stage", "category", category.id,
        {"from": previous_stage, "to": stage}, admin_id=admin_id,
    )
    db.session.commit()
    return True, None


def bulk_set_stage(stage, category_ids, admin_id):
    """Apply set_category_stage to every real category, or just the ones
    named in category_ids (None means all). Returns (updated_ids, skipped),
    skipped being a list of {"category_id", "name", "reason"} for any
    category "final" couldn't be applied to. Test categories are never
    included, even if named in category_ids."""
    if stage not in VALID_STAGES:
        raise ValueError(f"stage must be one of {', '.join(VALID_STAGES)}")

    query = _real_categories_query()
    if category_ids is not None:
        query = query.filter(Category.id.in_(category_ids))
    categories = query.all()

    updated = []
    skipped = []
    for category in categories:
        ok, detail = set_category_stage(category, stage, admin_id)
        if ok:
            updated.append(category.id)
        else:
            skipped.append({"category_id": category.id, "name": category.name, "reason": detail["reason"]})

    return updated, skipped


def _ranks_by_points(points_by_id):
    """{nominee_id: points} -> {nominee_id: rank}, highest points first,
    ties (equal points, already rounded to the precision they're shown at)
    sharing the same rank."""
    ordered = sorted(points_by_id.items(), key=lambda pair: -pair[1])
    ranks = {}
    rank = 0
    previous_points = None
    for position, (nominee_id, points) in enumerate(ordered, start=1):
        if points != previous_points:
            rank = position
        previous_points = points
        ranks[nominee_id] = rank
    return ranks


def public_results_payload():
    """GET /api/results payload: every real category's results, shaped
    by its own results_stage. Never includes vote counts, amounts,
    committee averages, raw 0-10 scores, member names or a committee
    share as a percent -- only the point breakdown below."""
    scoring = compute_committee_scoring()
    categories_payload = []

    for entry in scoring:
        category = entry["category"]
        stage = category.results_stage

        # A category left on "final" that's since become incomplete (a
        # nominee or committee member changed) is shown as hidden to the
        # public -- the admin side sees this via can_release_final instead.
        if stage == "final" and not entry["complete"]:
            stage = "hidden"

        if stage == "hidden":
            categories_payload.append({"id": category.id, "name": category.name, "stage": "hidden"})
            continue

        if stage == "public":
            points_by_id = {
                item["nominee"].id: round(SCORING_PUBLIC_WEIGHT * item["public_share"], 1)
                for item in entry["nominees"]
            }
            ranks = _ranks_by_points(points_by_id)
            categories_payload.append({
                "id": category.id,
                "name": category.name,
                "stage": "public",
                "committee_released": False,
                "nominees": [
                    {
                        "code": item["nominee"].code,
                        "full_name": item["nominee"].full_name,
                        "public_points": points_by_id[item["nominee"].id],
                        "rank": ranks[item["nominee"].id],
                    }
                    for item in entry["nominees"]
                ],
            })
            continue

        # stage == "final" and the category is still complete.
        nominees_payload = []
        for item in entry["nominees"]:
            public_points = round(SCORING_PUBLIC_WEIGHT * item["public_share"], 1)
            final = item["final_percent"]
            # committee_points is final minus public_points (not its own
            # independently-rounded committee share) so the two parts
            # always add up exactly to the final shown.
            committee_points = round(final - public_points, 1)
            nominees_payload.append({
                "code": item["nominee"].code,
                "full_name": item["nominee"].full_name,
                "public_points": public_points,
                "committee_points": committee_points,
                "final": final,
                "rank": item["rank"],
                "is_winner": item["rank"] == 1,
            })

        categories_payload.append({
            "id": category.id,
            "name": category.name,
            "stage": "final",
            "committee_released": True,
            "nominees": nominees_payload,
            "winners": [
                {"code": n["code"], "full_name": n["full_name"]}
                for n in nominees_payload if n["is_winner"]
            ],
        })

    return categories_payload
