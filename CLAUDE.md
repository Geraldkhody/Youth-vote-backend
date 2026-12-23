# CLAUDE.md — Backend (Youth Awards Nomination & Voting)

## Shared rules (keep identical in both files)

### What the system does
A parish youth awards system. Public users nominate people for award categories through a web form (free). Anyone votes for approved nominees through a USSD menu and pays by Mobile Money (paid). Admins review nominations, manage nominees and categories, and see an audit log. There is also a public rankings page (no vote counts).

### Business rules
- Nominations are free. Voting is paid.
- Vote fee is one amount set by the admin, default GH₵1.00, stored in pesewas (100).
- Money is always stored as integer pesewas. Never floats.
- Nominee codes are a category letter plus two random digits from 10 to 99 (e.g. B47). Unique within a category. Never sequential.
- Phone numbers are accepted as 0XXXXXXXXX, 233XXXXXXXXX or +233XXXXXXXXX and stored as 233XXXXXXXXX.
- Nominations start as pending. Only pending nominations can be approved, rejected or merged.
- Deactivate, never delete. Nominees, categories and admins are deactivated.
- Testing: all manual testing uses port 5001. Show real terminal output and real responses, never a summary.

## Backend rules

- Flask app factory, blueprints, Flask-SQLAlchemy, Flask-Migrate, PyMySQL.
- Local database: XAMPP MariaDB (`youth_vote`). Production: MySQL 8.4. Code must work on both.
- Use `utf8mb4_unicode_ci` everywhere. No MariaDB-only or MySQL-only features.
- Routes stay thin. Business logic lives in `app/services/`.
- Every admin route uses `@admin_required` from `app/auth_utils.py`.
- Every change by an admin writes an audit row in the same transaction.
- Audit rows are never edited or deleted. The AuditLog model has no update or delete functions.
- Never store or return plain passwords or password hashes in responses or audit details.
- Public responses never include phone numbers or vote counts unless `rankings_show_counts` is on. They may include an integer `percent` (share of the category total) only when the percent switch is on. Percentages are always computed on the server.
- If the API shape changes, say so, because the frontend depends on it.
- The viewer role is read-only. It only uses `/api/viewer` endpoints with their own minimal serializers, phone numbers masked to the last 4 digits, and no vote counts per category or nominee (only percent).
- Code style: intermediate Flask. Familiar patterns, descriptive names, short functions, comments on anything non-obvious (locking, transactions, validation).
- Viewer figures may be a demonstration view: summary totals reduced by admin-set amounts and table vote counts scaled to match. The API always says so in summary.reporting.adjusted and never sends real totals, real counts or the subtracted amounts to a viewer. Percentages are always the real ones.
- The committee role is deny-by-default like admin and viewer: `@committee_required` from `app/auth_utils.py` only allows `/api/committee` routes. A committee member can never reach `/api/viewer` or `/api/admin`; an admin can never score. The final result for a category is `0.60 * public share + 0.40 * committee share` (constants `SCORING_PUBLIC_WEIGHT`/`SCORING_COMMITTEE_WEIGHT` in `app/services/committee_scoring.py`), using the UNROUNDED shares, shown with one decimal. A committee score is 0-10; 0 is a real score and counts in the average -- there's no "skip". A category is complete only once every active committee member has scored every active nominee in it. A committee member sees, while scoring, only each nominee's public percent and their own score -- never another member's score, a vote count or an amount. Scores of a deactivated committee member are ignored everywhere (dropped at the query, not just hidden). No audit_logs entries for scoring or committee/viewer account management -- only admin logins/logouts and results-stage changes stay audited.
- Results release is per category, not a single global switch: `categories.results_stage` (`app/models/category.py`) is `"hidden"` (default), `"public"` or `"final"` -- see `app/services/results_release.py`. Admins set it via `PATCH /api/admin/categories/<id>/results-stage` (one category) or `POST /api/admin/results-stage` (many at once, or all real categories if `category_ids` is omitted); test categories are never affected by the bulk call. Setting `"final"` on a category that isn't complete returns 409 with the missing members and nominees listed; the bulk call instead skips that category and reports why. `GET /api/results` (public, no login) reflects each real category's stage: `"hidden"` shows no nominees; `"public"` shows `public_points` only (60% of the public share, one decimal) with `committee_released: false` and no winner; `"final"` additionally shows `committee_points`, `final` and `is_winner`, with `committee_points` always computed as `final` minus `public_points` so the two parts add up exactly, plus a top-level `winners` list (ties share a rank and are all winners). If a category left on `"final"` becomes incomplete again (a nominee or committee member changed), `/api/results` falls back to hiding it; the admin side sees this via `can_release_final`/`results_stage_warning` on `GET /api/admin/committee-results`. `GET /api/results` must never expose vote counts, amounts, committee averages, raw 0-10 scores, member names or a committee share as a percent -- only the points above.

## Commands

- Run: `flask run --port 5001` (from `backend/`, with `.venv` active)
- Migrate: `flask db upgrade`
- Test: `python -m pytest`
