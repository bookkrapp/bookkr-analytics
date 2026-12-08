// Tech & AI issues: the ranked friction issues for the range at the top, one tab per owner group.
// Reads the laptop-run analysis in the shared `friction` data (GET /api/friction/report?range|from|to&group=).
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { apiFetch, useApi } from "../api";
import { Card, Empty, ErrorBox, Loading } from "../components";
import { useFilters } from "../filters";
import { useSub, PageHeader } from "../nav";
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

export default function TechAI() {
  const sub = useSub("/tech");
  const group = sub.key === "ai" ? "ai" : "technical";
  const [closed, setClosed] = useState(false);
  const { rangeParams } = useFilters();
  const { data: rep, error, loading } = useApi("/api/friction/report", { group, closed: closed ? 1 : 0 });
  const header = <PageHeader path="/tech" sub={sub} />;
  if (error && !rep) return <>{header}<ErrorBox error={error} /></>;
  if (!rep || rep.group !== group || !!rep.closed !== closed) return <>{header}{loading || !error ? <Loading /> : <ErrorBox error={error!} />}</>;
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
