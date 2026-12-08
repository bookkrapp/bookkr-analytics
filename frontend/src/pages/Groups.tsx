// Groups, live (spec 5.9): chats with two or more people. Numbers (compared), conversion, the groups formed in the
// range (click one for its members, invites and bookings, and Open chat). People show as role, status and the first
// 8 characters of their id: never a name or email.
import { useEffect, useRef } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useApi } from "../api";
import { Card, ErrorBox, KpiC, Loading, Table } from "../components";
import { useFilters } from "../filters";
import { fmtIST, fmtNum, fmtPct } from "../format";
import { PageHeader } from "../nav";

const PAGE = 50;
const STAGES: [string, string][] = [["formed", "Formed"], ["planned", "Trip plan"], ["searched", "Flight search with results"], ["booked", "Booked"]];
const stageLabel = (s: string) => STAGES.find(([k]) => k === s)?.[1] ?? s;
const updatedAt = (s?: string) =>
  s ? new Date(s).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hourCycle: "h23", hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "";
/** The answer's `range` is the one the request asked for. */
const isFor = (range: any, want: Record<string, string | number>) =>
  want.from ? range?.preset === "custom" && range.from === want.from && range.to === want.to : range?.preset === want.range;
const lower = (s?: string | null) => (s ? s.replace(/_/g, " ").toLowerCase() : "—");
const bookedText = (b: any) => {
  const parts = [b?.flights ? `${b.flights} flight${b.flights > 1 ? "s" : ""}` : "", b?.hotels ? `${b.hotels} hotel${b.hotels > 1 ? "s" : ""}` : ""].filter(Boolean);
  return parts.length ? parts.join(" + ") : "—";
};
const Broken = ({ title }: { title?: string }) => <span className="muted" title={title}>Couldn't read this</span>;

function GroupDetail({ id, onClose }: { id: string; onClose: () => void }) {
  const nav = useNavigate();
  const { data, error, loading } = useApi(`/api/groups/${encodeURIComponent(id)}`, {}, { useDays: false });
  const close = <button className="btn" onClick={onClose}>Close</button>;
  if (error && !data) return <Card title="Group" right={close}><ErrorBox error={error} /></Card>;
  if (!data || loading) return <Card title="Group" right={close}><Loading /></Card>;
  const errors: Record<string, string> = data.errors ?? {};
  const g = data.group;
  return (
    <Card title={`Group ${id.slice(0, 8)}`} right={<span style={{ display: "flex", gap: 8 }}>
      <button className="btn" onClick={() => nav(`/chats/${id}`)}>Open chat</button>{close}</span>}>
      <div style={{ display: "grid", gap: 14 }}>
        {g ? (
          <div className="muted small">
            Formed {fmtIST(g.formed_at)} · {fmtNum(g.members)} members · {fmtNum(g.people_messages)} messages from people · {fmtNum(g.bookkr_replies)} Bookkr replies · stage: {stageLabel(g.stage)}
            {g.creator && <> · started by {g.creator.guest ? "guest " : ""}{g.creator.id_short ?? "—"}</>}
          </div>
        ) : <Broken title={errors.group} />}
        <div>
          <h3 style={{ margin: "0 0 6px" }}>Members</h3>
          {data.members ? (
            <Table cards empty="No members." rows={data.members.map((m: any, i: number) => ({ ...m, id: i }))}
              cols={[
                { key: "id_short", label: "Person", render: (m) => `${m.guest ? "Guest " : ""}${m.id_short ?? "—"}` },
                { key: "role", label: "Role", render: (m) => lower(m.role) },
                { key: "status", label: "Status", render: (m) => lower(m.status) },
                { key: "joined_at", label: "Joined", render: (m) => fmtIST(m.joined_at) },
                { key: "left_at", label: "Left", render: (m) => (m.left_at ? fmtIST(m.left_at) : "—") },
              ]} />
          ) : <Broken title={errors.members} />}
        </div>
        <div>
          <h3 style={{ margin: "0 0 6px" }}>Invites</h3>
          {data.invites ? (
            <Table cards empty="No invites sent." rows={data.invites.by_channel.map((c: any) => ({ ...c, id: c.channel }))}
              cols={[
                { key: "channel", label: "Channel", render: (c) => lower(c.channel) },
                { key: "sent", label: "Sent", num: true },
                { key: "used", label: "Used", num: true },
              ]} />
          ) : <Broken title={errors.invites} />}
        </div>
        <div>
          <h3 style={{ margin: "0 0 6px" }}>Bookings</h3>
          {data.bookings ? (
            <Table cards empty="No bookings from this group." rows={data.bookings}
              onRow={(b) => nav(`/bookings/bookings?b=${b.product}:${encodeURIComponent(b.id)}`)}
              cols={[
                { key: "product", label: "Product" },
                { key: "status", label: "Status", render: (b) => lower(b.status) },
                { key: "created_at", label: "Made", render: (b) => fmtIST(b.created_at) },
                { key: "amount_inr", label: "Amount", num: true, render: (b) => (b.amount_inr == null ? "—" : `₹${fmtNum(b.amount_inr)}`) },
              ]} />
          ) : <Broken title={errors.bookings} />}
        </div>
      </div>
    </Card>
  );
}

export default function Groups() {
  const { rangeParams } = useFilters();
  const [sp, setSp] = useSearchParams();
  const stage = STAGES.some(([k]) => k === sp.get("stage")) ? sp.get("stage")! : "";
    const open = sp.get("g");
  const set = (k: string, v: string | null) => {
    const n = new URLSearchParams(sp);
    v ? n.set(k, v) : n.delete(k);
    if (k === "stage") n.delete("offset"); // a new filter starts on the first page
    setSp(n);
  };
  // a new range starts on the first page (not on mount: a link may carry an offset)
  const rangeKey = JSON.stringify(rangeParams());
  const lastRange = useRef(rangeKey);
  const offset = lastRange.current !== rangeKey ? 0 : Math.max(0, Number(sp.get("offset")) || 0);
  useEffect(() => {
    if (lastRange.current === rangeKey) return;
    lastRange.current = rangeKey;
    if (sp.get("offset")) { const n = new URLSearchParams(sp); n.delete("offset"); setSp(n, { replace: true }); }
  }, [rangeKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const { data, error, loading } = useApi("/api/groups", { ...(stage ? { stage } : {}), offset });
  const head = <PageHeader path="/groups-live" />;

  if (error && !data) return <>{head}<ErrorBox error={error} /></>;
  if (loading && !data) return <>{head}<Loading /></>;
  if (!data) return head;
  // never show one range's numbers under another range's selection
  if (!isFor(data.range, rangeParams())) return <>{head}{loading || !error ? <Loading /> : <ErrorBox error={error} />}</>;

  const errors: Record<string, string> = data.errors ?? {};
  const { numbers, conversion, list } = data;
  const broken = (label: string) => <div title={errors.numbers} key={label}><KpiC label={label} n={null} sub="Couldn't read this" /></div>;
  const kpi = (label: string, key: string, sub?: string) =>
    numbers ? <KpiC key={label} label={label} n={numbers[key]} fmt={fmtNum} sub={sub} /> : broken(label);
  const last = list ? Math.min(offset + list.length, data.total) : 0;

  return (
    <div style={{ display: "grid", gap: 14 }}>
      {head}
      <div className="muted small">{data.range?.label} · Updated {updatedAt(data.read_at)}</div>

      <div className="muted small">Activity tiles count what happened in this period, in any group (also groups formed earlier).</div>
      <div className="kpis">
        {kpi("Groups formed", "formed")}
        {kpi("Members joined", "members_joined", "not counting the creator")}
        {kpi("Messages from people", "people_messages")}
        {kpi("Bookkr replies", "bookkr_replies")}
        {kpi("Trip plans", "plans")}
        {kpi("Groups with flight results", "searched_with_results")}
        {kpi("Groups with a booking", "booked")}
      </div>

      <Card title="Conversion" right={<span className="muted small">groups formed in this period, furthest stage reached so far</span>}>
        {conversion ? (
          <Table cards rows={conversion.map((c: any, i: number) => ({
            ...c, id: c.stage, label: stageLabel(c.stage),
            pct: i === 0 ? null : conversion[i - 1].groups ? Math.round((c.groups / conversion[i - 1].groups) * 100) : null }))}
            cols={[
              { key: "label", label: "Stage" },
              { key: "groups", label: "Groups", num: true, render: (c) => fmtNum(c.groups) },
              { key: "pct", label: "From the stage before", num: true, render: (c) => fmtPct(c.pct) },
            ]} />
        ) : <Broken title={errors.groups} />}
      </Card>

      {open && <GroupDetail key={open} id={open} onClose={() => set("g", null)} />}

      <Card title="Groups formed in this period (counts over each group's whole life)"
            right={<span className="seg" role="group" aria-label="Stage">
              <button className={stage === "" ? "on" : ""} onClick={() => set("stage", null)}>All</button>
              {STAGES.map(([k, l]) => <button key={k} className={stage === k ? "on" : ""} onClick={() => set("stage", k)}>{l}</button>)}
            </span>}>
        {list ? (
          <>
            <Table cards rows={list} empty="No groups in this period." onRow={(g) => set("g", g.id)}
              cols={[
                { key: "formed_at", label: "Formed", render: (g) => fmtIST(g.formed_at) },
                { key: "members", label: "Members", num: true },
                { key: "people_messages", label: "People's messages", num: true },
                { key: "bookkr_replies", label: "Bookkr replies", num: true },
                { key: "plans", label: "Plans", num: true },
                { key: "flight_searches_with_results", label: "Flight searches with results", num: true },
                { key: "hotel_searches", label: "Hotel searches", num: true },
                { key: "bookings", label: "Bookings", render: (g) => bookedText(g.bookings) },
                { key: "last_activity", label: "Last activity", render: (g) => fmtIST(g.last_activity) },
                { key: "stage", label: "Stage", render: (g) => stageLabel(g.stage) },
              ]} />
            <div style={{ display: "flex", gap: 10, alignItems: "center", marginTop: 12, flexWrap: "wrap" }}>
              <button className="btn" disabled={offset === 0} onClick={() => set("offset", offset - PAGE > 0 ? String(offset - PAGE) : null)}>← Newer</button>
              <button className="btn" disabled={offset + PAGE >= data.total} onClick={() => set("offset", String(offset + PAGE))}>Older →</button>
              <span className="muted small">{data.total ? `${fmtNum(offset + 1)}–${fmtNum(last)} of ${fmtNum(data.total)}` : "0 groups"}</span>
            </div>
          </>
        ) : <Broken title={errors.groups} />}
      </Card>

      <div className="muted small">{fmtNum(data.excluded_accounts)} team and test accounts left out. Click a group for its members and invites.</div>
    </div>
  );
}
