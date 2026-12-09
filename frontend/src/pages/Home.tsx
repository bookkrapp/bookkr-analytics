// Home: the whole business on one page. Bookings, money, people, groups and support follow the range picker; "now"
// numbers and the 7-day sign-ups ignore it. Live: Home is read again every 20, 30 or 60 s (the choice is remembered),
// and a tile whose number changed flashes amber, as on the TV Stats board.
import { ReactNode, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { isFor, useApi } from "../api";
import { BrokenKpi, Card, ErrorBox, FlashScope, KpiC, Loading, NowTag, TimeLines } from "../components";
import type { Cmp } from "../components";
import { useFilters } from "../filters";
import { fmtINR, fmtINRShort, fmtISTClock, fmtNum } from "../format";
import { age } from "./NeedsAction";
import { SignupsWeekChart } from "./signupsWeek";

/** The API lists at most this many paid-not-booked rows (readers/payments.py LIST_LIMIT). */
const LIST_LIMIT = 20;
const LIVE_KEY = "homeLiveSeconds";
const LIVE_CHOICES = [0, 20, 30, 60];
/** A "now" number as a tile: there is nothing to compare it with. */
const nowN = (v: number | null | undefined): Cmp => (v == null ? null : { value: v, prev: null, change: null });
const pct = (v: number) => `${v}%`;

function useLiveSeconds(): [number, (s: number) => void] {
  const [seconds, set] = useState(() => {
    const raw = localStorage.getItem(LIVE_KEY);
    const saved = raw == null ? NaN : Number(raw);
    return LIVE_CHOICES.includes(saved) ? saved : 20;
  });
  return [seconds, (s) => { localStorage.setItem(LIVE_KEY, String(s)); set(s); }];
}

function LiveSwitch({ seconds, onChange }: { seconds: number; onChange: (s: number) => void }) {
  return (
    <div className="live-switch" role="group" aria-label="Live updates">
      <span className={`live-dot${seconds ? " on" : ""}`} aria-hidden />
      <span className="small">{seconds ? "Live" : "Paused"}</span>
      <div className="seg">
        {LIVE_CHOICES.map((c) => (
          <button key={c} type="button" className={c === seconds ? "on" : ""} aria-pressed={c === seconds}
                  title={c ? `Read Home again every ${c} seconds` : "Stop updating"} onClick={() => onChange(c)}>
            {c ? `${c} s` : "Off"}
          </button>
        ))}
      </div>
    </div>
  );
}

/** One area of the business: its title opens the page with the detail. */
function Section({ title, to, children }: { title: string; to: string; children: ReactNode }) {
  return <Card title={<Link to={to} className="sec-link">{title} →</Link>}>{children}</Card>;
}

export default function Home() {
  const { rangeParams } = useFilters();
  const [seconds, setSeconds] = useLiveSeconds();
  const { data, error, loading } = useApi("/api/home", {}, { pollMs: seconds ? seconds * 1000 : undefined });
  // slow-ish and cached server-side; its own request so it never holds up the rest of Home
  const svc = useApi("/api/services", {}, { useDays: false, pollMs: seconds ? Math.max(seconds, 60) * 1000 : undefined });

  let body: ReactNode = null;
  if (error && !data) body = <ErrorBox error={error} />;
  else if (loading && !data) body = <Loading />;
  // useApi keeps the last answer while a new range loads, and when that request fails: never show one range's
  // numbers under another range's selection.
  else if (data && !isFor(data.range, rangeParams())) body = loading || !error ? <Loading /> : <ErrorBox error={error} />;
  else if (data) body = <Board data={data} svc={svc} />;
  const shown = data && isFor(data.range, rangeParams());

  return (
    <div style={{ display: "grid", gap: 14 }}>
      <div className="home-head">
        <div className="muted small">
          {shown && <>{data.range?.label} · Updated {fmtISTClock(data.read_at)}</>}
          {shown && error && <span title={error}> · the last update failed, trying again</span>}
        </div>
        <LiveSwitch seconds={seconds} onChange={setSeconds} />
      </div>
      <FlashScope.Provider value={seconds ? JSON.stringify(rangeParams()) : null}>{body}</FlashScope.Provider>
    </div>
  );
}

function Board({ data, svc }: { data: any; svc: ReturnType<typeof useApi<any>> }) {
  const nav = useNavigate();
  const { search } = useLocation(); // links keep the range in the address
  const errors: Record<string, string> = data.errors ?? {};
  const { bookings: b, signups, support, support_now: sn, needs_action: na, live, daily, payments: p, groups: g,
    funnel: fu } = data;
  const go = (pathname: string, extra?: Record<string, string>) => () => {
    const q = new URLSearchParams(search);
    Object.entries(extra ?? {}).forEach(([k, v]) => q.set(k, v));
    nav({ pathname, search: `?${q}` });
  };

  /** A tile from a section that may have failed: "—" and the reason in its title when it did. */
  const tile = (ok: any, section: string, label: string, n: Cmp, fmt: (v: any) => ReactNode = fmtNum,
                more: { sub?: ReactNode; onClick?: () => void; tone?: "bad" | "warn" | "good" } = {}) =>
    ok ? <KpiC key={label} label={label} n={n} fmt={fmt} {...more} />
      : <BrokenKpi key={label} label={label} why={errors[section]} />;

  const signupSub = () => {
    if (errors.signup_methods || !signups?.email) return "Breakdown couldn't be read";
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
    <div className="muted small" title={naErrors.map((k) => `${k}: ${errors[k]}`).join("\n")}>Couldn't read needs-action <NowTag /></div>
  );
  const exclErrors = ["excluded_emails", "excluded_domains"].filter((k) => errors[k]);

  const sv = svc.data;
  // accounts and guests apart (spec 5.1)
  const act = live?.active_now, ua = live?.users?.accounts, ug = live?.users?.guests;
  const wk = ua?.week;
  const chart = daily && daily.length >= 2 ? daily : null;
  const per100 = (product: "flights" | "hotels", label: string) => {
    const searches = fu?.[`${product === "flights" ? "flight" : "hotel"}_searches`]?.value;
    return tile(fu, "funnel", label, fu?.bookings_per_100?.[product], pct,
      { sub: `bookings per 100 of ${fmtNum(searches)} searches`, onClick: go("/conversion") });
  };

  return (
    <>
      {lines.length > 0 && (
        <section className="card" style={{ borderColor: "var(--critical)" }}>
          <div className="card-head"><h2 style={{ color: "var(--bad-text)" }}>Needs action <NowTag /></h2></div>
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

      <div className="home-grid">
        <Section title="Bookings" to={`/bookings/bookings${search}`}>
          <div className="kpis tight">
            {tile(b, "bookings", "Flights confirmed", b?.flights?.confirmed, fmtNum,
              { sub: `GBV ${fmtINR(b?.flights?.gbv?.value)}`, onClick: go("/bookings/bookings", { product: "flights" }) })}
            {tile(b, "bookings", "Hotels confirmed", b?.hotels?.confirmed, fmtNum,
              { sub: `GBV ${fmtINR(b?.hotels?.gbv?.value)}`, onClick: go("/bookings/bookings", { product: "hotels" }) })}
            {tile(b, "bookings", "Tickets booked", b?.flights?.tickets_booked)}
            {tile(b, "bookings", "Room nights", b?.hotels?.room_nights)}
            {tile(b, "bookings", "Cancelled", b?.all?.cancelled)}
            {tile(b, "bookings", "Failed", b?.all?.failed)}
          </div>
          {chart && (
            <TimeLines data={chart} x="day" height={170} series={[
              { key: "flights", label: "Flights", color: "var(--series-1)" },
              { key: "hotels", label: "Hotels", color: "var(--series-2)" }]} />
          )}
        </Section>

        <Section title="Money & payments" to={`/bookings/payments${search}`}>
          <div className="kpis tight">
            {tile(b, "bookings", "GBV", b?.all?.gbv, fmtINR, { sub: "flights and hotels" })}
            {tile(b, "bookings", "Card / UPI", b?.all?.card, fmtINR)}
            {tile(b, "bookings", "Wallet", b?.all?.wallet, fmtINR)}
            {tile(p, "payments", "Payment success", p?.success_pct, pct,
              { sub: `${fmtNum(p?.succeeded?.value)} of ${fmtNum(p?.attempts?.value)} attempts` })}
            {tile(p, "payments", "Failed payments", p?.failed, fmtNum, { onClick: go("/bookings/payments") })}
          </div>
          {chart && (
            <TimeLines data={chart} x="day" height={170} fmt={fmtINR} yFmt={fmtINRShort}
              series={[{ key: "gbv", label: "GBV", color: "var(--series-3)" }]} />
          )}
        </Section>

        <Section title="Users" to={`/people/signups${search}`}>
          <div className="kpis tight">
            {tile(signups, "signups", "New sign-ups", signups?.accounts, fmtNum, { sub: signupSub(), onClick: go("/people/signups") })}
            {tile(act, "active_now", "Active now", nowN(act?.accounts?.total), fmtNum,
              { sub: <>{fmtNum(act?.guests?.total)} guests <NowTag /></> })}
            {tile(ua, "users", "Active today", nowN(ua?.today), fmtNum,
              { sub: <>yesterday {fmtNum(ua?.yesterday)} · {fmtNum(ug?.today)} guests today <NowTag /></> })}
            {tile(wk, "users", "Active this week", nowN(wk?.value), fmtNum,
              { sub: <>{wk?.change ? `${wk.change} vs the week before · ` : ""}{fmtNum(ug?.week?.value)} guests <NowTag /></>,
                onClick: go("/people/activity") })}
          </div>
          <div className="small muted sec-sub">Sign-ups per day, last 7 days <NowTag /></div>
          <SignupsWeekChart rows={data.signups_7d} why={errors.signups_7d} />
        </Section>

        <Section title="Groups & chats" to={`/groups-live${search}`}>
          <div className="kpis tight">
            {tile(fu, "funnel", "Chats started", fu?.chats, fmtNum, { onClick: go("/conversion") })}
            {tile(g, "groups", "Group chats created", g?.formed, fmtNum, { sub: "a second person joined" })}
            {tile(g, "groups", "Active group members", g?.active_members, fmtNum, { sub: "wrote in a group" })}
            {per100("flights", "Flight search → booking")}
            {per100("hotels", "Hotel search → booking")}
          </div>
        </Section>

        <Section title="Support" to={`/support${search}`}>
          <div className="kpis tight">
            {tile(support, "support", "Tickets raised", support?.raised)}
            {tile(sn, "support_now", "Open now", nowN(sn?.open), fmtNum,
              { sub: <>awaiting reply {fmtNum(sn?.awaiting)}{sn?.oldest_wait_min != null ? ` · oldest ${age(sn.oldest_wait_min)}` : ""} <NowTag /></> })}
            {tile(sn, "support_now", "Waiting over 24 h", nowN(sn?.over_24h), fmtNum,
              { tone: sn?.over_24h > 0 ? "bad" : undefined, sub: <NowTag /> })}
          </div>
        </Section>

        <Section title="Services" to={`/services${search}`}>
          {sv ? (
            <div style={{ display: "grid", gap: 10 }}>
              <div className={`overall ${sv.overall?.level}`}>● {sv.overall?.label} <NowTag /></div>
              <div className="svc-list">
                {(sv.rows ?? []).map((r: any) => (
                  <span key={r.id} className={`svc ${r.status}`} title={r.detail ?? r.status}><i />{r.name}</span>
                ))}
              </div>
            </div>
          ) : svc.error ? <span className="muted">Service status unavailable <NowTag /></span>
            : <span className="muted">Checking services… <NowTag /></span>}
        </Section>
      </div>

      <div className="muted small">
        {fmtNum(data.excluded_accounts)} team and test accounts left out
        {exclErrors.length > 0 && (
          <span title={exclErrors.map((k) => `${k}: ${errors[k]}`).join("\n")}> (some exclusions couldn't be applied)</span>
        )}
      </div>
    </>
  );
}
