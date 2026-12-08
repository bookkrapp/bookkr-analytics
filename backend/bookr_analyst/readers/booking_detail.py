"""One booking, read live for the booking detail (spec §5.2). Every reader takes the product (flights or hotels) and
the booking id, and finds what it needs through the booking row itself, so the parts don't depend on each other and
can be read at the same time.

Nothing personal is read: the PNR and ticket numbers are only tested or counted, traveller lists only counted, JSON
only as the sub-keys named here, and of the user's email only the first character and the domain (EMAIL_PARTS),
which masking.mask_email turns into `a•••@gmail.com`. Free text (failure reasons, payment errors) is masked.
Amounts are rupees: a flight's `amountPayable` already is; every other amount is paise."""
from __future__ import annotations

from datetime import date

from .. import db
from ..masking import mask_email, mask_text
from . import rupees, rupees_or_none, utc_iso
from .bookings import FLIGHT_TRAVELLERS, HOTEL_GUESTS, PRODUCTS

# PaymentOrder.referenceType and WalletEntry.referenceType of each product.
REFERENCE = {"flights": "FLIGHT", "hotels": "HOTEL"}
FAILURE_REASON_MAX = 1000
PAYMENT_ERROR_MAX = 200
ALSO_IN_CHAT_MAX = 20
EMAIL_PARTS = "left(u.email, 1) AS email_first, split_part(u.email, '@', 2) AS email_domain"
_DIRECTIONS = ("OUTBOUND", "RETURN")


def _table(product: str) -> str:
    return PRODUCTS[product]["table"]


def _booking_sql(product: str) -> str:
    common = f"""id, status::text AS status, {utc_iso('"createdAt"')} AS created_at,
            {utc_iso('"cancelledAt"')} AS cancelled_at, "walletAmount" / 100.0 AS wallet, currency,
            CASE WHEN currency = 'INR' THEN {PRODUCTS[product]['price']} END AS amount,
            "failureReason" AS failure_reason, "chatSessionId" AS chat_session_id"""
    if product == "flights":
        return f"""SELECT {common}, {utc_iso('"ticketedAt"')} AS ticketed_at,
            "providerBookingId" IS NOT NULL AS provider_booking_id_present, "pnr" IS NOT NULL AS pnr_present,
            cardinality("ticketNumbers") AS ticket_count,
            "confirmationEmailSentAt" IS NOT NULL AS confirmation_email_sent,
            "fareSnapshotJson"->>'fareName' AS fare_name,
            CASE WHEN jsonb_typeof("fareSnapshotJson"->'isLcc') = 'boolean'
                 THEN ("fareSnapshotJson"->>'isLcc')::boolean END AS is_lcc,
            {FLIGHT_TRAVELLERS} AS travellers
       FROM "FlightBooking" WHERE id = $id"""
    return f"""SELECT {common}, "tripjackBookingId" IS NOT NULL AS provider_booking_id_present,
            {HOTEL_GUESTS} AS travellers, stay->>'hotelName' AS hotel_name, stay->>'roomName' AS room_name,
            stay->>'checkInDate' AS check_in, stay->>'checkOutDate' AS check_out, "isHold" AS is_hold,
            "refundAmount" / 100.0 AS refund, "cancellationCharge" / 100.0 AS cancellation_charge
       FROM "HotelBookingState" WHERE id = $id"""


# The legs, in Bookkr's order (bookingItinerary.ts): `fareSnapshotJson.tripInfo`, else the early whole-offer
# snapshot's `trips[].segments[]`.
_LEGS_SQL = """SELECT 1 AS src, t.i, 0 AS k, t.leg->>'direction' AS direction, t.leg->>'from' AS origin,
            t.leg->>'to' AS destination, t.leg->>'departureTime' AS departure_time,
            t.leg->>'arrivalTime' AS arrival_time, t.leg->>'airline' AS airline,
            t.leg->>'flightNumber' AS flight_number
       FROM "FlightBooking" f
      CROSS JOIN LATERAL jsonb_array_elements(
              CASE WHEN jsonb_typeof(f."fareSnapshotJson"->'tripInfo') = 'array'
                   THEN f."fareSnapshotJson"->'tripInfo' END) WITH ORDINALITY AS t(leg, i)
      WHERE f.id = $id
     UNION ALL
     SELECT 2, tr.i, s.k, tr.trip->>'direction', s.seg#>>'{departure,iata}', s.seg#>>'{arrival,iata}',
            s.seg#>>'{departure,time}', s.seg#>>'{arrival,time}', s.seg#>>'{marketingCarrier,name}',
            s.seg#>>'{marketingCarrier,flightNumber}'
       FROM "FlightBooking" f
      CROSS JOIN LATERAL jsonb_array_elements(
              CASE WHEN jsonb_typeof(f."fareSnapshotJson"->'tripInfo') IS DISTINCT FROM 'array'
                    AND jsonb_typeof(f."fareSnapshotJson"->'trips') = 'array'
                   THEN f."fareSnapshotJson"->'trips' END) WITH ORDINALITY AS tr(trip, i)
      CROSS JOIN LATERAL jsonb_array_elements(
              CASE WHEN jsonb_typeof(tr.trip->'segments') = 'array' THEN tr.trip->'segments' END)
              WITH ORDINALITY AS s(seg, k)
      WHERE f.id = $id
      ORDER BY 1, 2, 3"""


def _leg(r: dict) -> dict:
    direction = str(r["direction"] or "").upper()
    return {"direction": direction if direction in _DIRECTIONS else "LEG", "from": r["origin"],
            "to": r["destination"], "departure_time": r["departure_time"], "arrival_time": r["arrival_time"],
            "airline": r["airline"], "flight_number": r["flight_number"]}


def _nights(check_in, check_out) -> int | None:
    try:
        return (date.fromisoformat(check_out[:10]) - date.fromisoformat(check_in[:10])).days
    except (TypeError, ValueError):
        return None


def read_booking(con, product: str, booking_id: str) -> dict | None:
    """The booking's summary, its legs (flights) or stay (hotels), and its chat id; None when there is no such
    booking."""
    b = db.one(con, _booking_sql(product), {"id": booking_id})
    if b is None:
        return None
    flight = product == "flights"
    legs = [_leg(r) for r in db.rows(con, _LEGS_SQL, {"id": booking_id}) if r["origin"] or r["destination"]] \
        if flight else []
    amount, wallet = rupees_or_none(b["amount"]), rupees(b["wallet"])
    return {
        "product": product, "id": b["id"], "status": b["status"], "created_at": b["created_at"],
        "ticketed_at": b.get("ticketed_at"), "cancelled_at": b["cancelled_at"],
        "amount_inr": amount, "wallet_inr": wallet, "card_inr": None if amount is None else rupees(amount - wallet),
        "currency": b["currency"], "provider_booking_id_present": b["provider_booking_id_present"],
        "pnr_present": b.get("pnr_present"), "ticket_count": b.get("ticket_count"),
        "confirmation_email_sent": b.get("confirmation_email_sent"),
        "failure_reason": mask_text(b["failure_reason"], FAILURE_REASON_MAX),
        "fare_name": b.get("fare_name"), "is_lcc": b.get("is_lcc"), "travellers": b["travellers"],
        "legs": legs,
        "hotel": None if flight else {
            "hotel_name": b["hotel_name"], "room_name": b["room_name"], "check_in": b["check_in"],
            "check_out": b["check_out"], "nights": _nights(b["check_in"], b["check_out"]), "is_hold": b["is_hold"],
            "refund_inr": rupees_or_none(b["refund"]),
            "cancellation_charge_inr": rupees_or_none(b["cancellation_charge"]),
        },
        "chat_session_id": b["chat_session_id"],
    }


def _orders(product: str) -> str:
    """CTE `orders`: every payment order of the booking, the one it points at (`linked`) and any made for it. A retried
    checkout points at its newest order; an earlier one can still hold a late authorization."""
    return f"""orders AS (
       SELECT o.id, o.status, o.amount, o."razorpayOrderId", o."authorizedAt", o."capturedAt", o."voidedAt",
              o."createdAt", o.id IS NOT DISTINCT FROM b."paymentOrderId" AS linked
         FROM {_table(product)} b
         JOIN payments."PaymentOrder" o
           ON o.id = b."paymentOrderId" OR (o."referenceType"::text = '{REFERENCE[product]}' AND o."referenceId" = b.id)
        WHERE b.id = $id
     )"""


def read_payment(con, product: str, booking_id: str) -> dict:
    """`{order, attempts, refunds}`. The order is the one the booking points at, else the newest made for it (None
    when there is none). Attempts and refunds cover every order of the booking, oldest first."""
    p, orders = {"id": booking_id}, _orders(product)
    order = db.one(con, f"""WITH {orders}
     SELECT status::text AS status, amount / 100.0 AS amount, {utc_iso('"authorizedAt"')} AS authorized_at,
            {utc_iso('"capturedAt"')} AS captured_at, {utc_iso('"voidedAt"')} AS voided_at
       FROM orders ORDER BY linked DESC, "createdAt" DESC LIMIT 1""", p)
    attempts = db.rows(con, f"""WITH {orders}
     SELECT {utc_iso('t."createdAt"')} AS at, t.method, t.status::text AS status, t.amount / 100.0 AS amount,
            t."errorDescription" AS error
       FROM payments."PaymentTransaction" t
      WHERE t."orderId" IN (SELECT id FROM orders)
      ORDER BY t."createdAt", t.id""", p)
    refunds = db.rows(con, f"""WITH {orders}
     SELECT {utc_iso('r."createdAt"')} AS at, r.status::text AS status, r.amount / 100.0 AS amount
       FROM payments."Refund" r
       JOIN payments."PaymentTransaction" t ON t.id = r."transactionId"
      WHERE t."orderId" IN (SELECT id FROM orders)
      ORDER BY r."createdAt", r.id""", p)
    return {
        "order": order and {"status": order["status"], "amount_inr": rupees(order["amount"]),
                            "authorized_at": order["authorized_at"], "captured_at": order["captured_at"],
                            "voided_at": order["voided_at"]},
        "attempts": [{"at": a["at"], "method": a["method"], "status": a["status"], "amount_inr": rupees(a["amount"]),
                      "error": mask_text(a["error"], PAYMENT_ERROR_MAX)} for a in attempts],
        "refunds": [{"at": r["at"], "status": r["status"], "amount_inr": rupees(r["amount"])} for r in refunds],
    }


def read_webhooks(con, product: str, booking_id: str) -> list[dict]:
    """Razorpay's webhook events for the booking's orders, in time order: `[{at, event}]`. A payment event names its
    order; a refund event only its payment, so both are matched. Read through `ops.payment_webhooks` (event, ids,
    status, amount and time; never the payload), from a day before the first order."""
    rows = db.rows(con, f"""WITH {_orders(product)},
     paid AS (SELECT t."razorpayPaymentId" FROM payments."PaymentTransaction" t
               WHERE t."orderId" IN (SELECT id FROM orders))
     SELECT {utc_iso('h.received_at')} AS at, h.event
       FROM ops.payment_webhooks((SELECT min("createdAt") FROM orders) - interval '1 day') h
      WHERE h.razorpay_order_id IN (SELECT "razorpayOrderId" FROM orders)
         OR h.razorpay_payment_id IN (SELECT "razorpayPaymentId" FROM paid)
      ORDER BY h.received_at""", {"id": booking_id})
    return [{"at": r["at"], "event": r["event"]} for r in rows]


def read_wallet(con, product: str, booking_id: str) -> list[dict]:
    """The wallet entries made for the booking (held, then spent or released), oldest first: `[{at, kind, status,
    amount_inr}]`."""
    rows = db.rows(con, f"""SELECT {utc_iso('"createdAt"')} AS at, kind::text AS kind, status::text AS status,
            amount / 100.0 AS amount
       FROM "WalletEntry"
      WHERE "referenceType" = '{REFERENCE[product]}' AND "referenceId" = $id
      ORDER BY "createdAt", id""", {"id": booking_id})
    return [{"at": r["at"], "kind": r["kind"], "status": r["status"], "amount_inr": rupees(r["amount"])} for r in rows]


def _method(u: dict) -> str:
    """The sign-up rule of readers/users.py: a password means email, else Google, else Apple, else other."""
    if u["has_password"]:
        return "email"
    return "google" if u["has_google"] else "apple" if u["has_apple"] else "other"


def read_user(con, product: str, booking_id: str) -> dict | None:
    """Who booked: `{id, id_short, guest, signed_up_at, method, source, masked_email, bookings: {flights, hotels},
    chats}`. `id` is Bookkr's internal account id (not personal data), for the link to all their bookings.
    Method is None for a guest. Bookings are confirmed ones to date, per product; chats are the ones they started.
    The sign-up tests are EXISTS booleans, so passwordHash is only ever tested."""
    u = db.one(con, f"""SELECT u.id, left(u.id, 8) AS id_short, left(u.id, 6) = 'guest_' AS guest,
            {utc_iso('u."createdAt"')} AS signed_up_at,
            EXISTS (SELECT 1 FROM "User" p WHERE p.id = u.id AND p."passwordHash" IS NOT NULL) AS has_password,
            EXISTS (SELECT 1 FROM "UserIdentity" i WHERE i."userId" = u.id AND i.provider = 'GOOGLE') AS has_google,
            EXISTS (SELECT 1 FROM "UserIdentity" i WHERE i."userId" = u.id AND i.provider = 'APPLE') AS has_apple,
            u."signupSource" AS source, {EMAIL_PARTS},
            (SELECT count(*) FROM "FlightBooking" fb
              WHERE fb."userId" = u.id AND {PRODUCTS['flights']['confirmed']})::int AS flights,
            (SELECT count(*) FROM "HotelBookingState" hb
              WHERE hb."userId" = u.id AND {PRODUCTS['hotels']['confirmed']})::int AS hotels,
            (SELECT count(*) FROM "ChatSession" c WHERE c."userId" = u.id)::int AS chats
       FROM "User" u
      WHERE u.id = (SELECT "userId" FROM {_table(product)} WHERE id = $id)""", {"id": booking_id})
    if u is None:
        return None
    first, domain = u["email_first"], u["email_domain"]
    return {"id": u["id"], "id_short": u["id_short"], "guest": bool(u["guest"]), "signed_up_at": u["signed_up_at"],
            "method": None if u["guest"] else _method(u), "source": u["source"],
            "masked_email": mask_email(f"{first}@{domain}") if first and domain else None,
            "bookings": {"flights": u["flights"], "hotels": u["hotels"]}, "chats": u["chats"]}


def read_also_in_chat(con, product: str, booking_id: str) -> list[dict]:
    """The other bookings, flights and hotels, made from the same chat, oldest first: `[{product, id, status}]`.
    Empty when the booking has no chat."""
    chat = f'(SELECT "chatSessionId" FROM {_table(product)} WHERE id = $id)'
    branches = [f"""SELECT '{name}' AS product, id, status::text AS status, "createdAt" AS created
       FROM {_table(name)}
      WHERE "chatSessionId" = {chat}{' AND id <> $id' if name == product else ''}""" for name in PRODUCTS]
    sql = "\n     UNION ALL\n     ".join(branches) + f"\n      ORDER BY created, product, id LIMIT {ALSO_IN_CHAT_MAX}"
    rows = db.rows(con, sql, {"id": booking_id})
    return [{"product": r["product"], "id": r["id"], "status": r["status"]} for r in rows]
