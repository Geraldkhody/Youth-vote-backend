"""The USSD menu shown on Hubtel's Service Interaction URL.

This builds the JSON response for every step of: pick a nominee (by code,
or by browsing categories then nominees) -> enter a quantity -> confirm ->
AddToCart (handed off to Hubtel's checkout to actually take payment).

No transaction is created until the user confirms. Nothing here ever
raises for bad user input -- invalid input always re-shows the current
screen with a short error, never a crash (see handle_interaction).

Routes must call safe_handle_interaction, not handle_interaction
directly -- it catches anything handle_interaction itself fails to
guard against (a database error, a bug) and validates the shape of
whatever comes back, so Hubtel only ever sees a valid response, never
an exception or a malformed one.
"""

import logging
import re
from datetime import datetime, timezone

from flask import current_app

from app.extensions import db
from app.models.category import Category
from app.models.nominee import Nominee
from app.models.transaction import Transaction
from app.models.ussd_session import UssdSession
from app.models.voting_settings import get_settings
from app.services.pricing import calculate_vote_amount, pesewas_to_cedis
from app.services.transactions import create_pending_transaction
from app.services.ussd_text import USSD_MAX_CHARS, finalize_ussd_message, format_ghs, to_gsm7
from app.services.voting_status import is_voting_open, voting_state
from app.utils import normalize_phone

# Steps a USSD session can be in (UssdSession.step).
STEP_MAIN_MENU = "main_menu"
STEP_AWAITING_CODE = "awaiting_code"
STEP_CHOOSING_CATEGORY = "choosing_category"
STEP_CHOOSING_NOMINEE = "choosing_nominee"
STEP_AWAITING_QUANTITY = "awaiting_quantity"
STEP_CONFIRMING = "confirming"

PAGE_SIZE = 5
# VERIFY: Hubtel's real limit on AddToCart's Item.ItemName isn't captured
# (see docs/HUBTEL_USSD_NOTES.md) -- this is a conservative guess.
MAX_ITEM_NAME_LENGTH = 40

# Row-length caps for the category/nominee lists (see _truncate_name) --
# chosen so a single row never comes close to USSD_MAX_CHARS, even for a
# category/nominee with an unusually long name.
CATEGORY_NAME_MAX_LENGTH = 30
NOMINEE_NAME_MAX_LENGTH = 24

# The nominee name in the quantity/confirm screens shrinks to fit
# whatever's left after the fixed/required text, but never below this --
# see _fit_name_to_budget.
MIN_FITTED_NAME_LENGTH = 10

NOMINEE_CODE_PATTERN = re.compile(r"^[A-Z]{1,3}\d{2,3}$")

# Every screen of the hidden TEST-category route starts with this, so a
# tester can never mistake it for a real ballot -- see docs/TEST_CATEGORY.md.
TEST_SCREEN_PREFIX = "TEST\n"

logger = logging.getLogger(__name__)

# What Hubtel's interaction API accepts as Type -- used to validate our
# own response before it's sent (see safe_handle_interaction).
_VALID_RESPONSE_TYPES = ("response", "release", "AddToCart")

_SAFE_FALLBACK_MESSAGE = "Sorry, something went wrong. Please try again in a moment."


def _naive_utc_now():
    """Matches how VotingSettings' dates are stored (see
    app/services/voting_settings.py for why)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def handle_interaction(body, now=None):
    """Build the Hubtel response for one interaction request.

    Reads/writes UssdSession as a side effect, and -- only once the user
    confirms -- creates exactly one pending Transaction. Never raises for
    bad input; an unrecognised step or message re-shows the current
    screen (or restarts the menu) instead.
    """
    now = now if now is not None else _naive_utc_now()

    session_id = body.get("SessionId", "")
    raw_message = (body.get("Message") or "").strip()
    request_type_raw = body.get("Type")
    # Hubtel's Type is one of "Initiation", "Response" or "Timeout" (the
    # user cancelled) -- compared case-insensitively since the exact
    # casing isn't guaranteed. Platform is "USSD", "Webstore" or
    # "Hubtel-App" -- logged for visibility only; nothing below assumes
    # USSD, and every response always carries the mandatory fields
    # regardless (see _base_response).
    request_type = (request_type_raw or "").strip().lower()
    platform = body.get("Platform")
    phone = normalize_phone(body.get("Mobile")) or (body.get("Mobile") or "")

    logger.info("Hubtel interaction: Type=%r Platform=%r", request_type_raw, platform)

    if request_type in ("release", "timeout"):
        # The user ended the session themselves, or it timed out -- no
        # transaction, and nothing left to remember. "Release" is also
        # Hubtel's own name for this same case in some of its docs.
        _delete_session(session_id)
        return _release(session_id, "Session ended.")

    # Hubtel can retry its own request for a session we already finished
    # (and cleaned up our side of). If we already created a pending
    # transaction for this exact session, resend the same AddToCart
    # instead of starting the menu over -- never create a second one.
    existing_transaction = Transaction.query.filter_by(
        hubtel_session_id=session_id, status="pending",
    ).first()
    if existing_transaction is not None:
        nominee = Nominee.query.get(existing_transaction.nominee_id)
        return _add_to_cart(session_id, existing_transaction, nominee)

    session_row = UssdSession.query.get(session_id)

    if request_type == "initiation" or session_row is None:
        session_row = session_row or UssdSession(
            session_id=session_id, phone=phone, step=STEP_MAIN_MENU, data={},
        )
        db.session.add(session_row)
        return _show_main_menu_or_closed_message(session_row, now)

    session_row.phone = phone or session_row.phone
    step = session_row.step

    if step == STEP_MAIN_MENU:
        return _handle_main_menu_choice(session_row, raw_message)
    if step == STEP_AWAITING_CODE:
        return _handle_code_entry(session_row, raw_message, now)
    if step == STEP_CHOOSING_CATEGORY:
        return _handle_category_choice(session_row, raw_message)
    if step == STEP_CHOOSING_NOMINEE:
        return _handle_nominee_choice(session_row, raw_message, now)
    if step == STEP_AWAITING_QUANTITY:
        return _handle_quantity_entry(session_row, raw_message, now)
    if step == STEP_CONFIRMING:
        return _handle_confirm_choice(session_row, raw_message, now)

    # Unknown/unexpected step -- never crash, just restart at the top.
    return _show_main_menu_or_closed_message(session_row, now)


def safe_handle_interaction(body, now=None):
    """The route-facing entry point. Wraps handle_interaction so that
    nothing -- a database error, a bug, anything -- can ever reach
    Hubtel as a 500 or an HTML error page: Hubtel treats anything that
    isn't its exact JSON shape as a broken session ("Error UUE") and
    shows the voter a raw provider error instead of our own message.

    Returns (response, note): response is always a valid Hubtel
    response dict; note is None when nothing went wrong, otherwise a
    short string (no phone numbers or names) explaining what was
    replaced, meant for the Hubtel request log.
    """
    session_id = body.get("SessionId") if isinstance(body, dict) else None

    try:
        response = handle_interaction(body, now=now)
    except Exception as error:  # noqa: BLE001 -- must never let anything through
        # The stack trace goes to stderr via logger.exception, not to
        # the log table -- it can't be guaranteed free of user input
        # (e.g. a DB error message echoing a query value), so only the
        # exception type (never arguments or a message) is safe to
        # store alongside the request.
        db.session.rollback()
        logger.exception("USSD interaction handler raised %s", type(error).__name__)
        return _safe_release_response(session_id), f"handler exception: {type(error).__name__}"

    if not _is_valid_hubtel_response(response):
        logger.error("USSD interaction handler built an invalid Hubtel response: %r", response)
        return _safe_release_response(session_id), "invalid response replaced"

    return response, None


def _safe_release_response(session_id):
    """The one response safe_handle_interaction falls back to whenever
    something went wrong -- always valid, never dependent on anything
    that could itself fail to build."""
    message = _SAFE_FALLBACK_MESSAGE
    return {
        "SessionId": session_id or "",
        "Type": "release",
        "Message": message,
        "Label": message,
        "DataType": "display",
        "FieldType": "text",
    }


def _is_valid_hubtel_response(response):
    """True only if response has every field Hubtel's interaction API
    requires, in the shape it requires. Deliberately strict -- a
    response Hubtel rejects shows the voter a raw provider error, so a
    borderline case should fail this check and fall back to the safe
    release response, not be sent as-is."""
    if not isinstance(response, dict):
        return False
    if not response.get("SessionId"):
        return False
    response_type = response.get("Type")
    if response_type not in _VALID_RESPONSE_TYPES:
        return False
    if not response.get("Message"):
        return False
    if not response.get("Label"):
        return False
    if not response.get("DataType") or not response.get("FieldType"):
        return False

    item = response.get("Item")
    if response_type == "AddToCart":
        if not isinstance(item, dict) or not item:
            return False
    elif item:
        return False

    return True


# ---------------------------------------------------------------------
# Response builders
# ---------------------------------------------------------------------

def _base_response(session_id, response_type, message, data_type, field_type):
    # Every screen goes through finalize_ussd_message here -- this is
    # the one place _ask and _release both funnel through, so no call
    # site can forget it (see app/services/ussd_text.py for why this
    # matters: a non-GSM7 character silently cuts the message to ~70
    # characters on the network, not 160).
    message = finalize_ussd_message(message)
    return {
        "SessionId": session_id,
        "Type": response_type,
        "Message": message,
        "Label": message,
        "DataType": data_type,
        "FieldType": field_type,
    }


def _ask(session_id, message, data_type="select", field_type="text"):
    """A "response" that keeps the session open, waiting for the user's
    next input."""
    return _base_response(session_id, "response", message, data_type, field_type)


def _release(session_id, message):
    """Ends the session with a final message -- no more input expected."""
    return _base_response(session_id, "release", message, "display", "text")


def _add_to_cart(session_id, transaction, nominee):
    # Prefixed from the nominee's own category, not session state -- true
    # even on a resent AddToCart for a session we'd already forgotten
    # (see the existing-transaction branch in handle_interaction).
    item_prefix = "TEST " if nominee.category.is_test else ""
    item_name = to_gsm7(f"{item_prefix}{transaction.quantity} votes {nominee.code}"[:MAX_ITEM_NAME_LENGTH])
    message = finalize_ussd_message("The request has been submitted. Please wait for a payment prompt soon")

    return {
        "SessionId": session_id,
        "Type": "AddToCart",
        "Message": message,
        "Item": {
            "ItemName": item_name,
            "Qty": 1,
            "Price": pesewas_to_cedis(transaction.amount_pesewas),
        },
        "Label": message,
        "DataType": "display",
        "FieldType": "text",
    }


# ---------------------------------------------------------------------
# Session helpers
# ---------------------------------------------------------------------

def _set_step(session_row, step, data=None):
    session_row.step = step
    session_row.data = data or {}


def _delete_session(session_id):
    UssdSession.query.filter_by(session_id=session_id).delete()
    db.session.commit()


# ---------------------------------------------------------------------
# Hidden TEST-category route (see docs/TEST_CATEGORY.md)
# ---------------------------------------------------------------------

def _test_access_code():
    """USSD_TEST_ACCESS_CODE if it's usable, else None.

    "Usable" means: configured, digits only, 3-6 characters long, and not
    equal to a real main-menu choice ("1", "2") or paging control ("0",
    "00") -- the length check alone already guarantees that today, but
    this stays explicit so it can never silently stop being true.
    """
    code = (current_app.config.get("USSD_TEST_ACCESS_CODE") or "").strip()
    if not code.isdigit() or not (3 <= len(code) <= 6):
        return None
    if code in ("0", "00", "1", "2"):
        return None
    return code


def _test_allowed_phones():
    return current_app.config.get("USSD_TEST_PHONES") or []


def _find_test_category_with_active_nominees():
    test_categories = Category.query.filter_by(is_test=True, is_active=True).order_by(Category.id).all()
    for category in test_categories:
        if _active_nominees(category.id):
            return category
    return None


def _maybe_enter_test_route(session_row, choice):
    """Hidden TEST-category entry point, reachable only from the main menu
    and the category list. Returns the response to show the test nominee
    list, or None for every case that must look exactly like ordinary
    invalid input -- wrong code, feature off, non-allowlisted phone, or no
    test category to show -- so the caller falls straight through to its
    normal invalid-input response with no hint a hidden route exists."""
    access_code = _test_access_code()
    if access_code is None or choice != access_code:
        return None

    if normalize_phone(session_row.phone) not in _test_allowed_phones():
        return None

    test_category = _find_test_category_with_active_nominees()
    if test_category is None:
        return None

    return _show_nominee_page(session_row, test_category.id, start_index=0, history=[], is_test=True)


# ---------------------------------------------------------------------
# Main menu / closed messages
# ---------------------------------------------------------------------

def _show_main_menu_or_closed_message(session_row, now):
    settings = get_settings()
    state = voting_state(settings, now)

    if state != "open":
        message = _closed_message(state, settings)
        _delete_session(session_row.session_id)
        return _release(session_row.session_id, message)

    _set_step(session_row, STEP_MAIN_MENU)
    db.session.commit()

    message = "Welcome to Youth Awards Voting\n1. Vote with a nominee code\n2. Choose a category"
    return _ask(session_row.session_id, message, data_type="select")


def _closed_message(state, settings):
    if state == "not_scheduled":
        return "Voting has not been scheduled yet. Please check back later."
    if state == "upcoming":
        opens = settings.voting_opens_at.strftime("%d %b %Y") if settings.voting_opens_at else "soon"
        return f"Voting opens {opens}. Please check back then."
    if state == "paused":
        return "Voting is temporarily paused. Please try again later."
    if state == "closed":
        return "Voting has closed. Thank you for your interest."
    return "Voting is not currently available."  # defensive default


def _handle_main_menu_choice(session_row, raw_message):
    choice = raw_message.strip()

    if choice == "1":
        _set_step(session_row, STEP_AWAITING_CODE)
        db.session.commit()
        return _ask(session_row.session_id, "Enter the nominee's code (e.g. B47):", data_type="input")

    if choice == "2":
        return _show_category_page(session_row, start_index=0)

    test_response = _maybe_enter_test_route(session_row, choice)
    if test_response is not None:
        return test_response

    _set_step(session_row, STEP_MAIN_MENU)
    db.session.commit()
    return _ask(
        session_row.session_id,
        "Sorry, that's not valid.\n1. Vote with a nominee code\n2. Choose a category",
        data_type="select",
    )


# ---------------------------------------------------------------------
# Nominee code entry
# ---------------------------------------------------------------------

def _handle_code_entry(session_row, raw_message, now):
    nominee = _find_active_nominee_by_code(raw_message)

    if nominee is None:
        return _ask(
            session_row.session_id,
            "Nominee code not found. Enter the nominee's code (e.g. B47):",
            data_type="input",
        )

    return _show_quantity_prompt(session_row, nominee)


def _find_active_nominee_by_code(raw_code):
    # Accept lowercase and spaces (e.g. "b 47") -- strip all whitespace
    # and uppercase before matching.
    code = re.sub(r"\s+", "", raw_code or "").upper()
    if not NOMINEE_CODE_PATTERN.match(code):
        return None
    nominee = Nominee.query.filter_by(code=code, is_active=True).first()
    if nominee is None or nominee.category.is_test:
        # A test nominee's code must say "not found" here -- this is the
        # ordinary code-entry path, not the hidden TEST route.
        return None
    return nominee


# ---------------------------------------------------------------------
# Browsing: categories, then nominees
# ---------------------------------------------------------------------

def _active_categories():
    return Category.query.filter_by(is_active=True, is_test=False).order_by(Category.code_letter).all()


def _active_nominees(category_id):
    return Nominee.query.filter_by(category_id=category_id, is_active=True).order_by(Nominee.code).all()


def _truncate_name(name, max_length):
    """Shorten name with "..." if it's over max_length, never returning
    more than max_length characters."""
    if len(name) <= max_length:
        return name
    return name[: max_length - 3] + "..."


def _category_line(category):
    # Code letters are deliberately left out -- voters pick by name only.
    return _truncate_name(category.name, CATEGORY_NAME_MAX_LENGTH)


def _nominee_line(nominee):
    # Name first, then the code -- and the code is never shortened.
    name = _truncate_name(nominee.full_name, NOMINEE_NAME_MAX_LENGTH)
    return f"{name} - {nominee.code}"


def _render_list_message(header, items, line_for, start_index, has_more, has_back):
    """Number each row by its position in the WHOLE list (start_index +
    offset + 1), not its position on this page, so numbering stays
    continuous across pages."""
    lines = [header]
    for offset, item in enumerate(items):
        number = start_index + offset + 1
        lines.append(f"{number}. {line_for(item)}")
    if has_more:
        lines.append("0. More")
    if has_back:
        lines.append("00. Back")
    return "\n".join(lines)


def _build_page_and_message(items, start_index, header, line_for, has_back):
    """Pick up to PAGE_SIZE items starting at start_index, but stop early
    (keeping at least one item) if adding another would push the message
    over USSD_MAX_CHARS -- "5 per page" is the normal case; a long list
    of long names falls back to fewer rows per page instead of a message
    Hubtel might reject or truncate.

    The navigation lines are reserved first: "00. Back" is included in
    every size check when has_back is true (it's already known from
    start_index alone), and "0. More" is assumed present while sizing
    rows -- the real has_more is only known afterwards, but dropping an
    unneeded "0. More" line can only make the final message shorter."""
    selected = []
    index = start_index

    while index < len(items) and len(selected) < PAGE_SIZE:
        candidate = selected + [items[index]]
        candidate_message = _render_list_message(
            header, candidate, line_for, start_index, has_more=True, has_back=has_back,
        )
        if len(candidate_message) > USSD_MAX_CHARS and selected:
            break
        selected = candidate
        index += 1

    has_more = index < len(items)
    message = _render_list_message(header, selected, line_for, start_index, has_more, has_back)
    return selected, has_more, index, message


def _show_category_page(session_row, start_index, history=None, error=False):
    history = history if history is not None else []
    categories = _active_categories()
    header = "Sorry, that's not valid.\nChoose a category:" if error else "Choose a category:"
    has_back = start_index > 0
    selected, has_more, next_index, message = _build_page_and_message(
        categories, start_index, header, _category_line, has_back,
    )

    if not selected:
        return _show_main_menu_or_closed_message(session_row, _naive_utc_now())

    _set_step(session_row, STEP_CHOOSING_CATEGORY, {
        "category_ids": [category.id for category in selected],
        "start_index": start_index,
        "next_index": next_index,
        "has_more": has_more,
        "has_back": has_back,
        "history": history,
    })
    db.session.commit()
    return _ask(session_row.session_id, message, data_type="select")


def _handle_category_choice(session_row, raw_message):
    data = session_row.data or {}
    category_ids = data.get("category_ids", [])
    has_more = data.get("has_more", False)
    has_back = data.get("has_back", False)
    next_index = data.get("next_index", 0)
    start_index = data.get("start_index", 0)
    history = data.get("history", [])
    choice = raw_message.strip()

    test_response = _maybe_enter_test_route(session_row, choice)
    if test_response is not None:
        return test_response

    if choice == "0" and has_more:
        return _show_category_page(session_row, start_index=next_index, history=history + [start_index])

    if choice == "00" and has_back:
        previous_start = history[-1] if history else 0
        return _show_category_page(session_row, start_index=previous_start, history=history[:-1])

    if choice not in ("0", "00") and choice.isdigit():
        position = int(choice) - start_index
        if 1 <= position <= len(category_ids):
            category_id = category_ids[position - 1]
            return _show_nominee_page(session_row, category_id, start_index=0, history=[])

    return _show_category_page(session_row, start_index=start_index, history=history, error=True)


def _show_nominee_page(session_row, category_id, start_index, history=None, error=False, is_test=False):
    history = history if history is not None else []
    nominees = _active_nominees(category_id)
    header = "Sorry, that's not valid.\nChoose a nominee:" if error else "Choose a nominee:"
    if is_test:
        header = TEST_SCREEN_PREFIX + header
    has_back = start_index > 0
    selected, has_more, next_index, message = _build_page_and_message(
        nominees, start_index, header, _nominee_line, has_back,
    )

    if not selected:
        if is_test:
            # Nothing left to show on the hidden route -- there's nowhere
            # else for it to go, so end the session exactly like any other
            # dead end, with no hint this was ever special.
            return _show_main_menu_or_closed_message(session_row, _naive_utc_now())
        # No active nominees in this category -- go back to the category list.
        return _show_category_page(session_row, start_index=0, history=[])

    _set_step(session_row, STEP_CHOOSING_NOMINEE, {
        "category_id": category_id,
        "nominee_ids": [nominee.id for nominee in selected],
        "start_index": start_index,
        "next_index": next_index,
        "has_more": has_more,
        "has_back": has_back,
        "history": history,
        "is_test": is_test,
    })
    db.session.commit()
    return _ask(session_row.session_id, message, data_type="select")


def _handle_nominee_choice(session_row, raw_message, now):
    data = session_row.data or {}
    nominee_ids = data.get("nominee_ids", [])
    has_more = data.get("has_more", False)
    has_back = data.get("has_back", False)
    next_index = data.get("next_index", 0)
    start_index = data.get("start_index", 0)
    category_id = data.get("category_id")
    history = data.get("history", [])
    is_test = data.get("is_test", False)
    choice = raw_message.strip()

    if choice == "0" and has_more:
        return _show_nominee_page(
            session_row, category_id, start_index=next_index,
            history=history + [start_index], is_test=is_test,
        )

    if choice == "00" and has_back:
        previous_start = history[-1] if history else 0
        return _show_nominee_page(
            session_row, category_id, start_index=previous_start,
            history=history[:-1], is_test=is_test,
        )

    if choice not in ("0", "00") and choice.isdigit():
        position = int(choice) - start_index
        if 1 <= position <= len(nominee_ids):
            nominee_id = nominee_ids[position - 1]
            nominee = Nominee.query.filter_by(id=nominee_id, is_active=True).first()
            if nominee is None:
                # Went inactive between listing and choosing -- treat it
                # like an invalid choice rather than crash.
                return _show_nominee_page(
                    session_row, category_id, start_index=start_index,
                    history=history, error=True, is_test=is_test,
                )
            return _show_quantity_prompt(session_row, nominee)

    return _show_nominee_page(
        session_row, category_id, start_index=start_index,
        history=history, error=True, is_test=is_test,
    )


# ---------------------------------------------------------------------
# Quantity
# ---------------------------------------------------------------------

def _fit_name_to_budget(fixed_template, name):
    """fixed_template contains exactly one "{name}" placeholder. Fit
    name into whatever's left of USSD_MAX_CHARS after the rest of the
    template, shortening with "..." but never below
    MIN_FITTED_NAME_LENGTH -- the required text around it (quantity,
    code, "1. Confirm" / "2. Cancel", ...) is never the part that gets
    cut; the name is."""
    name = to_gsm7(name)
    fixed_length = len(fixed_template) - len("{name}")
    available = max(USSD_MAX_CHARS - fixed_length, MIN_FITTED_NAME_LENGTH)
    if len(name) <= available:
        return name
    keep = max(available - 3, 1)
    return name[:keep] + "..."


def _quantity_message(nominee, fee_pesewas, prefix=""):
    if nominee.category.is_test:
        prefix = TEST_SCREEN_PREFIX + prefix
    fixed_template = (
        f"{prefix}Votes for {{name}} ({nominee.code})?\n"
        f"{format_ghs(fee_pesewas)} per vote. Enter number of votes:"
    )
    name = _fit_name_to_budget(fixed_template, nominee.full_name)
    return fixed_template.format(name=name)


def _show_quantity_prompt(session_row, nominee):
    settings = get_settings()

    _set_step(session_row, STEP_AWAITING_QUANTITY, {"nominee_id": nominee.id})
    db.session.commit()

    message = _quantity_message(nominee, settings.vote_fee_pesewas)
    return _ask(session_row.session_id, message, data_type="input", field_type="number")


def _parse_quantity(raw_message):
    """A whole number of at least 1, or None for anything else (including
    "", "abc", "1.5", and negative numbers -- str.isdigit() is False for
    all of those, since it rejects a leading '-' and a '.')."""
    text = (raw_message or "").strip()
    if not text.isdigit():
        return None
    quantity = int(text)
    return quantity if quantity >= 1 else None


def _handle_quantity_entry(session_row, raw_message, now):
    data = session_row.data or {}
    nominee = Nominee.query.filter_by(id=data.get("nominee_id"), is_active=True).first()

    if nominee is None:
        return _show_main_menu_or_closed_message(session_row, now)

    settings = get_settings()

    quantity = _parse_quantity(raw_message)
    if quantity is None:
        message = _quantity_message(
            nominee, settings.vote_fee_pesewas, prefix="Please enter a whole number of at least 1.\n",
        )
        return _ask(session_row.session_id, message, data_type="input", field_type="number")

    try:
        amount_pesewas = calculate_vote_amount(quantity, settings.vote_fee_pesewas)
    except ValueError:
        return _ask(
            session_row.session_id,
            "That number is too large. Please enter a smaller quantity.",
            data_type="input", field_type="number",
        )

    _set_step(session_row, STEP_CONFIRMING, {
        "nominee_id": nominee.id,
        "quantity": quantity,
        "fee_pesewas": settings.vote_fee_pesewas,
        "amount_pesewas": amount_pesewas,
    })
    db.session.commit()

    return _ask(session_row.session_id, _confirm_message(quantity, nominee, amount_pesewas), data_type="confirm")


def _confirm_message(quantity, nominee, amount_pesewas, prefix=""):
    if nominee.category.is_test:
        prefix = TEST_SCREEN_PREFIX + prefix
    vote_count_text = "1 vote" if quantity == 1 else f"{quantity} votes"
    fixed_template = (
        f"{prefix}{vote_count_text} for {{name}} ({nominee.code})\n"
        f"Amount: {format_ghs(amount_pesewas)}\n"
        "Hubtel may add a small charge.\n"
        "1. Confirm\n2. Cancel"
    )
    name = _fit_name_to_budget(fixed_template, nominee.full_name)
    return fixed_template.format(name=name)


# ---------------------------------------------------------------------
# Confirm / cancel
# ---------------------------------------------------------------------

def _handle_confirm_choice(session_row, raw_message, now):
    data = session_row.data or {}
    nominee = Nominee.query.filter_by(id=data.get("nominee_id"), is_active=True).first()
    quantity = data.get("quantity")
    fee_at_confirm = data.get("fee_pesewas")
    amount_at_confirm = data.get("amount_pesewas")
    choice = raw_message.strip()

    if choice == "2":
        _delete_session(session_row.session_id)
        return _release(session_row.session_id, "Vote cancelled.")

    if nominee is None:
        _delete_session(session_row.session_id)
        return _release(session_row.session_id, "Sorry, this nominee is no longer available.")

    if choice != "1":
        message = _confirm_message(quantity, nominee, amount_at_confirm, prefix="Sorry, that's not valid.\n")
        return _ask(session_row.session_id, message, data_type="confirm")

    settings = get_settings()
    if settings.vote_fee_pesewas != fee_at_confirm:
        # The fee changed since the confirm screen was shown -- never
        # silently charge a different amount than what the voter saw.
        # Show the new total and ask again instead of continuing.
        new_amount = calculate_vote_amount(quantity, settings.vote_fee_pesewas)
        _set_step(session_row, STEP_CONFIRMING, {
            "nominee_id": nominee.id,
            "quantity": quantity,
            "fee_pesewas": settings.vote_fee_pesewas,
            "amount_pesewas": new_amount,
        })
        db.session.commit()
        message = _confirm_message(quantity, nominee, new_amount, prefix="The fee has changed.\n")
        return _ask(session_row.session_id, message, data_type="confirm")

    try:
        transaction = create_pending_transaction(
            nominee_id=nominee.id, phone=session_row.phone, quantity=quantity,
            channel="ussd", hubtel_session_id=session_row.session_id, now=now,
        )
    except ValueError:
        # Voting closed (or something else changed) between the confirm
        # screen and now -- end the session instead of crashing.
        _delete_session(session_row.session_id)
        return _release(session_row.session_id, "Sorry, voting is no longer open. Please try again later.")

    _delete_session(session_row.session_id)
    return _add_to_cart(session_row.session_id, transaction, nominee)
