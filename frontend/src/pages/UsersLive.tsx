// Users, read live from Bookkr's database: sign-ups and sources, activity and retention, wallet and referrals.
// Every request follows the range at the top. Retention and behaviour load when their section is opened.
import { ReactNode, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useApi } from "../api";
import { Bars, Card, Empty, ErrorBox, KpiC, Loading, Table, TimeLines } from "../components";
import type { Cmp } from "../components";
import { useFilters } from "../filters";
import { fmtDateTime, fmtINR, fmtNum } from "../format";
import { PageHeader, useSub } from "../nav";

/** The answer's `range` is the one the request asked for (see Home). */
const isFor = (range: any, want: Record<string, string | number>) =>
  want.from ? range?.preset === "custom" && range.from === want.from && range.to === want.to : range?.preset === want.range;
const updatedAt = (s?: string) =>
  s ? new Date(s).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hourCycle: "h23", hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "";
const val = (c: Cmp) => c?.value ?? 0;
const pct = (n: number, d: number) => (d ? `${Math.round((100 * n) / d)}%` : "—");

/** A section that failed: "Couldn't read this", the reason as the title. */
const Broken = ({ why }: { why?: string }) => <div className="muted" title={why}>Couldn't read this</div>;

function Section({ title, data, why, children, right }: { title: string; data: any; why?: string; children: ReactNode; right?: ReactNode }) {
  return (
    <Card title={title} right={right}>
      {data == null ? <Broken why={why} /> : children}
    </Card>
  );
}

/** Rows of {label, n} as a small table. */
const CountList = ({ rows, head }: { rows: any[]; head: string }) => (
  <Table cards rows={rows} empty="Nothing in this range."
    cols={[{ key: "label", label: head }, { key: "n", label: "Visits", num: true, render: (r) => fmtNum(r.n) }]} />
);

function useRangeData(path: string, extra: Record<string, any> = {}) {
  const { rangeParams } = useFilters();
  const q = useApi(path, extra);
  const fresh = q.data && isFor(q.data.range, rangeParams());
  return { ...q, fresh: !!fresh };
}

function Shell({ q, children }: { q: ReturnType<typeof useRangeData>; children: (d: any) => ReactNode }) {
  if (q.error && !q.data) return <ErrorBox error={q.error} />;
  if (q.loading && !q.data) return <Loading />;
  if (!q.data) return null;
  if (!q.fresh) return q.loading || !q.error ? <Loading /> : <ErrorBox error={q.error} />;
  return (
    <div style={{ display: "grid", gap: 14 }}>
      <div className="muted small">{q.data.range?.label} · Updated {updatedAt(q.data.read_at)} · {fmtNum(q.data.excluded_accounts)} team and test accounts left out</div>
      {children(q.data)}
    </div>
  );
}

// ---- Sign-ups & sources ----

function Signups() {
  const q = useRangeData("/api/users/signups");
  return (
    <Shell q={q}>{(d) => {
      const e: Record<string, string> = d.errors ?? {};
      const n = d.numbers;
      const tile = (label: string, c: Cmp, sub?: ReactNode) =>
        n ? <KpiC key={label} label={label} n={c} fmt={fmtNum} sub={sub} /> : <div key={label} title={e.numbers}><KpiC label={label} n={null} sub="Couldn't read this" /></div>;
      return (
        <>
          <div className="kpis">
            {tile("New accounts", n?.accounts)}
            {tile("Email", n?.email)}
            {tile("Google", n?.google)}
            {tile("Apple", n?.apple)}
            {tile("Other", n?.other)}
            {tile("With a phone number", n?.with_phone)}
            {tile("Guests started", n?.guests)}
            <div title={e.last_30_min}>
              <KpiC label="Joined in the last 30 minutes" n={d.last_30_min == null ? null : { value: d.last_30_min, prev: null, change: null }}
                    fmt={fmtNum} sub={d.last_30_min == null ? "Couldn't read this" : <span className="now-tag">now</span>} />
            </div>
          </div>
          <Section title="Accounts and guests per day" data={d.daily} why={e.daily}>
            {d.daily?.length >= 2
              ? <TimeLines data={d.daily} x="day" height={220} series={[
                  { key: "accounts", label: "Accounts", color: "var(--series-1)" },
                  { key: "guests", label: "Guests", color: "var(--series-2)" }]} />
              : <Empty text="Pick a longer range to see a chart." />}
          </Section>
          <div className="grid g2">
            <Section title="Sign-ups by source" data={d.by_signup_source} why={e.by_signup_source}>
              <Table cards rows={d.by_signup_source ?? []} empty="No sign-ups in this range."
                cols={[{ key: "label", label: "Source" }, { key: "n", label: "Accounts", num: true, render: (r) => fmtNum(r.n) }]} />
            </Section>
            <Section title="Visitors by source" data={d.visitors} why={e.visitors}>
              <Table cards rows={d.visitors ?? []} empty="No visits in this range."
                cols={[{ key: "source", label: "Source" },
                  { key: "visitors", label: "Visitors", num: true, render: (r) => fmtNum(r.visitors) },
                  { key: "visits", label: "Visits", num: true, render: (r) => fmtNum(r.visits) }]} />
            </Section>
          </div>
          <div className="grid g2">
            <Section title="Top referrers" data={d.referrers} why={e.referrers}><CountList rows={d.referrers ?? []} head="Referrer" /></Section>
            <Section title="Top landing pages" data={d.landing} why={e.landing}><CountList rows={d.landing ?? []} head="Page" /></Section>
          </div>
          <Section title="Campaigns" data={d.campaigns} why={e.campaigns}>
            <div className="muted small" style={{ marginBottom: 6 }}>New accounts by the campaign of their first attributed visit, and how many have booked since.</div>
            <Table cards rows={d.campaigns ?? []} empty="No campaign sign-ups in this range."
              cols={[{ key: "campaign", label: "Campaign" },
                { key: "signups", label: "Sign-ups", num: true, render: (r) => fmtNum(r.signups) },
                { key: "booked", label: "Booked", num: true, render: (r) => `${fmtNum(r.booked)} (${pct(r.booked, r.signups)})` }]} />
          </Section>
          <Section title="Latest 10 sign-ups" data={d.latest} why={e.latest} right={<span className="now-tag">now</span>}>
            <Table cards rows={d.latest ?? []} empty="No recent sign-ups."
              cols={[{ key: "at", label: "When", render: (r) => fmtDateTime(r.at) },
                { key: "masked_email", label: "Email" }, { key: "method", label: "Method" },
                { key: "source", label: "Source" }, { key: "platform", label: "Platform" }]} />
          </Section>
        </>
      );
    }}</Shell>
  );
}

// ---- Activity & retention ----

function Activity() {
  const q = useRangeData("/api/users/activity");
  const [plat, setPlat] = useState<"all" | "web" | "app">("all");
  const [open, setOpen] = useState<"" | "retention" | "behaviour">("");
  return (
    <Shell q={q}>{(d) => {
      const e: Record<string, string> = d.errors ?? {};
      const a = d.active, now = d.now, ret = d.returning, st = d.stayed;
      const people = (label: string, who: "accounts" | "guests") =>
        a ? <KpiC label={label} n={a[who].total} fmt={fmtNum} sub={`Web ${fmtNum(val(a[who].web))} · App ${fmtNum(val(a[who].app))}`} />
          : <div title={e.active}><KpiC label={label} n={null} sub="Couldn't read this" /></div>;
      const rate = (who: "accounts" | "guests") => {
        const r = ret?.[who];
        return r ? <KpiC label={`Returning (${who})`} n={{ value: val(r.came_back), prev: null, change: null }} fmt={(v) => `${fmtNum(v)} of ${fmtNum(val(r.active))}`}
                         sub={`${pct(val(r.came_back), val(r.active))} used Bookkr on a later day than their first`} />
          : <div title={e.returning}><KpiC label={`Returning (${who})`} n={null} sub="Couldn't read this" /></div>;
      };
      const stayed = (who: "accounts" | "guests") => {
        const r = st?.[who];
        return r ? <KpiC label={`Stayed (${who})`} n={{ value: val(r.stayed), prev: null, change: null }} fmt={(v) => `${fmtNum(v)} of ${fmtNum(val(r.cohort))}`}
                         sub={`${pct(val(r.stayed), val(r.cohort))} of the period before came back`} />
          : <div title={e.stayed}><KpiC label={`Stayed (${who})`} n={null} sub="Couldn't read this" /></div>;
      };
      const key = (who: "accounts" | "guests") => (plat === "all" ? who : `${who}_${plat}`);
      return (
        <>
          <div className="kpis">
            {people("Active accounts", "accounts")}
            {people("Active guests", "guests")}
            {rate("accounts")}{rate("guests")}
            {stayed("accounts")}{stayed("guests")}
          </div>
          <Card title="Active now" right={<span className="now-tag">now</span>}>
            {now == null ? <Broken why={e.now} /> : (
              <div style={{ display: "grid", gap: 6 }}>
                <div>Accounts: today {fmtNum(now.accounts.today)} · yesterday {fmtNum(now.accounts.yesterday)} · this week {fmtNum(val(now.accounts.week))}{now.accounts.week?.change ? ` (${now.accounts.week.change} vs the week before)` : ""}</div>
                <div>Guests: today {fmtNum(now.guests.today)} · yesterday {fmtNum(now.guests.yesterday)} · this week {fmtNum(val(now.guests.week))}{now.guests.week?.change ? ` (${now.guests.week.change})` : ""}</div>
              </div>
            )}
          </Card>
          {d.range?.preset !== "today" && d.range?.preset !== "yesterday" && (
            <Section title="Daily active people" data={d.daily} why={e.daily}
              right={<div className="seg">{(["all", "web", "app"] as const).map((p) => (
                <button key={p} className={plat === p ? "on" : ""} onClick={() => setPlat(p)}>{p === "all" ? "All" : p === "web" ? "Web" : "App"}</button>))}</div>}>
              {d.daily?.length >= 2
                ? <TimeLines data={d.daily.map((r: any) => ({ day: r.day, accounts: r[key("accounts")], guests: r[key("guests")] }))} x="day" height={220}
                    series={[{ key: "accounts", label: "Accounts", color: "var(--series-1)" }, { key: "guests", label: "Guests", color: "var(--series-2)" }]} />
                : <Empty text="Pick a longer range to see a chart." />}
            </Section>
          )}
          <div className="seg">
            <button className={open === "retention" ? "on" : ""} onClick={() => setOpen(open === "retention" ? "" : "retention")}>Retention</button>
            <button className={open === "behaviour" ? "on" : ""} onClick={() => setOpen(open === "behaviour" ? "" : "behaviour")}>Behaviour</button>
          </div>
          {open === "retention" && <Retention />}
          {open === "behaviour" && <Behaviour />}
        </>
      );
    }}</Shell>
  );
}

function Retention() {
  const q = useApi("/api/users/activity", { part: "retention" }, { useDays: false });
  if (q.error && !q.data) return <ErrorBox error={q.error} />;
  if (q.loading && !q.data) return <Loading />;
  const r = q.data?.retention;
  if (!r) return <Card title="Retention"><Broken why={q.data?.errors?.retention} /></Card>;
  const weeks = Array.from({ length: 7 }, (_, i) => i + 1);
  const shade = (v: number | null) => (v == null ? undefined : { background: `color-mix(in srgb, var(--series-1) ${Math.min(80, v * 1.6)}%, transparent)` });
  return (
    <Card title="Retention" right={<span className="muted small">New accounts of the last 8 weeks (the range doesn't apply)</span>}>
      <div className="kpis">
        <KpiC label="Came back within 7 days" n={{ value: r.came_back_7d_pct, prev: null, change: null }} fmt={(v) => `${v}%`} sub={`of ${fmtNum(r.came_back_7d_base)} accounts`} />
        <KpiC label="Came back within 30 days" n={{ value: r.came_back_30d_pct, prev: null, change: null }} fmt={(v) => `${v}%`} sub={`of ${fmtNum(r.came_back_30d_base)} accounts`} />
        <KpiC label="Median days between active days" n={r.median_gap_days == null ? null : { value: r.median_gap_days, prev: null, change: null }} fmt={(v) => String(v)} />
      </div>
      <div className="table-wrap"><div className="table-scroll">
        <table className="heat">
          <thead><tr><th>Sign-up week</th><th className="num">Accounts</th>{weeks.map((w) => <th key={w} className="num">Week {w}</th>)}</tr></thead>
          <tbody>
            {r.cohorts.map((c: any) => (
              <tr key={c.week}>
                <td>{c.week}</td><td className="num">{fmtNum(c.size)}</td>
                {weeks.map((w) => <td key={w} className="cell" style={shade(c[`w${w}`])}>{c[`w${w}`] == null ? "" : `${c[`w${w}`]}%`}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div></div>
      <h3 style={{ marginTop: 14 }}>How many days people were active (last 8 weeks)</h3>
      {r.days_active_histogram == null ? <Broken why={q.data?.errors?.retention_days} /> : <Bars data={r.days_active_histogram} x="label" height={200} series={[{ key: "users", label: "Accounts", color: "var(--series-1)" }]} />}
    </Card>
  );
}

function Behaviour() {
  const nav = useNavigate();
  const { rangeParams } = useFilters();
  const q = useApi("/api/users/activity", { part: "behaviour" });
  if (q.error && !q.data) return <ErrorBox error={q.error} />;
  if (q.loading && !q.data) return <Loading />;
  // useApi keeps the last answer while a new range loads: never show one range's numbers under another's selection
  if (q.data && !isFor(q.data.range, rangeParams())) return q.loading || !q.error ? <Loading /> : <ErrorBox error={q.error} />;
  const b = q.data?.behaviour;
  if (!b) return <Card title="Behaviour"><Broken why={q.data?.errors?.behaviour} /></Card>;
  return (
    <>
      <Card title="Behaviour by chat number" right={<span className="muted small">Chats started in this range, accounts only</span>}>
        <Table cards rows={b.by_chat_number} empty="No chats in this range."
          cols={[{ key: "label", label: "Chat" }, { key: "chats", label: "Chats", num: true, render: (r) => fmtNum(r.chats) },
            { key: "searched_pct", label: "Searched", num: true, render: (r) => (r.searched_pct == null ? "—" : `${r.searched_pct}%`) },
            { key: "booked_pct", label: "Booked", num: true, render: (r) => (r.booked_pct == null ? "—" : `${r.booked_pct}%`) }]} />
      </Card>
      <Card title="Most active users" right={<span className="muted small">Click a user for their bookings</span>}>
        <Table cards rows={b.top_users} empty="No chats in this range."
          onRow={(r) => nav(`/bookings/bookings?user=${encodeURIComponent(r.id)}&status=confirmed`)}
          cols={[{ key: "id_short", label: "User" }, { key: "chats", label: "Chats", num: true, render: (r) => fmtNum(r.chats) },
            { key: "bookings", label: "Confirmed bookings", num: true,
              render: (r) => `${fmtNum(r.bookings.flights)} flights · ${fmtNum(r.bookings.hotels)} hotels` }]} />
      </Card>
    </>
  );
}

// ---- Wallet & referrals ----

function Wallet() {
  const q = useRangeData("/api/users/wallet");
  return (
    <Shell q={q}>{(d) => {
      const e: Record<string, string> = d.errors ?? {};
      const o = d.outstanding;
      const broken = (label: string, why?: string) => <div key={label} title={why}><KpiC label={label} n={null} sub="Couldn't read this" /></div>;
      const hs = d.voucher_holders_spent;
      return (
        <>
          <div className="kpis">
            {o ? <KpiC label="Wallet credit to spend" n={{ value: o.any + o.flights + o.hotels, prev: null, change: null }} fmt={fmtINR}
                       sub={<>Any {fmtINR(o.any)} · Flights {fmtINR(o.flights)} · Hotels {fmtINR(o.hotels)} <span className="now-tag">now</span></>} />
              : broken("Wallet credit to spend", e.outstanding)}
            {d.vouchers ? <KpiC label="Launch vouchers granted" n={d.vouchers.granted} fmt={fmtNum} sub={`${fmtINR(val(d.vouchers.inr))} given`} />
              : broken("Launch vouchers granted", e.vouchers)}
            {hs ? <KpiC label="Voucher holders who spent" n={{ value: hs.used, prev: null, change: null }} fmt={fmtNum}
                        sub={<>{pct(hs.used, hs.used + hs.unused)} of {fmtNum(hs.used + hs.unused)} holders <span className="now-tag">now</span></>} />
              : broken("Voucher holders who spent", e.voucher_holders_spent)}
            {d.spent_inr ? <KpiC label="Wallet money spent" n={d.spent_inr} fmt={fmtINR} /> : broken("Wallet money spent", e.spent)}
            {d.referrals ? <KpiC label="Referrals given out" n={d.referrals.given} fmt={fmtNum} /> : broken("Referrals given out", e.referrals)}
            {d.referrals ? <KpiC label="Referrals availed" n={d.referrals.availed} fmt={fmtNum} sub="the friend's booking went through" /> : broken("Referrals availed", e.referrals)}
          </div>
          <Section title="Credits and debits by kind" data={d.entries_by_kind} why={e.entries_by_kind}>
            <Table cards rows={d.entries_by_kind ?? []} empty="No wallet entries in this range."
              cols={[{ key: "kind", label: "Kind" },
                { key: "credits_inr", label: "Credits", num: true, render: (r) => fmtINR(r.credits_inr) },
                { key: "debits_inr", label: "Spent", num: true, render: (r) => fmtINR(r.debits_inr) }]} />
          </Section>
        </>
      );
    }}</Shell>
  );
}

export default function UsersLive() {
  const sub = useSub("/people");
  return (
    <div style={{ display: "grid", gap: 14 }}>
      <PageHeader path="/people" sub={sub} />
      {sub.key === "signups" && <Signups />}
      {sub.key === "activity" && <Activity />}
      {sub.key === "wallet" && <Wallet />}
    </div>
  );
}
