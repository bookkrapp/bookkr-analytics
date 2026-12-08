// Removed issues: hidden from the tabs and the board, kept in the database. Restore one or the ticked ones.
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { getJSON } from "../api";
import { ErrorBox, Loading, Table } from "../components";
import { fmtDate, fmtNum } from "../format";
import { PageHeader } from "../nav";
import { SelectionBar, useIssueActions } from "./IssueRows";
import { STATUS_LABEL } from "./FrictionReport";

const GROUPS = [["", "All"], ["technical", "Technical"], ["ai", "AI"]] as const;

export default function BoardRemoved() {
  const [sp, setSp] = useSearchParams();
  const group = sp.get("group") === "technical" ? "technical" : sp.get("group") === "ai" ? "ai" : "";
  const [rows, setRows] = useState<any[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [selected, setSelected] = useState<Set<number>>(new Set());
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
  const toggle = (id: number) => setSelected((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const restore = async (ids: number[]) => { if (await act.restore(ids)) { setSelected(new Set()); setReload((n) => n + 1); } };
  return (
    <div className={selected.size ? "has-sel" : undefined}>
      {header}
      <div className="small" style={{ margin: "8px 0" }}><Link to="/board">← Fix board</Link>
        <span className="muted"> · Removed issues ({fmtNum(rows.length)}). They stay in the database and come back where they were when restored.</span></div>
      <div className="chips" style={{ marginBottom: 8 }}>
        {GROUPS.map(([k, l]) => (
          <button key={k} className={`chip-btn${group === k ? " on" : ""}`}
                  onClick={() => { setSelected(new Set()); setSp(k ? { group: k } : {}); }}>{l}</button>
        ))}
      </div>
      {!selected.size && act.error && <div className="down small" style={{ marginBottom: 8 }}>{act.error}</div>}
      <Table cards rows={rows} empty="Nothing has been removed." cols={[
        { key: "sel", label: "Select", render: (r) => <input type="checkbox" aria-label={`Select ${r.title}`} checked={selected.has(r.id)} onChange={() => toggle(r.id)} /> },
        { key: "title", label: "Issue", render: (r) => <div className="issue-cell strong"><Link to={`/friction/issue/${r.id}`}>{r.title}</Link>
          {r.seen_since_removed > 0 && <span className="tag bad">seen {fmtNum(r.seen_since_removed)} {r.seen_since_removed === 1 ? "time" : "times"} since removed</span>}</div> },
        { key: "group", label: "Group", render: (r) => (r.group === "ai" ? "AI" : "Technical") },
        { key: "status", label: "Status", render: (r) => STATUS_LABEL[r.status] ?? r.status },
        { key: "chats", label: "Chats", num: true, render: (r) => fmtNum(r.chats) },
        { key: "removed_at", label: "Removed", render: (r) => fmtDate(r.removed_at) },
        { key: "restore", label: "", render: (r) => <button className="btn" disabled={act.busy} onClick={() => restore([r.id])}>Restore</button> },
      ]} />
      {selected.size > 0 && (
        <SelectionBar count={selected.size} error={act.error} onClear={() => setSelected(new Set())}
          actions={<button className="btn primary" disabled={act.busy} onClick={() => restore([...selected])}>Restore</button>} />
      )}
    </div>
  );
}
