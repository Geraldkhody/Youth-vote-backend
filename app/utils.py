def normalize_phone(phone):
    """Turn a Ghanaian phone number into the stored format: 233XXXXXXXXX.

    Accepts three input formats:
      - 0XXXXXXXXX     (10 digits, starts with 0)
      - 233XXXXXXXXX   (12 digits, starts with 233)
      - +233XXXXXXXXX  (starts with +233)

    Returns the normalised number as a string, or None if the input doesn't
    match any of those formats.
    """
    if not phone:
        return None

    phone = phone.strip()

    if phone.startswith("+233"):
        phone = phone[1:]

    if phone.startswith("0") and len(phone) == 10 and phone.isdigit():
        return "233" + phone[1:]

    if phone.startswith("233") and len(phone) == 12 and phone.isdigit():
        return phone

    return None


def mask_phone_last4(phone):
    """Mask a phone number down to its last 4 digits, e.g.
    "233241234567" -> "********4567". Used by the read-only viewer role,
    which must never be sent a full phone number."""
    if not phone or len(phone) <= 4:
        return phone
    return "*" * (len(phone) - 4) + phone[-4:]
