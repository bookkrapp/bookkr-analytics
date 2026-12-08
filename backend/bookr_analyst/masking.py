"""PII masking applied to everything copied out of the source database.

Regex masking catches emails, UPI ids, phone numbers, long digit runs (cards,
IDs) and passport-like codes. It does NOT catch personal names inside free
text — that needs NER/LLM masking (planned for the Friction Finder phase).
"""
import json
import re
from typing import Any

# Each pattern starts only where a run of handle characters starts (the lookbehind), so a long run with no `@` is
# scanned once rather than once per character.
EMAIL = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# A UPI id (VPA): a handle, `@`, and the bank's short name with no dot (john@okaxis, 9876543210@ybl). Run after EMAIL,
# which takes every address with a dotted domain, and before PHONE, so a phone-number handle goes whole.
UPI = re.compile(r"(?<![A-Za-z0-9._-])[A-Za-z0-9._-]{2,}@[A-Za-z][A-Za-z0-9]+\b")
PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
LONG_DIGITS = re.compile(r"(?<!\d)\d{11,19}(?!\d)")
PASSPORT = re.compile(r"\b[A-PR-WYa-pr-wy][1-9]\d\s?\d{4}[1-9]\b")

# JSON keys whose values are always dropped (personal data).
PII_KEYS = {
    "travellers", "travelers", "passengers_detail", "email", "mobile", "phone", "contactEmail",
    "contactPhone", "address", "registeredName", "dob", "dateOfBirth", "passport", "passportNumber",
    "passportNo", "gstInfo", "gstNumber", "deliveryInfo", "firstName", "lastName", "fullName",
    "emails", "contacts", "phoneNumber",
    "pnr", "passengerName", "travellerName", "travelerName", "guestName", "leadGuest", "contactName",
}
# A bare `name` is not here on purpose: it would also drop hotel and airline names from cards.


def _key(k: str) -> str:
    """A key as PII_KEYS is matched: case, `_` and `-` ignored, so `contact_name`, `PNR` and `Phone-Number` are caught."""
    return k.lower().replace("_", "").replace("-", "")


_PII = {_key(k) for k in PII_KEYS}


def mask_text(s: str | None, max_len: int | None = None) -> str | None:
    if not isinstance(s, str):  # None / NaN from pandas
        return None
    s = EMAIL.sub("[email]", s)
    s = UPI.sub("[upi]", s)
    s = PHONE.sub("[phone]", s)
    s = LONG_DIGITS.sub("[number]", s)
    s = PASSPORT.sub("[id]", s)
    if max_len and len(s) > max_len:
        s = s[:max_len] + "…"
    return s


# Bookkr gives every guest a placeholder address on this domain (AuthService); it says nothing about the person.
GUEST_EMAIL_DOMAIN = "anonymous.bookkr.local"


def mask_email(email: str | None) -> str | None:
    """`a•••@gmail.com`: the first character and the domain, nothing else. None for a guest's placeholder address,
    a missing one, or text that isn't an address."""
    if not isinstance(email, str):
        return None
    local, _, domain = email.strip().rpartition("@")
    domain = domain.lower()
    if not local or not domain or domain == GUEST_EMAIL_DOMAIN:
        return None
    return f"{local[0]}•••@{domain}"


def mask_obj(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: ("[redacted]" if isinstance(k, str) and _key(k) in _PII else mask_obj(x)) for k, x in v.items()}
    if isinstance(v, list):
        return [mask_obj(x) for x in v]
    if isinstance(v, str):
        return mask_text(v)
    return v


def mask_json(v: Any) -> str | None:
    """Mask a JSON value (dict/list/str from psycopg) and return it serialised."""
    if v is None or (isinstance(v, float) and v != v):  # None / NaN
        return None
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return json.dumps(mask_text(v))
    return json.dumps(mask_obj(v), ensure_ascii=False, default=str)
