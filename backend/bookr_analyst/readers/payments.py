"""Live money checks (ports ops-dashboard/src/queries/payments.js: readPaidNotBooked, readStuck). The payments
service's tables (schema `payments`) and Razorpay's own webhooks are the truth here, never a booking row's copy."""
from .. import db, live
from . import rupees

LIVE_DAYS = 30
STUCK_MINUTES = 30
LIST_LIMIT = 20


def read_paid_not_booked(con, now, excluded) -> list[dict]:
    """Failed bookings of the last 30 days where money is held or taken and was not given back. Held or taken: an
    AUTHORIZED / CAPTURED attempt on the order, or Razorpay saying so in a webhook (a late authorization the
    payments service ignored, as it never moves a FAILED attempt forward). Given back: a refund that did not fail,
    a refund webhook, or the order voided. Also wallet money still held on a failed booking after 30 minutes.
    Oldest first. `[{product, booking_id, payment_id, inr, state, age_min}]`."""
    rows = db.rows(
        con,
        f"""WITH failed AS (
       -- Failed, or a checkout left open over 30 minutes: a Razorpay failure never moves a
       -- hotel booking, and a flight checkout nobody abandoned stays PENDING_BOOK with no
       -- payment recorded. Either can then be authorized late.
       SELECT 'Flight' AS product, 'FLIGHT' AS ref, id, "paymentOrderId", "updatedAt"
         FROM "FlightBooking"
        WHERE (status::text = 'FAILED'
               OR (status::text = 'PENDING_BOOK' AND "paymentTransactionId" IS NULL
                   AND "updatedAt" < $now::timestamp - interval '{STUCK_MINUTES} minutes'))
          AND "createdAt" >= $now::timestamp - interval '{LIVE_DAYS} days' AND {live.not_excluded('"userId"')}
       UNION ALL
       SELECT 'Hotel', 'HOTEL', id, "paymentOrderId", "updatedAt"
         FROM "HotelBookingState"
        WHERE (status::text IN ('FAILED', 'ABORTED')
               OR (status::text IN ('INITIATED', 'ORDER_CREATED')
                   AND "updatedAt" < $now::timestamp - interval '{STUCK_MINUTES} minutes'))
          AND "createdAt" >= $now::timestamp - interval '{LIVE_DAYS} days' AND {live.not_excluded('"userId"')}
     ),
     hooks AS (SELECT * FROM ops.payment_webhooks($now::timestamp - interval '{LIVE_DAYS} days')),
     orders AS (
       -- Every order of the booking: a retried checkout points at its newest order, and the
       -- late authorization can be on an earlier one.
       SELECT f.*, o.id AS order_id, o."razorpayOrderId"
         FROM failed f
         JOIN payments."PaymentOrder" o
           ON o.id = f."paymentOrderId" OR (o."referenceType"::text = f.ref AND o."referenceId" = f.id)
        WHERE o.status::text <> 'VOIDED'
     ),
     money AS (
       SELECT o.product, o.id, o."updatedAt", t."razorpayPaymentId" AS payment_id, t.amount,
              CASE WHEN t.status::text = 'CAPTURED' THEN 'captured' ELSE 'held' END AS state
         FROM orders o JOIN payments."PaymentTransaction" t ON t."orderId" = o.order_id
        WHERE t.status::text IN ('AUTHORIZED', 'CAPTURED')
       UNION ALL
       SELECT o.product, o.id, o."updatedAt", h.razorpay_payment_id, h.amount_paise,
              CASE WHEN h.event = 'payment.captured' THEN 'captured' ELSE 'held' END
         FROM orders o JOIN hooks h ON h.razorpay_order_id = o."razorpayOrderId"
        WHERE h.event IN ('payment.authorized', 'payment.captured')
     ),
     open_money AS (
       SELECT DISTINCT ON (id, payment_id) *
         FROM money m
        WHERE NOT EXISTS (SELECT 1 FROM payments."Refund" r
                            JOIN payments."PaymentTransaction" rt ON rt.id = r."transactionId"
                           WHERE rt."razorpayPaymentId" = m.payment_id AND r.status::text <> 'FAILED')
          AND NOT EXISTS (SELECT 1 FROM hooks rh
                           WHERE rh.event IN ('refund.created', 'refund.processed') AND rh.razorpay_payment_id = m.payment_id)
        ORDER BY id, payment_id, (state = 'captured') DESC
     ),
     wallet AS (
       SELECT f.product, f.id, f."updatedAt", NULL::text AS payment_id, e.amount, 'wallet' AS state
         FROM failed f JOIN "WalletEntry" e ON e."referenceType" = f.ref AND e."referenceId" = f.id
        WHERE e.kind = 'DEBIT' AND e.status = 'HELD' AND e."updatedAt" < $now::timestamp - interval '{STUCK_MINUTES} minutes'
     )
     SELECT product, id AS booking_id, payment_id, amount / 100.0 AS inr, state,
            floor(extract(epoch FROM ($now::timestamp - "updatedAt")) / 60)::int AS age_min
       FROM (SELECT product, id, "updatedAt", payment_id, amount, state FROM open_money
             UNION ALL
             SELECT product, id, "updatedAt", payment_id, amount, state FROM wallet) everything
      ORDER BY age_min DESC, product, booking_id
      LIMIT {LIST_LIMIT}""",
        {"now": now, "excluded": excluded},
    )
    return [{**r, "inr": rupees(r["inr"])} for r in rows]


def read_stuck(con, now, excluded) -> list[dict]:
    """Bookings whose money is held but TripJack has not settled them for over 30 minutes. A flight hold
    (PENDING_PAYMENT) is unpaid, so not stuck. Bounded to bookings of the last 30 days, like paid-not-booked.
    Oldest first. `[{product, booking_id, status, age_min}]`."""
    stale = f"""\"updatedAt\" < $now::timestamp - interval '{STUCK_MINUTES} minutes'
                 AND \"createdAt\" >= $now::timestamp - interval '{LIVE_DAYS} days' AND {live.not_excluded('"userId"')}"""
    return db.rows(
        con,
        f"""SELECT product, booking_id, status, floor(extract(epoch FROM ($now::timestamp - "updatedAt")) / 60)::int AS age_min
       FROM (
         SELECT 'Flight' AS product, id AS booking_id, status::text AS status, "updatedAt"
           FROM "FlightBooking"
          WHERE ((status::text = 'PENDING_BOOK' AND "paymentTransactionId" IS NOT NULL
                  AND coalesce("paymentStatus", '') NOT IN ('FAILED', 'VOIDED'))
                 OR status::text = 'PENDING')
            AND {stale}
         UNION ALL
         SELECT 'Hotel', id, status::text, "updatedAt"
           FROM "HotelBookingState"
          WHERE status::text IN ('AUTHORIZED', 'BOOK_PENDING', 'CAPTURE_PENDING', 'VOID_PENDING')
            AND {stale}
       ) stuck
      ORDER BY age_min DESC, product, booking_id
      LIMIT {LIST_LIMIT}""",
        {"now": now, "excluded": excluded},
    )
