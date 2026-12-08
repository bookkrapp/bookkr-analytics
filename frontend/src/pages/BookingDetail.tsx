// One booking, opened from the list, a chat or a payment row: a drawer on desktop, full screen on a phone.
// Reads GET /api/bookings/{flights|hotels}/{id}; a part that couldn't be read arrives as null and shows "—".
import { Fragment, ReactNode, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { getJSON } from "../api";
import { ErrorBox, Loading, Table } from "../components";
import { fmtIST, fmtINR, fmtNum } from "../format";

export const NO_CHAT = "No chat recorded for this booking (made before Aug 2026, outside chat, or a web retry)";
const dash = (v: ReactNode) => (v === null || v === undefined || v === "" ? "—" : v);
const yn = (v: boolean | null | undefined) => (v == null ? "—" : v ? "yes" : "no");
/** Airport-local time as written by the airline ("2026-12-22T21:25"), shown without a time zone. */
const local = (s?: string | null) => {
  if (!s) return "—";
  const m = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?/.exec(s);
  const mon = m && ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][+m[2] - 1];
  if (!m || !mon) return s;
  return `${m[3]} ${mon}${m[4] ? ` ${m[4]}:${m[5]}` : ""}`;
};
const label = (s?: string | null) => (s ? s.replace(/_/g, " ").toLowerCase() : "—");

function Sec({ title, children }: { title: string; children: ReactNode }) {
  return <section className="detail-sec"><h3>{title}</h3>{children}</section>;
}
function KV({ rows }: { rows: [string, ReactNode][] }) {
  return <dl className="kv">{rows.map(([k, v]) => <Fragment key={k}><dt>{k}</dt><dd>{dash(v)}</dd></Fragment>)}</dl>;
}

type Ev = { at: string | null; text: string };

export function BookingDetail({ product, id, onClose, onOpen }: {
  product: string; id: string; onClose: () => void; onOpen: (product: string, id: string) => void;
}) {
  const [d, setD] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    setD(null); setErr(null);
    getJSON(`/api/bookings/${encodeURIComponent(product)}/${encodeURIComponent(id)}`)
      .then((x) => alive && setD(x)).catch((e) => alive && setErr(e.message));
    return () => { alive = false; };
  }, [product, id]);
  const box = useRef<HTMLElement>(null);
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    box.current?.focus();
    return () => { if (opener?.isConnected) opener.focus(); };
  }, []);
  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [onClose]);

  return (
    <div className="drawer-back" onClick={onClose}>
      <aside ref={box} tabIndex={-1} aria-modal="true" className="drawer full" onClick={(e) => e.stopPropagation()} role="dialog" aria-label="Booking detail">
        <div className="drawer-head">
          <h2>{product === "hotels" ? "Hotel booking" : "Flight booking"}</h2>
          <button className="btn" onClick={onClose}>Close</button>
        </div>
        {err ? <ErrorBox error={err} /> : !d ? <Loading /> : <Body d={d} product={product} onOpen={onOpen} />}
      </aside>
    </div>
  );
}

function Body({ d, product, onOpen }: { d: any; product: string; onOpen: (p: string, id: string) => void }) {
  const b = d.booking, pay = d.payment ?? {}, u = d.user;
  const errors: Record<string, string> = d.errors ?? {};
  const failed = Object.keys(errors);
  if (!b) return <div className="muted">Couldn't read this booking{failed.length ? `: ${errors.booking ?? failed.join(", ")}` : ""}.</div>;
  const hotel = product === "hotels";

  const events: Ev[] = [];
  const o = pay.order;
  if (o) {
    events.push({ at: o.authorized_at, text: `Order ${label(o.status)}: authorised ${fmtINR(o.amount_inr)}` });
    if (o.captured_at) events.push({ at: o.captured_at, text: "Payment captured" });
    if (o.voided_at) events.push({ at: o.voided_at, text: "Payment voided" });
  }
  (pay.attempts ?? []).forEach((a: any) => events.push({
    at: a.at, text: `Attempt by ${a.method ?? "—"}: ${label(a.status)}, ${fmtINR(a.amount_inr)}${a.error ? ` (${a.error})` : ""}` }));
  (pay.refunds ?? []).forEach((r: any) => events.push({ at: r.at, text: `Refund ${label(r.status)}: ${fmtINR(r.amount_inr)}` }));
  (pay.wallet ?? []).forEach((w: any) => events.push({ at: w.at, text: `Wallet ${label(w.kind)} ${label(w.status)}: ${fmtINR(w.amount_inr)}` }));
  (pay.webhooks ?? []).forEach((w: any) => events.push({ at: w.at, text: `Webhook: ${w.event}` }));
  events.sort((a, c) => (a.at ?? "").localeCompare(c.at ?? ""));
  const payMissing = !o && pay.attempts == null && pay.webhooks == null;

  return (
    <div>
      {failed.length > 0 && (
        <div className="muted small" style={{ marginBottom: 8 }} title={failed.map((k) => `${k}: ${errors[k]}`).join("\n")}>
          Couldn't read: {failed.join(", ")}
        </div>
      )}
      <Sec title="Summary">
        <KV rows={[
          ["Status", label(b.status)],
          ["Created", fmtIST(b.created_at)],
          ...(hotel ? [] : [["Ticketed", fmtIST(b.ticketed_at)] as [string, ReactNode]]),
          ["Cancelled", b.cancelled_at ? fmtIST(b.cancelled_at) : null],
          ["Amount", b.amount_inr == null ? (b.currency && b.currency !== "INR" ? `${b.currency} (not INR)` : null) : fmtINR(b.amount_inr)],
          ["Wallet", fmtINR(b.wallet_inr)],
          ["Card / UPI", b.card_inr == null ? null : fmtINR(b.card_inr)],
          ["Travellers", b.travellers == null ? null : fmtNum(b.travellers)],
          ...(hotel ? [] : [
            ["PNR recorded", yn(b.pnr_present)] as [string, ReactNode],
            ["Tickets", b.ticket_count == null ? null : fmtNum(b.ticket_count)] as [string, ReactNode],
            ["Confirmation email sent", yn(b.confirmation_email_sent)] as [string, ReactNode],
          ]),
          ["Failure reason", b.failure_reason],
        ]} />
      </Sec>

      {hotel ? (
        <Sec title="Stay">
          {b.hotel ? (
            <KV rows={[
              ["Hotel", b.hotel.hotel_name], ["Room", b.hotel.room_name],
              ["Check-in", local(b.hotel.check_in)], ["Check-out", local(b.hotel.check_out)],
              ["Nights", b.hotel.nights], ["Hold", yn(b.hotel.is_hold)],
              ["Refund", b.hotel.refund_inr == null ? null : fmtINR(b.hotel.refund_inr)],
              ["Cancellation charge", b.hotel.cancellation_charge_inr == null ? null : fmtINR(b.hotel.cancellation_charge_inr)],
            ]} />
          ) : <div className="muted">—</div>}
        </Sec>
      ) : (
        <Sec title="Flights">
          <Table cards empty="—" rows={b.legs ?? []} cols={[
            { key: "direction", label: "Direction", render: (r) => label(r.direction) },
            { key: "route", label: "Route", render: (r) => `${r.from ?? "—"} → ${r.to ?? "—"}` },
            { key: "departure_time", label: "Departs (local)", render: (r) => local(r.departure_time) },
            { key: "arrival_time", label: "Arrives (local)", render: (r) => local(r.arrival_time) },
            { key: "airline", label: "Airline" },
            { key: "flight_number", label: "Flight" },
          ]} />
        </Sec>
      )}

      <Sec title="Payment timeline">
        {payMissing ? <div className="muted">—</div> : events.length === 0 ? <div className="muted">No payment records.</div> : (
          <Table cards rows={events.map((e, i) => ({ ...e, id: i }))} cols={[
            { key: "at", label: "Time", render: (r) => fmtIST(r.at) },
            { key: "text", label: "Event", render: (r) => <span className="wrap">{r.text}</span> },
          ]} />
        )}
      </Sec>

      <Sec title="User">
        {u ? (
          <>
            <KV rows={[
              ["Email", u.masked_email], ["Account", u.guest ? "guest" : "account"],
              ["Signed up", fmtIST(u.signed_up_at)], ["Method", u.method], ["Source", u.source],
              ["Confirmed flights", u.bookings?.flights == null ? null : fmtNum(u.bookings.flights)],
              ["Confirmed hotels", u.bookings?.hotels == null ? null : fmtNum(u.bookings.hotels)],
              ["Chats", u.chats == null ? null : fmtNum(u.chats)],
            ]} />
            {u.id && <div style={{ marginTop: 6 }}>
              <Link to={`/bookings/bookings?user=${encodeURIComponent(u.id)}&status=confirmed`}>All their confirmed bookings</Link>
            </div>}
          </>
        ) : <div className="muted">—</div>}
      </Sec>

      <Sec title="Chat">
        {d.chat_session_id
          ? <Link className="btn" to={`/chats/${encodeURIComponent(d.chat_session_id)}`}>Open chat</Link>
          : <div className="muted">{NO_CHAT}</div>}
        {d.chat_session_id && (d.also_in_chat ?? []).length > 0 && (
          <div style={{ marginTop: 8 }}>
            <div className="muted small">Also booked in this chat</div>
            {(d.also_in_chat as any[]).map((x) => (
              <div key={x.product + x.id}>
                <button className="link-btn" onClick={() => onOpen(x.product, x.id)}>
                  {x.product === "hotels" ? "Hotel" : "Flight"} · {label(x.status)}
                </button>
              </div>
            ))}
          </div>
        )}
      </Sec>
    </div>
  );
}
