// Shared pieces of the Technical / AI tabs and the Fix board: compact issue rows, the sticky selection bar,
// the brief download link and the bulk actions (status, remove, restore).
import { useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Table } from "../components";
import { fmtNum } from "../format";
import { getReviewer, post } from "./Friction";
import { PriorityBadge, SevText, STATUS_LABEL, Trend, trendHead, type ReportCompare } from "./FrictionReport";

/** The server's cap on one brief. */
const BRIEF_MAX = 25;

const briefUrl = (ids: number[]) => `/api/friction/agent-brief?ids=${ids.join(",")}`;

export const COLUMNS = (["todo", "in_progress", "fixed"] as const).map((k) => [k, STATUS_LABEL[k]] as const);

export type Group = "" | "technical" | "ai";
export const GROUPS: [Group, string][] = [["", "All"], ["technical", "Technical"], ["ai", "AI"]];

/** The `?group=` filter of the board pages. */
export function useGroupParam(): [Group, (g: Group) => void] {
  const [sp, setSp] = useSearchParams();
  const g = sp.get("group");
  return [g === "technical" || g === "ai" ? g : "", (k) => setSp(k ? { group: k } : {})];
}

/** The ticked issue ids. `drop` forgets only some of them (a single-card action); `clear` forgets all. */
export function useSelection() {
  const [selected, setSelected] = useState<Set<number>>(new Set());
  return {
    selected, ids: [...selected],
    toggle: (id: number) => setSelected((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; }),
    clear: () => setSelected((s) => (s.size ? new Set() : s)),
    drop: (ids: number[]) => setSelected((s) => new Set([...s].filter((i) => !ids.includes(i)))),
  };
}

/** Bulk actions against the friction routes. Each resolves true when it worked; on failure `error` says why. */
export function useIssueActions() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const act = async (path: string, body: object) => {
    setBusy(true); setError(null);
    try {
      await post(`/api/friction/issues/${path}`, { ...body, by: getReviewer() });   // read at click time: the "Your name" box may have just changed
      setBusy(false);
      return true;
    } catch (e: any) { setError(e.message); setBusy(false); return false; }
  };
  return {
    busy, error,
    setStatus: (ids: number[], status: string) => act("status", { ids, status }),
    remove: (ids: number[]) => act("remove", { ids }),
    restore: (ids: number[]) => act("restore", { ids }),
  };
}

/** Compact issue rows; stacked cards at 800px and narrower. */
/** The accordion panel of a top issue: the plain-English summary (the reviewer's description until the daily run writes one). */
function IssueGist({ r }: { r: any }) {
  return (
    <div className="gist">
      {r.gist ? <p>{r.gist}</p>
        : <p>{r.description} <span className="muted small">(A plain-English summary comes with the next laptop run.)</span></p>}
      <div className="muted small">
        {fmtNum(r.users)} users · {fmtNum(r.chats)} chats in this period{r.booked_chats ? ` · ${fmtNum(r.booked_chats)} still booked` : ""}
        {" · "}<Link to={`/friction/issue/${r.id}`}>Open the issue →</Link>
      </div>
    </div>
  );
}

export function IssueRows({ rows, selected, onToggle, onAdd, busy, gists, compare }: {
  rows: any[]; selected: Set<number>; onToggle: (id: number) => void; onAdd?: (id: number) => void; busy?: boolean;
  /** Rows open into their plain-English summary (the tabs' top 5). */
  gists?: boolean;
  /** The report's `compare` field, for the "vs previous" column. */
  compare?: ReportCompare;
}) {
  return (
    <Table cards rows={rows} expand={gists ? (r) => <IssueGist r={r} /> : undefined} cols={[
      { key: "sel", label: "Select", render: (r) => <input type="checkbox" aria-label={`Select ${r.title}`} checked={selected.has(r.id)} onChange={() => onToggle(r.id)} /> },
      { key: "priority", label: "Priority", render: (r) => <PriorityBadge p={r.priority} /> },
      { key: "title", label: "Issue", render: (r) => (
        <div className="issue-cell">
          <div className="strong"><Link to={`/friction/issue/${r.id}`}>{r.title}</Link>
            {r.regression && <span className="tag bad">Back after fix</span>}</div>
          <div className="muted small">{r.theme ?? "Other"} · {r.owner_label}</div>
        </div>) },
      { key: "users", label: "Users", num: true, render: (r) => fmtNum(r.users) },
      { key: "chats", label: "Chats", num: true, render: (r) => fmtNum(r.chats) },
      { key: "trend", label: trendHead(compare), render: (r) => <Trend cur={r.chats} prev={r.prev_chats} trend={r.trend} compare={compare} /> },
      { key: "sev", label: "Severity", render: (r) => <SevText s={r.avg_severity} /> },
      ...(onAdd ? [{ key: "add", label: "", render: (r: any) => <button className="btn" disabled={busy} onClick={() => onAdd(r.id)}>Add to board</button> }] : []),
    ]} />
  );
}

/** Sticks to the bottom of the screen while anything is ticked. Wrap the page in `.has-sel` so the last row clears it. */
export function SelectionBar({ count, actions, onClear, error }: { count: number; actions: ReactNode; onClear: () => void; error?: string | null }) {
  return (
    <div className="sel-bar" role="region" aria-label="Selected issues">
      <span className="strong">{count} selected</span>
      {actions}
      <button className="btn" onClick={onClear}>Clear</button>
      {error && <span className="down small">{error}</span>}
    </div>
  );
}

/** "Download brief": a plain link, so the browser saves the Markdown file. */
export function BriefLink({ ids }: { ids: number[] }) {
  if (ids.length > BRIEF_MAX) return <span className="muted small">Briefs take up to {BRIEF_MAX} issues</span>;
  return <a className="btn" href={briefUrl(ids)} download>Download brief{ids.length > 1 ? ` (${ids.length})` : ""}</a>;
}
