// Tech & AI issues: the ranked friction issues for the range at the top, one tab per owner group.
// Reads the laptop-run analysis in the shared `friction` data (GET /api/friction/report?range|from|to&group=).
import { useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { apiFetch, useApi } from "../api";
import { Bars, Card, Empty, ErrorBox, KpiC, Loading, Table } from "../components";
import { useFilters } from "../filters";
import { fmtIST, fmtNum } from "../format";
import { Services } from "./Quality";
import { useSub, PageHeader, type Sub } from "../nav";
import { Dataset } from "./Friction";
import { Brief, IssueCard, RagPack } from "./FrictionReport";

const IST = "Asia/Kolkata";
const day = (iso: string) => new Date(iso + "T00:00:00Z").toLocaleDateString("en-IN", { day: "numeric", month: "short", timeZone: "UTC" });
/** The server's finished_at is UTC; shown as "8 Dec 02:14" in India time. */
function runTime(at: string) {
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(at) ? at : at.replace(" ", "T") + "Z");
  const date = d.toLocaleDateString("en-IN", { day: "numeric", month: "short", timeZone: IST });
  const time = d.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: IST });
  return `${date} ${time}`;
}

export function coverageLine(rep: any) {
  const c = rep.coverage;
  if (!c) return null;
  const run = rep.last_run?.at ? ` · Last run ${runTime(rep.last_run.at)}` : "";
  if (!c.analysed) return `0 of ${c.days} days analysed — run the laptop job${run}`;
  const missing = c.missing?.length ? ` · not yet: ${c.missing.map(day).join(", ")}` : "";
  return `${c.analysed} of ${c.days} days analysed${missing}${run}`;
}

/** Issues grouped by category (theme), keeping the server's rank order inside each group. */
function Issues({ rows }: { rows: any[] }) {
  const nav = useNavigate();
  const groups = new Map<string, any[]>();
  rows.forEach((r) => groups.set(r.theme ?? "Other", [...(groups.get(r.theme ?? "Other") ?? []), r]));
  const ordered = [...groups.entries()].sort((a, b) => Math.min(...a[1].map((r) => r.rank ?? 1e9)) - Math.min(...b[1].map((r) => r.rank ?? 1e9)));
  return (
    <>
      {ordered.map(([theme, list]) => (
        <section key={theme} className="prio-section">
          <h3>{theme} <span className="muted small">{list.length} {list.length === 1 ? "issue" : "issues"}</span></h3>
          <div className="issue-cards">
            {list.map((r) => <IssueCard key={r.id} r={r} onOpen={() => nav(`/friction/issue/${r.id}`)} />)}
          </div>
        </section>
      ))}
    </>
  );
}

/** Tech action items: the existing investigation export, technical bucket only. */
function TechExport() {
  const [busy, setBusy] = useState(false);
  const [made, setMade] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const build = async () => {
    setBusy(true); setErr(null);
    try {
      const res = await apiFetch("/api/friction/investigation", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ buckets: ["technical"], include_closed: false }) });
      const d = await res.json();
      if (!res.ok) throw new Error(d.detail ?? res.statusText);
      setMade(d);
    } catch (e: any) { setErr(e.message); }
    setBusy(false);
  };
  return (
    <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
      <button className="btn primary" disabled={busy} onClick={build}>{busy ? "Building…" : "Tech action items"}</button>
      <span className="muted small">An investigation brief and friction log of the technical issues, for the Claude with the Bookkr code.</span>
      {err && <span className="down small">{err}</span>}
      {made && <span className="small">Built {made.issues} issues:{" "}
        <a href={`/api/friction/exports/${made.brief}`}>Investigation brief</a> · <a href={`/api/friction/exports/${made.log}`}>Friction log</a></span>}
    </div>
  );
}

function FrictionTab({ sub }: { sub: Sub }) {
  const group = sub.key === "ai" ? "ai" : "technical";
  const [closed, setClosed] = useState(false);
  const { rangeParams } = useFilters();
  const { data: rep, error, loading, fresh } = useApi("/api/friction/report", { group, closed: closed ? 1 : 0 });
  const header = <PageHeader path="/tech" sub={sub} />;
  if (error && !rep) return <>{header}<ErrorBox error={error} /></>;
  // useApi keeps the last report while another range loads: never show it under the new range
  if (!rep || !fresh || rep.group !== group || !!rep.closed !== closed) return <>{header}{loading || !error ? <Loading /> : <ErrorBox error={error!} />}</>;
  const rows: any[] = rep.issues ?? [];
  const line = coverageLine(rep);
  return (
    <>
      {header}
      {line && <div className="muted small" style={{ margin: "8px 0" }}>{line}</div>}
      {rep.brief ? <Brief rep={rep} /> : rangeParams().range === "month" && (
        <div className="muted small" style={{ marginBottom: 10 }}>The month's brief is written on its last day.</div>
      )}
      <div style={{ display: "flex", justifyContent: "space-between", gap: 10, flexWrap: "wrap", alignItems: "center", margin: "12px 0" }}>
        <label className="toggle small"><input type="checkbox" checked={closed} onChange={(e) => setClosed(e.target.checked)} />
          Show closed (Planned, Fixed, Won't fix, Not an issue)</label>
        {group === "technical" && <TechExport />}
      </div>
      {rows.length ? <Issues rows={rows} /> : <Empty text={closed ? "No closed issues in this range." : "No open issues in this range."} />}
      <div className="muted small" style={{ marginTop: 12 }}>
        More from the Friction Finder (its own period picker):{" "}
        <Link to="/friction/patterns">Patterns</Link> · <Link to="/friction/queue">Review queue</Link> · <Link to="/friction/rules">Rules</Link>
      </div>
      {group === "ai" && (
        <Card title="AI action items">
          <div className="small muted" style={{ marginBottom: 8 }}>Examples and rules for the prompts: the intent RAG pack, plus the dataset files for response quality and fine-tuning.</div>
          <RagPack />
          <details style={{ marginTop: 12 }}><summary>Dataset files (prompts, fine-tuning, engineering)</summary><Dataset /></details>
        </Card>
      )}
    </>
  );
}

const isFor = (range: any, want: Record<string, string | number>) =>
  want.from ? range?.preset === "custom" && range.from === want.from && range.to === want.to : range?.preset === want.range;
const dayFmt = (d: string) => new Date(d + "T00:00:00").toLocaleDateString("en-IN", { day: "2-digit", month: "short" });
const indexed = (rows: any[]) => rows.map((r, i) => ({ ...r, id: i }));

/** Ratings & errors, live (spec 5.12): thumbs compared, the latest thumbs-down, server errors per day and by endpoint. */
function QualityTab({ header }: { header: ReactNode }) {
  const nav = useNavigate();
  const { rangeParams } = useFilters();
  const { data, error, loading } = useApi("/api/quality/live", {});
  if (error && !data) return <>{header}<ErrorBox error={error} /></>;
  // never show one range's numbers under another range's selection
  if (!data || !isFor(data.range, rangeParams())) return <>{header}{loading || !error ? <Loading /> : <ErrorBox error={error!} />}</>;
  const errors: Record<string, string> = data.errors ?? {};
  const n = data.numbers;
  const broken = (section: string) => <span className="muted" title={errors[section]}>Couldn't read this</span>;
  const total = data.errors_daily?.reduce((a: number, d: any) => a + d.n, 0);
  const tile = (label: string, k: string, fmt: (v: any) => string, tone?: "warn") => (
    <div title={errors.numbers} key={k}>
      <KpiC label={label} n={n ? n[k] : null} fmt={fmt} tone={n?.[k]?.value ? tone : undefined} sub={n ? undefined : "Couldn't read this"} />
    </div>
  );
  return (
    <div style={{ display: "grid", gap: 14 }}>
      {header}
      <div className="muted small">{data.range?.label} · {fmtNum(data.excluded_accounts)} team and test accounts left out</div>
      <div className="kpis">
        {tile("👍 Thumbs up", "up", fmtNum)}
        {tile("👎 Thumbs down", "down", fmtNum, "warn")}
        {tile("Thumbs-down share", "down_pct", (v) => `${v}%`)}
        <div className="kpi" title={errors.errors_daily}>
          <div className="label">Server errors</div>
          <div className="value">{total == null ? "—" : fmtNum(total)}</div>
          <div className="sub">{total == null ? "Couldn't read this" : "in this period"}</div>
        </div>
      </div>

      <Card title="Latest thumbs-down" right={<span className="muted small">Comments are masked</span>}>
        {data.latest_down ? (
          <Table cards rows={indexed(data.latest_down)} empty="No thumbs-down in this period."
                 cols={[
                   { key: "at", label: "When (IST)", render: (r) => fmtIST(r.at) },
                   { key: "comment", label: "Comment", render: (r) => <span className="wrap" style={{ minWidth: 260 }}>{r.comment || <span className="muted">no comment</span>}</span> },
                   { key: "chat", label: "Chat", render: (r) => (r.chat_session_id ? <a href={`/chats/${r.chat_session_id}`} onClick={(e) => { e.preventDefault(); nav(`/chats/${r.chat_session_id}`); }}>Open chat →</a> : "—") },
                 ]} />
        ) : broken("latest_down")}
      </Card>

      <Card title="Server errors per day">
        {data.errors_daily ? (
          data.errors_daily.length >= 2
            ? <Bars data={data.errors_daily} x="day" xFmt={dayFmt} series={[{ key: "n", label: "Server errors", color: "var(--critical)" }]} />
            : <div>{fmtNum(total)} in this period</div>
        ) : broken("errors_daily")}
      </Card>

      <Card title="Errors by endpoint" right={<span className="muted small">Ids in paths are shown as :id</span>}>
        {data.errors_by_endpoint ? (
          <Table cards rows={indexed(data.errors_by_endpoint)} empty="No errors in this period."
                 cols={[{ key: "path", label: "Endpoint", render: (r) => <code className="small">{r.path}</code> },
                        { key: "n", label: "Errors", num: true, render: (r) => fmtNum(r.n) }]} />
        ) : broken("errors_by_endpoint")}
      </Card>

      <Card title="Latest errors">
        {data.latest_errors ? (
          <Table cards rows={indexed(data.latest_errors)} empty="No errors in this period."
                 cols={[{ key: "at", label: "When (IST)", render: (r) => fmtIST(r.at) },
                        { key: "path", label: "Endpoint", render: (r) => <code className="small">{r.path}</code> },
                        { key: "status", label: "Status", render: (r) => r.status ?? "—" }]} />
        ) : broken("latest_errors")}
      </Card>
    </div>
  );
}

export default function TechAI() {
  const sub = useSub("/tech");
  if (sub.key === "quality") return <QualityTab header={<PageHeader path="/tech" sub={sub} />} />;
  if (sub.key === "services") return <><PageHeader path="/tech" sub={sub} /><Services /></>;
  return <FrictionTab sub={sub} />;
}
