// Removed issues: hidden from the tabs and the board, kept in the database. Restore one or the ticked ones.
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { getJSON } from "../api";
import { ErrorBox, Loading, Table } from "../components";
import { fmtDate, fmtNum } from "../format";
import { PageHeader } from "../nav";
import { Chips } from "./bookingsShared";
import { GROUPS, SelectionBar, useGroupParam, useIssueActions, useSelection } from "./IssueRows";
import { STATUS_LABEL } from "./FrictionReport";

export default function BoardRemoved() {
  const [group, setGroup] = useGroupParam();
  const [rows, setRows] = useState<any[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const sel = useSelection();
  const act = useIssueActions();
  const header = <PageHeader path="/board" />;

  useEffect(() => {
    let alive = true;
    getJSON("/api/friction/removed", { group })
      .then((d) => { if (alive) { setRows(d.issues ?? []); setErr(null); } })
      .catch((e) => alive && setErr(e.message));
    return () => { alive = false; };
  }, [group, reload]);

  if (!rows) return <>{header}{err ? <ErrorBox error={err} /> : <Loading />}</>;
  const restore = async (ids: number[]) => { if (await act.restore(ids)) { sel.clear(); setReload((n) => n + 1); } };
  return (
    <div className={sel.selected.size ? "has-sel" : undefined}>
      {header}
      <div className="small" style={{ margin: "8px 0" }}><Link to="/board">← Fix board</Link>
        <span className="muted"> · Removed issues ({fmtNum(rows.length)}). They stay in the database and come back where they were when restored.</span></div>
      <div style={{ marginBottom: 8 }}>
        <Chips value={group} options={GROUPS} onChange={(k) => { sel.clear(); setGroup(k); }} />
      </div>
      {!sel.selected.size && act.error && <div className="down small" style={{ marginBottom: 8 }}>{act.error}</div>}
      <Table cards rows={rows} empty="Nothing has been removed." cols={[
        { key: "sel", label: "Select", render: (r) => <input type="checkbox" aria-label={`Select ${r.title}`} checked={sel.selected.has(r.id)} onChange={() => sel.toggle(r.id)} /> },
        { key: "title", label: "Issue", render: (r) => <div className="issue-cell strong"><Link to={`/friction/issue/${r.id}`}>{r.title}</Link>
          {r.seen_since_removed > 0 && <span className="tag bad">seen {fmtNum(r.seen_since_removed)} {r.seen_since_removed === 1 ? "time" : "times"} since removed</span>}</div> },
        { key: "group", label: "Group", render: (r) => (r.group === "ai" ? "AI" : "Technical") },
        { key: "status", label: "Status", render: (r) => STATUS_LABEL[r.status] ?? r.status },
        { key: "chats", label: "Chats", num: true, render: (r) => fmtNum(r.chats) },
        { key: "removed_at", label: "Removed", render: (r) => fmtDate(r.removed_at) },
        { key: "restore", label: "", render: (r) => <button className="btn" disabled={act.busy} onClick={() => restore([r.id])}>Restore</button> },
      ]} />
      {sel.selected.size > 0 && (
        <SelectionBar count={sel.selected.size} error={act.error} onClear={sel.clear}
          actions={<button className="btn primary" disabled={act.busy} onClick={() => restore(sel.ids)}>Restore</button>} />
      )}
    </div>
  );
}
