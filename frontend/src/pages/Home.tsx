// Home: the live board. Bookings, sign-ups and tickets follow the range picker; "now" numbers ignore it.
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useApi } from "../api";
import { Card, ErrorBox, KpiC, Loading, TimeLines } from "../components";
import type { Cmp } from "../components";
import { useFilters } from "../filters";
import { fmtINR, fmtNum } from "../format";
import { age } from "./NeedsAction";

const Now = () => <span className="now-tag">now</span>;
/** The API lists at most this many paid-not-booked rows (readers/payments.py LIST_LIMIT). */
const LIST_LIMIT = 20;
const num = (c: Cmp) => (c?.value == null ? 0 : c.value);
/** "Updated 14:32:05": read_at is UTC, shown in IST. */
const updatedAt = (s?: string) =>
  s ? new Date(s).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hourCycle: "h23", hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "";
/** The answer's `range` is the one the request asked for (`rangeParams()`: a preset, or custom from/to). */
export const isFor = (range: any, want: Record<string, string | number>) =>
  want.from ? range?.preset === "custom" && range.from === want.from && range.to === want.to : range?.preset === want.range;

export default function Home() {
  const { rangeParams } = useFilters();
  const nav = useNavigate();
  const { search } = useLocation(); // links keep the range in the address
  const { data, error, loading } = useApi("/api/home", {}, { pollMs: 60000 });
  // slow-ish and cached server-side; its own request so it never holds up the rest of Home
  const svc = useApi("/api/services", {}, { useDays: false, pollMs: 60000 });

  if (error && !data) return <ErrorBox error={error} />;
  if (loading && !data) return <Loading />;
  if (!data) return null;
  // useApi keeps the last answer while a new range loads, and when that request fails: never show one range's
  // numbers under another range's selection.
  if (!isFor(data.range, rangeParams())) return loading || !error ? <Loading /> : <ErrorBox error={error} />;

  const errors: Record<string, string> = data.errors ?? {};
  const { bookings, signups, support, support_now: sn, needs_action: na, live, daily } = data;

  /** A tile whose section couldn't be read: "—", a reason in the title, and a plain sub. */
  const broken = (label: string, section: string) => (
    <div title={errors[section]} key={label}>
      <KpiC label={label} n={null} sub="Couldn't read this" />
    </div>
  );
  const bookingTile = (label: string, kind: "flights" | "hotels") => {
    const b = bookings?.[kind];
    if (!b) return broken(label, "bookings");
    const q = new URLSearchParams(search);
    q.set("product", kind);
    return <KpiC key={label} label={label} n={b.confirmed} fmt={fmtNum} sub={`GBV ${fmtINR(b.gbv?.value)}`}
      onClick={() => nav(`/bookings/bookings?${q}`)} />;
  };
  const signupSub = () => {
    if (errors.signup_methods || !signups.email) return "Breakdown couldn't be read";
    const v = (c: Cmp) => fmtNum(c?.value ?? 0);
    return `Email ${v(signups.email)} · Google ${v(signups.google)} · Apple ${v(signups.apple)} · Guests ${v(signups.guests)}`;
  };

  // Needs action: only lines with something in them
  const pnb = na?.paid_not_booked ?? null;
  const stuck = na?.stuck ?? null;
  const lines: { text: string; to?: string; items?: any[] }[] = [];
  if (pnb?.length) {
    const more = pnb.length >= LIST_LIMIT ? "+" : ""; // a full list may have more: count and ₹ are at least these
    lines.push({ text: `Paid, not booked: ${fmtNum(pnb.length)}${more} (${fmtINR(na.paid_not_booked_inr)}${more})`, items: pnb });
  }
  if (stuck?.length) lines.push({ text: `Paid, stuck at TripJack: ${fmtNum(stuck.length)}`, items: stuck });
  // each item opens its booking (the detail drawer on the Bookings page, every status listed)
  const itemLink = (it: any) => {
    const q = new URLSearchParams(search);
    q.set("status", "all");
    q.set("b", `${String(it.product).toLowerCase() === "hotel" ? "hotels" : "flights"}:${it.booking_id}`);
    return `/bookings/bookings?${q}`;
  };
  if (sn?.over_24h > 0) lines.push({ text: `Tickets waiting over 24 h: ${fmtNum(sn.over_24h)}`, to: `/support${search}` });
  // A check that couldn't be read is said, even when another line shows (money at risk must never vanish silently)
  const naErrors = ["paid_not_booked", "stuck", "support_now"].filter((k) => errors[k]);
  const naNote = naErrors.length > 0 && (
    <div className="muted small" title={naErrors.map((k) => `${k}: ${errors[k]}`).join("\n")}>Couldn't read needs-action <Now /></div>
  );
  const exclErrors = ["excluded_emails", "excluded_domains"].filter((k) => errors[k]);

  // Service line
  const sv = svc.data;
  const bad = sv ? (sv.rows ?? []).filter((r: any) => r.status !== "up") : [];

  // accounts and guests apart (spec 5.1)
  const act = live?.active_now?.accounts, actG = live?.active_now?.guests;
  const ua = live?.users?.accounts, ug = live?.users?.guests;
  const wk = ua?.week, wkG = ug?.week;
  const chart = daily && daily.length >= 2 ? daily : null;

  return (
    <div style={{ display: "grid", gap: 14 }}>
      <div className="muted small">
        {data.range?.label} · Updated {updatedAt(data.read_at)}
      </div>

      <div className="kpis">
        {bookingTile("Flights confirmed", "flights")}
        {bookingTile("Hotels confirmed", "hotels")}
        {signups
          ? <KpiC label="New sign-ups" n={signups.accounts} fmt={fmtNum} sub={signupSub()} onClick={() => nav({ pathname: "/people/signups", search })} />
          : broken("New sign-ups", "signups")}
        {support
          ? <KpiC label="Support tickets raised" n={support.raised} fmt={fmtNum}
              sub={sn
                ? <><Link to={`/support${search}`}>Support →</Link> · Open {fmtNum(sn.open)} · Awaiting reply {fmtNum(sn.awaiting)}{sn.oldest_wait_min != null ? ` (oldest ${age(sn.oldest_wait_min)})` : ""} <Now /></>
                : "Open and waiting counts couldn't be read"} />
          : broken("Support tickets raised", "support")}
      </div>

      {lines.length > 0 && (
        <section className="card" style={{ borderColor: "var(--critical)" }}>
          <div className="card-head"><h2 style={{ color: "var(--bad-text)" }}>Needs action <Now /></h2></div>
          <div style={{ display: "grid", gap: 6 }}>
            {lines.map((l) => l.items ? (
              <details key={l.text}>
                <summary style={{ cursor: "pointer" }}>{l.text}</summary>
                <div style={{ display: "grid", gap: 4, margin: "6px 0 4px 16px" }} className="small">
                  {l.items.map((it: any) => (
                    <Link key={`${it.product}:${it.booking_id}`} to={itemLink(it)}>
                      {it.product}{it.inr != null ? ` · ${fmtINR(it.inr)}` : ""}{it.state || it.status ? ` · ${it.state ?? it.status}` : ""}
                      {it.age_min != null ? ` · ${age(it.age_min)} ago` : ""} →
                    </Link>
                  ))}
                </div>
              </details>
            ) : <div key={l.text}>{l.to ? <Link to={l.to}>{l.text} →</Link> : l.text}</div>)}
            {naNote}
          </div>
        </section>
      )}
      {lines.length === 0 && naNote}

      <Card>
        <div style={{ display: "grid", gap: 8 }}>
          <div>
            {sv ? (
              <span>
                <Link to={`/tech/services${search}`}>{sv.overall?.level === "up" ? "All services OK" : <>{sv.overall?.label}{bad.length ? `: ${bad.map((r: any) => r.name).join(", ")}` : ""}</>} →</Link> <Now />
              </span>
            ) : svc.error ? <span className="muted">Service status unavailable <Now /></span> : <span className="muted">Checking services… <Now /></span>}
          </div>
          <div>
            {live?.active_now
              ? <>Active now: {fmtNum(act?.total)} accounts · {fmtNum(actG?.total)} guests <Now /></>
              : <span className="muted" title={errors.active_now}>Active now: couldn't read this <Now /></span>}
          </div>
          <div>
            {live?.users
              ? <>Today {fmtNum(ua?.today ?? 0)} accounts · {fmtNum(ug?.today ?? 0)} guests (yesterday {fmtNum(ua?.yesterday ?? 0)} accounts · {fmtNum(ug?.yesterday ?? 0)} guests) <Now /></>
              : <span className="muted" title={errors.users}>Today: couldn't read this <Now /></span>}
          </div>
          {(wk || wkG) && (
            <div>
              This week {fmtNum(num(wk))} accounts{wk?.change ? ` (${wk.change} vs the week before)` : ""} · {fmtNum(num(wkG))} guests{wkG?.change ? ` (${wkG.change})` : ""} <Now />
            </div>
          )}
        </div>
      </Card>

      {chart && (
        <Card title="Daily">
          <TimeLines data={chart} x="day" height={220}
            series={[
              { key: "flights", label: "Flights", color: "var(--series-1)" },
              { key: "hotels", label: "Hotels", color: "var(--series-2)" },
              { key: "signups", label: "Sign-ups", color: "var(--series-3)" },
            ]} />
        </Card>
      )}

      <div className="muted small">
        {fmtNum(data.excluded_accounts)} team and test accounts left out
        {exclErrors.length > 0 && (
          <span title={exclErrors.map((k) => `${k}: ${errors[k]}`).join("\n")}> (some exclusions couldn't be applied)</span>
        )}
      </div>
    </div>
  );
}
