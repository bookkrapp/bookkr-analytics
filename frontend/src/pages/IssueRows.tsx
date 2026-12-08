// Shared pieces of the Technical / AI tabs and the Fix board: compact issue rows, the sticky selection bar,
// the brief download link and the bulk actions (status, remove, restore).
import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { apiFetch } from "../api";
import { Table } from "../components";
import { fmtNum } from "../format";
import { PriorityBadge, SEV, Trend } from "./FrictionReport";

/** The server's cap on one brief. */
export const BRIEF_MAX = 25;

export const briefUrl = (ids: number[]) => `/api/friction/agent-brief?ids=${ids.join(",")}`;

export const COLUMNS = [["todo", "To do"], ["in_progress", "In progress"], ["fixed", "Fixed"]] as const;

/** Bulk actions against the friction routes. Each resolves true when it worked; on failure `error` says why. */
// read at click time: the issue page's "Your name" box may have just changed it
const reviewerName = () => { try { return localStorage.getItem("ba.reviewer") ?? ""; } catch { return ""; } };

export function useIssueActions() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const post = async (path: string, body: object) => {
    setBusy(true); setError(null);
    try {
      const res = await apiFetch(`/api/friction/issues/${path}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...body, by: reviewerName() }) });
      if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? res.statusText);
      setBusy(false);
      return true;
    } catch (e: any) { setError(e.message); setBusy(false); return false; }
  };
  return {
    busy, error,
    setStatus: (ids: number[], status: string) => post("status", { ids, status }),
    remove: (ids: number[]) => post("remove", { ids }),
    restore: (ids: number[]) => post("restore", { ids }),
  };
}

/** Compact issue rows; stacked cards at 800px and narrower. */
export function IssueRows({ rows, selected, onToggle, onAdd, busy }: {
  rows: any[]; selected: Set<number>; onToggle: (id: number) => void; onAdd?: (id: number) => void; busy?: boolean;
}) {
  return (
    <Table cards rows={rows} cols={[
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
      { key: "trend", label: "vs previous", render: (r) => <Trend cur={r.chats} prev={r.prev_chats} trend={r.trend} /> },
      { key: "sev", label: "Severity", render: (r) => { const [s, c] = SEV(r.avg_severity); return <span className={`sev-txt ${c}`}>● {s}</span>; } },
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
