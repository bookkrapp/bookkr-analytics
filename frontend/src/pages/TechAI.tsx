// Tech & AI issues: the ranked friction issues for the range at the top, one tab per owner group.
// Reads the laptop-run analysis in the shared `friction` data (GET /api/friction/report?range|from|to&group=).
import { useEffect, useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { isFor, useApi } from "../api";
import { Bars, Broken, BrokenKpi, Card, Empty, ErrorBox, KpiC, Loading, Table } from "../components";
import { useFilters } from "../filters";
import { fmtIST, fmtNum } from "../format";
import { Services } from "./Quality";
import { useSub, PageHeader, type Sub } from "../nav";
import { Dataset } from "./Friction";
import { RagPack } from "./FrictionReport";
import { BriefLink, IssueRows, SelectionBar, useIssueActions } from "./IssueRows";

const IST = "Asia/Kolkata";
const day = (iso: string) => new Date(iso + "T00:00:00Z").toLocaleDateString("en-IN", { day: "numeric", month: "short", timeZone: "UTC" });
/** The server's finished_at is UTC; shown as "8 Dec 02:14" in India time. */
function runTime(at: string) {
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(at) ? at : at.replace(" ", "T") + "Z");
  const date = d.toLocaleDateString("en-IN", { day: "numeric", month: "short", timeZone: IST });
  const time = d.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: IST });
  return `${date} ${time}`;
}

function coverageLine(rep: any) {
  const c = rep.coverage;
  if (!c) return null;
  const run = rep.last_run?.at ? ` · Last run ${runTime(rep.last_run.at)}` : "";
  if (!c.analysed) return `0 of ${c.days} days analysed — run the laptop job${run}`;
  const n = c.missing?.length ?? 0;   // a long list of dates is noise: name them only when there are a few
  const missing = !n ? "" : n <= 3 ? ` · not yet: ${c.missing.map(day).join(", ")}` : ` · ${n} days not analysed yet`;
  return `${c.analysed} of ${c.days} days analysed${missing}${run}`;
}

function FrictionTab({ sub }: { sub: Sub }) {
  const group = sub.key === "ai" ? "ai" : "technical";
  const [closed, setClosed] = useState(false);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const { bumpRefresh, rangeParams } = useFilters();
  const act = useIssueActions();
  const { data: rep, error, loading, fresh } = useApi("/api/friction/report", { group, closed: closed ? 1 : 0 });
  // after an action the list refetches: keep showing it meanwhile instead of blanking the tab to "Loading"
  const [refreshing, setRefreshing] = useState(false);
  const [hidden, setHidden] = useState<Set<number>>(new Set());   // acted on: gone from the list before the refetch lands
  const rangeKey = JSON.stringify(rangeParams());
  useEffect(() => { if (fresh || error) { setRefreshing(false); setHidden(new Set()); } }, [fresh, error]);
  useEffect(() => setRefreshing(false), [rangeKey]);
  const header = <PageHeader path="/tech" sub={sub} />;
  if (error && !rep) return <>{header}<ErrorBox error={error} /></>;
  // useApi keeps the last report while another range loads: never show it under the new range
  if (!rep || !(fresh || refreshing) || rep.group !== group || !!rep.closed !== closed) return <>{header}{loading || !error ? <Loading /> : <ErrorBox error={error!} />}</>;
  const rows: any[] = (rep.issues ?? []).filter((r: any) => !hidden.has(r.id));
  const line = coverageLine(rep);
  const c = rep.counts ?? {};
  const ids = [...selected];
  const toggle = (id: number) => setSelected((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  // after a bulk action: on success clear the selection and refetch; on failure keep it (the bar shows the error)
  const run = async (p: Promise<boolean>, only?: number[]) => {
    if (await p) { setSelected((s) => (only ? new Set([...s].filter((i) => !only.includes(i))) : new Set())); setHidden((h) => new Set([...h, ...(only ?? ids)])); setRefreshing(true); bumpRefresh(); }
  };
  const list = (items: any[]) => <IssueRows rows={items} selected={selected} onToggle={toggle} busy={act.busy} onAdd={closed ? undefined : (id) => run(act.setStatus([id], "todo"), [id])} />;
  return (
    <div className={selected.size ? "has-sel" : undefined}>
      {header}
      {line && <div className="muted small" style={{ margin: "8px 0" }}>{line}</div>}
      {!selected.size && act.error && <div className="down small" style={{ marginBottom: 8 }}>{act.error}</div>}
      {closed ? (
        <>
          <div className="small" style={{ margin: "10px 0" }}><button className="link-btn" onClick={() => { setClosed(false); setSelected(new Set()); }}>← Back to open issues</button>
            <span className="muted"> · Closed (Won't fix, Not an issue)</span></div>
          {rows.length ? list(rows) : <Empty text="No closed issues in this range." />}
        </>
      ) : rows.length ? (
        <>
          <h3 style={{ margin: "12px 0 8px" }}>Top 5</h3>
          {list(rows.slice(0, 5))}
          {rows.length > 5 && (
            <details style={{ marginTop: 14 }}>
              <summary className="strong">More open issues ({rows.length - 5})</summary>
              <div style={{ marginTop: 8 }}>{list(rows.slice(5))}</div>
            </details>
          )}
        </>
      ) : <Empty text="No open issues in this range." />}
      <div className="muted small" style={{ marginTop: 14 }}>
        <Link to="/board">On the board {fmtNum(c.on_board ?? 0)}</Link> · <Link to={`/board/removed?group=${group}`}>Removed {fmtNum(c.removed ?? 0)}</Link> ·{" "}
        <button className="link-btn" onClick={() => { setClosed(true); setSelected(new Set()); }}>Closed (Won't fix, Not an issue) {fmtNum(c.closed ?? 0)}</button>
        {" "}· Friction tools: <Link to="/friction/patterns">Patterns</Link> · <Link to="/friction/queue">Review queue</Link> · <Link to="/friction/rules">Rules</Link>
      </div>
      {group === "ai" && (
        <details style={{ marginTop: 14 }}>
          <summary className="strong">Training data for prompts</summary>
          <div className="small muted" style={{ margin: "8px 0" }}>Examples and rules for the prompts: the intent RAG pack, plus the dataset files for response quality and fine-tuning.</div>
          <RagPack />
          <details style={{ marginTop: 12 }}><summary>Dataset files (prompts, fine-tuning, engineering)</summary><Dataset /></details>
        </details>
      )}
      {selected.size > 0 && (
        <SelectionBar count={selected.size} error={act.error} onClear={() => setSelected(new Set())}
          actions={<>
            {!closed && <button className="btn primary" disabled={act.busy} onClick={() => run(act.setStatus(ids, "todo"))}>Add to board</button>}
            <BriefLink ids={ids} />
            <button className="btn" disabled={act.busy} onClick={() => run(act.remove(ids))}>Remove</button>
          </>} />
      )}
    </div>
  );
}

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
  return <FrictionTab key={sub.key} sub={sub} />;
}
