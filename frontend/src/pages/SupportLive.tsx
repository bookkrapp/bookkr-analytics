// Support, live (spec 5.10): raised and closed (compared), who is waiting now, raised vs closed per day, the tickets.
// A ticket row opens nothing: ticket text stays in Bookkr admin.
import { useApi } from "../api";
import { Card, ErrorBox, KpiC, Loading, Table, TimeLines } from "../components";
import { useFilters } from "../filters";
import { fmtIST } from "../format";
import { fmtNum } from "../format";
import { PageHeader } from "../nav";
import { age } from "./NeedsAction";

const Now = () => <span className="now-tag">now</span>;
const updatedAt = (s?: string) =>
  s ? new Date(s).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hourCycle: "h23", hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "";
/** The answer's `range` is the one the request asked for. */
const isFor = (range: any, want: Record<string, string | number>) =>
  want.from ? range?.preset === "custom" && range.from === want.from && range.to === want.to : range?.preset === want.range;
const hours = (h?: number | null) => (h == null ? "—" : h < 48 ? `${h} h` : `${Math.round((h / 24) * 10) / 10} days`);

export default function SupportLive() {
  const { rangeParams } = useFilters();
  const { data, error, loading } = useApi("/api/support", {}, { pollMs: 60000 });
  const head = <PageHeader path="/support" />;

  if (error && !data) return <>{head}<ErrorBox error={error} /></>;
  if (loading && !data) return <>{head}<Loading /></>;
  if (!data) return head;
  // never show one range's numbers under another range's selection
  if (!isFor(data.range, rangeParams())) return <>{head}{loading || !error ? <Loading /> : <ErrorBox error={error} />}</>;

  const errors: Record<string, string> = data.errors ?? {};
  const { numbers, now, median_hours_to_close: median, daily, tickets } = data;
  const broken = (label: string, section: string) => (
    <div title={errors[section]} key={label}><KpiC label={label} n={null} sub="Couldn't read this" /></div>
  );
  const chart = daily && daily.length >= 2 ? daily : null;

  return (
    <div style={{ display: "grid", gap: 14 }}>
      {head}
      <div className="muted small">{data.range?.label} · Updated {updatedAt(data.read_at)}</div>

      <div className="kpis">
        {numbers ? <KpiC label="Tickets raised" n={numbers.raised} fmt={fmtNum} /> : broken("Tickets raised", "numbers")}
        {numbers ? <KpiC label="Tickets closed" n={numbers.closed} fmt={fmtNum} sub="closed in this period" /> : broken("Tickets closed", "numbers")}
        <div className="kpi" title={errors.median}>
          <div className="label">Median time to close</div>
          <div className="value">{errors.median ? "—" : hours(median)}</div>
          <div className="sub">{errors.median ? "Couldn't read this" : "tickets raised in this period"}</div>
        </div>
      </div>

      <Card title={<>Open now <Now /></>}>
        {now ? (
          <div style={{ display: "grid", gap: 6 }}>
            <div>Not closed: {fmtNum(now.open)}</div>
            <div>
              Waiting on our reply: {fmtNum(now.awaiting)}
              {now.awaiting > 0 && <> (high {fmtNum(now.high)} · medium {fmtNum(now.medium)} · low {fmtNum(now.low)}; oldest {age(now.oldest_wait_min)}; {fmtNum(now.over_24h)} over 24 h)</>}
            </div>
          </div>
        ) : <span className="muted" title={errors.now}>Couldn't read this</span>}
      </Card>

      {chart && (
        <Card title="Raised and closed per day">
          <TimeLines data={chart} x="day" height={220}
            series={[{ key: "raised", label: "Raised", color: "var(--series-1)" }, { key: "closed", label: "Closed", color: "var(--series-2)" }]} />
        </Card>
      )}

      <Card title="Tickets raised in this period"
            right={tickets && <span className="muted small">{tickets.length >= data.tickets_limit ? `Newest ${data.tickets_limit}` : `${tickets.length}`}</span>}>
        {tickets ? (
          <Table rows={tickets.map((t: any) => ({ ...t, id: t.number }))} empty="No tickets in this period."
                 cols={[
                   { key: "number", label: "Ticket", render: (t) => `#${t.number}` },
                   { key: "priority", label: "Priority" },
                   { key: "status", label: "Status" },
                   { key: "created_at", label: "Created", render: (t) => fmtIST(t.created_at) },
                   { key: "last_message_at", label: "Last message", render: (t) => fmtIST(t.last_message_at) },
                   { key: "waiting_min", label: "Waiting", num: true, render: (t) => (t.waiting_min == null ? "—" : age(t.waiting_min)) },
                   { key: "guest", label: "Guest", render: (t) => (t.guest ? "Guest" : "—") },
                 ]} />
        ) : <span className="muted" title={errors.tickets}>Couldn't read this</span>}
      </Card>

      <div className="muted small">{fmtNum(data.excluded_accounts)} team and test accounts left out. Ticket text is in Bookkr admin.</div>
    </div>
  );
}
