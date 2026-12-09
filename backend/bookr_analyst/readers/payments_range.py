"""Razorpay attempts, refunds and failure reasons in a window (ports ops-dashboard/src/queries/payments.js:
readPaymentSuccess, readPaymentReasons). The payments service's tables (schema `payments`) are the truth. An attempt
belongs to the window of its `createdAt`; the account is the order's (`PaymentOrder."userId"`). Amounts there are
paise. A failure description is free text and leaves only through masking.mask_text."""
from .. import db, live
from ..masking import mask_text
from ..ranges import ist_day
from . import rupees, utc_iso
from .bookings import _DAYS

SUCCEEDED = ("AUTHORIZED", "CAPTURED", "REFUNDED", "PARTIALLY_REFUNDED")
METHODS = ("upi", "card", "netbanking")
METHOD_GROUPS = (*METHODS, "other")
STATUS_GROUPS = {"succeeded": "t.status::text IN ('AUTHORIZED', 'CAPTURED', 'REFUNDED', 'PARTIALLY_REFUNDED')",
                 "failed": "t.status::text = 'FAILED'", "pending": "t.status::text = 'PENDING'"}
REASONS_LIMIT = 5
LIST_LIMIT = 50
ERROR_MAX = 200
REFERENCE_PRODUCT = {"FLIGHT": "flights", "HOTEL": "hotels"}

_METHOD = "CASE WHEN lower(t.method) IN ('upi', 'card', 'netbanking') THEN lower(t.method) ELSE 'other' END"
_ATTEMPTS_IN = f"""FROM payments."PaymentTransaction" t
       JOIN payments."PaymentOrder" o ON o.id = t."orderId"
      WHERE {live.in_window('t."createdAt"')} AND {live.not_excluded('o."userId"')}"""


def _params(start, end, excluded, **more) -> dict:
    return {"start": start, "end": end, "excluded": excluded, **more}


def read_payment_numbers(con, start, end, excluded) -> dict:
    """`{attempts, succeeded, failed, pending, success_pct, by_method: {upi|card|netbanking|other: {attempts,
    succeeded}}}`. Attempts are the succeeded and failed ones; pending is counted apart. success_pct is one decimal
    (0 with no attempts)."""
    rows = db.rows(
        con,
        f"""SELECT {_METHOD} AS method,
            count(*) FILTER (WHERE {STATUS_GROUPS['succeeded']})::int AS succeeded,
            count(*) FILTER (WHERE {STATUS_GROUPS['failed']})::int AS failed,
            count(*) FILTER (WHERE {STATUS_GROUPS['pending']})::int AS pending
       {_ATTEMPTS_IN}
      GROUP BY 1""",
        _params(start, end, excluded),
    )
    by_method = {m: {"attempts": 0, "succeeded": 0} for m in METHOD_GROUPS}
    totals = {"attempts": 0, "succeeded": 0, "failed": 0, "pending": 0}
    for r in rows:
        by_method[r["method"]] = {"attempts": r["succeeded"] + r["failed"], "succeeded": r["succeeded"]}
        totals["attempts"] += r["succeeded"] + r["failed"]
        totals["succeeded"] += r["succeeded"]
        totals["failed"] += r["failed"]
        totals["pending"] += r["pending"]
    pct = round(totals["succeeded"] / totals["attempts"] * 100, 1) if totals["attempts"] else 0.0
    return {**totals, "success_pct": pct, "by_method": by_method}


def read_payment_reasons(con, start, end, excluded) -> list[dict]:
    """The 5 most common reasons Razorpay gave for failed attempts: `[{label, count}]`, masked."""
    rows = db.rows(
        con,
        f"""SELECT coalesce(nullif(trim(t."errorDescription"), ''), 'No reason given') AS label, count(*)::int AS count
       {_ATTEMPTS_IN} AND {STATUS_GROUPS['failed']}
      GROUP BY 1
      ORDER BY 2 DESC, 1
      LIMIT {REASONS_LIMIT}""",
        _params(start, end, excluded),
    )
    return [{"label": mask_text(r["label"], ERROR_MAX), "count": r["count"]} for r in rows]


def read_refunds(con, start, end, excluded) -> dict:
    """Refunds made in the window: `{count, inr, by_status: {status: count}}`. `count` and `inr` are the refunds that
    didn't fail (money given back or on its way, as readers/payments.py's "given back"); `by_status` counts every
    refund, failed ones included. A refund's account is its order's."""
    rows = db.rows(
        con,
        f"""SELECT r.status::text AS status, count(*)::int AS n, coalesce(sum(r.amount), 0) / 100.0 AS inr
       FROM payments."Refund" r
       JOIN payments."PaymentTransaction" t ON t.id = r."transactionId"
       JOIN payments."PaymentOrder" o ON o.id = t."orderId"
      WHERE {live.in_window('r."createdAt"')} AND {live.not_excluded('o."userId"')}
      GROUP BY 1""",
        _params(start, end, excluded),
    )
    given = [r for r in rows if r["status"] != "FAILED"]
    return {"count": sum(r["n"] for r in given), "inr": rupees(sum(float(r["inr"]) for r in given)),
            "by_status": {r["status"]: r["n"] for r in rows}}


def read_daily_payments(con, start, end, excluded) -> list[dict]:
    """One row per IST day from `start` to `end`, zeros included: `[{day, attempts, succeeded}]`."""
    rows = db.rows(
        con,
        f"""WITH {_DAYS},
     a AS (
       SELECT {ist_day('t."createdAt"')} AS day,
              count(*) FILTER (WHERE {STATUS_GROUPS['succeeded']} OR {STATUS_GROUPS['failed']})::int AS attempts,
              count(*) FILTER (WHERE {STATUS_GROUPS['succeeded']})::int AS succeeded
         {_ATTEMPTS_IN}
        GROUP BY 1
     )
     SELECT to_char(days.day, 'YYYY-MM-DD') AS day, coalesce(a.attempts, 0) AS attempts,
            coalesce(a.succeeded, 0) AS succeeded
       FROM days LEFT JOIN a ON a.day = days.day
      ORDER BY days.day""",
        _params(start, end, excluded),
    )
    return [{"day": r["day"], "attempts": r["attempts"], "succeeded": r["succeeded"]} for r in rows]


def read_payment_list(con, start, end, excluded, method: str | None, status: str | None, offset: int) -> dict:
    """One page (50, newest first) of attempts: `{rows: [{at, method, status, amount_inr, error, product,
    booking_id}], total}`. `method` is upi, card, netbanking or other; `status` succeeded, failed or pending (None =
    any). The booking is found through the order's referenceType/referenceId; the error is masked."""
    if (method is not None and method not in METHOD_GROUPS) or (status is not None and status not in STATUS_GROUPS):
        raise ValueError(f"unknown method or status: {method!r}, {status!r}")
    where = ""
    if method:
        where += f" AND {_METHOD} = '{method}'"
    if status:
        where += f" AND {STATUS_GROUPS[status]}"
    rows = db.rows(
        con,
        f"""WITH b AS (
       SELECT t.id, t."createdAt" AS created, {utc_iso('t."createdAt"')} AS at, {_METHOD} AS method,
              t.status::text AS status, t.amount / 100.0 AS amount, t."errorDescription" AS error,
              o."referenceType"::text AS reference_type, o."referenceId" AS booking_id
         {_ATTEMPTS_IN}{where}
     ),
     page AS (SELECT * FROM b ORDER BY created DESC, id LIMIT {LIST_LIMIT} OFFSET $offset)
     SELECT t.total, page.*
       FROM (SELECT count(*)::int AS total FROM b) t
       LEFT JOIN page ON TRUE
      ORDER BY page.created DESC, page.id""",
        _params(start, end, excluded, offset=offset),
    )
    return {"rows": [_list_row(r) for r in rows if r["id"] is not None], "total": rows[0]["total"] if rows else 0}


def _list_row(r: dict) -> dict:
    status = r["status"]
    group = "succeeded" if status in SUCCEEDED else status.lower() if status in ("FAILED", "PENDING") else status
    product = REFERENCE_PRODUCT.get(r["reference_type"])
    return {"at": r["at"], "method": r["method"], "status": group, "amount_inr": rupees(r["amount"]),
            "error": mask_text(r["error"], ERROR_MAX), "product": product,
            "booking_id": r["booking_id"] if product else None}
