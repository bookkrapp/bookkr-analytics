// Fix board: one card per issue in To do / In progress / Fixed. Drag a card (desktop) or use its "Move to" menu (phones).
// Reads GET /api/friction/board?group=; moves, removes and the brief go through the friction routes.
import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { getJSON } from "../api";
import { Empty, ErrorBox, Loading } from "../components";
import { fmtDate, fmtNum } from "../format";
import { PageHeader } from "../nav";
import { PriorityBadge } from "./FrictionReport";
import { BriefLink, COLUMNS, SelectionBar, useIssueActions } from "./IssueRows";

const GROUPS = [["", "All"], ["technical", "Technical"], ["ai", "AI"]] as const;

type Cards = Record<string, any[]>;

function BoardCard({ c, selected, onToggle, onMove, busy }: {
  c: any; selected: boolean; onToggle: () => void; onMove: (status: string) => void; busy: boolean;
}) {
  return (
    <div className={`board-card${selected ? " on" : ""}`} draggable
         onDragStart={(e) => { e.dataTransfer.setData("text/plain", String(c.id)); e.dataTransfer.effectAllowed = "move"; }}>
      <div className="board-card-top">
        <input type="checkbox" aria-label={`Select ${c.title}`} checked={selected} onChange={onToggle} />
        <PriorityBadge p={c.priority} />
        <Link to={`/friction/issue/${c.id}`} className="board-title">{c.title}</Link>
      </div>
      <div className="board-card-meta small muted">
        <span className="tag" style={{ marginLeft: 0 }}>{c.group === "ai" ? "AI" : "Technical"}</span>
        <span>{fmtNum(c.chats)} chats · {fmtNum(c.users)} users</span>
        {c.regression && <span className="tag bad" style={{ marginLeft: 0 }}>Back after fix</span>}
        {c.status_at && <span>moved {fmtDate(c.status_at)}</span>}
      </div>
      <label className="board-move small muted">Move to{" "}
        <select value={c.status} disabled={busy} onChange={(e) => onMove(e.target.value)}>
          {COLUMNS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
        </select>
      </label>
    </div>
  );
}

export default function Board() {
  const [sp, setSp] = useSearchParams();
  const group = sp.get("group") === "technical" ? "technical" : sp.get("group") === "ai" ? "ai" : "";
  const [data, setData] = useState<{ columns: Cards; removed: number } | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [over, setOver] = useState<string | null>(null);
  const [confirmClear, setConfirmClear] = useState(false);
  const act = useIssueActions();
  const header = <PageHeader path="/board" />;

  useEffect(() => {
    let alive = true;
    getJSON("/api/friction/board", { group })
      .then((d) => { if (alive) { setData(d); setLoadErr(null); } })
      .catch((e) => alive && setLoadErr(e.message));
    return () => { alive = false; };
  }, [group, reload]);

  // a card that left the board (or the filter) is no longer selected
  useEffect(() => {
    if (!data) return;
    const here = new Set(COLUMNS.flatMap(([k]) => (data.columns[k] ?? []).map((c: any) => c.id)));
    setSelected((s) => (s.size && [...s].some((i) => !here.has(i)) ? new Set([...s].filter((i) => here.has(i))) : s));
  }, [data]);

  // `only`: a single-card action drops just that id from the selection; bulk actions clear it
  const done = async (p: Promise<boolean>, only?: number[]) => {
    if (await p) { setSelected((s) => (only ? new Set([...s].filter((i) => !only.includes(i))) : new Set())); setConfirmClear(false); setReload((n) => n + 1); }
  };
  // a regression card sits in To do but is stored as fixed: compare against the stored status
  // a "Back after fix" card (stored status fixed) can be marked Fixed again: that resets when it was fixed
  const moveOne = (c: any, st: string) => (c.status === st && !(c.regression && st === "fixed") ? Promise.resolve(false) : act.setStatus([c.id], st));
  const clearFixed = async (all: number[]) => {
    for (let i = 0; i < all.length; i += 500) { if (!(await act.remove(all.slice(i, i + 500)))) { setReload((n) => n + 1); return; } }
    setSelected(new Set()); setConfirmClear(false); setReload((n) => n + 1);
  };
  const toggle = (id: number) => setSelected((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  if (!data) return <>{header}{loadErr ? <ErrorBox error={loadErr} /> : <Loading />}</>;
  const ids = [...selected];
  const fixed: any[] = data.columns.fixed ?? [];
  return (
    <div className={selected.size ? "has-sel" : undefined}>
      {header}
      <div className="board-bar">
        <div className="chips">
          {GROUPS.map(([k, l]) => (
            <button key={k} className={`chip-btn${group === k ? " on" : ""}`}
                    onClick={() => { setSelected(new Set()); setConfirmClear(false); setSp(k ? { group: k } : {}); }}>{l}</button>
          ))}
        </div>
        <span className="small">
          <Link to={group ? `/board/removed?group=${group}` : "/board/removed"}>Removed ({fmtNum(data.removed)})</Link>
        </span>
      </div>
      {loadErr && <div className="down small" style={{ marginBottom: 8 }}>{loadErr}</div>}
      {!selected.size && act.error && <div className="down small" style={{ marginBottom: 8 }}>{act.error}</div>}
      <div className="board">
        {COLUMNS.map(([key, label]) => {
          const cards: any[] = data.columns[key] ?? [];
          return (
            <section key={key} className={`board-col${over === key ? " over" : ""}`}
                     onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = "move"; if (over !== key) setOver(key); }}
                     onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setOver(null); }}
                     onDrop={(e) => {
                       e.preventDefault(); setOver(null);
                       const id = Number(e.dataTransfer.getData("text/plain"));
                       const card = COLUMNS.flatMap(([k]) => data.columns[k] ?? []).find((c: any) => c.id === id);
                       if (card) done(moveOne(card, key), [id]);
                     }}>
              <div className="board-col-head">
                <h3>{label} <span className="muted small">{cards.length}</span></h3>
                {key === "fixed" && fixed.length > 0 && (confirmClear ? (
                  <span className="small">Remove all {fixed.length} fixed cards?{" "}
                    <button className="btn" disabled={act.busy} onClick={() => clearFixed(fixed.map((c) => c.id))}>Yes</button>{" "}
                    <button className="btn" onClick={() => setConfirmClear(false)}>No</button></span>
                ) : <button className="btn" onClick={() => setConfirmClear(true)}>Clear Fixed</button>)}
              </div>
              {cards.length ? cards.map((c) => (
                <BoardCard key={c.id} c={{ ...c, status: c.status ?? key }} selected={selected.has(c.id)} onToggle={() => toggle(c.id)}
                           busy={act.busy} onMove={(st) => done(moveOne(c, st), [c.id])} />
              )) : <div className="board-empty muted small">{key === "todo" ? "Nothing here. Add issues from the Technical or AI tab." : "Nothing here."}</div>}
            </section>
          );
        })}
      </div>
      {!COLUMNS.some(([k]) => (data.columns[k] ?? []).length) && <Empty text="The board is empty." />}
      {selected.size > 0 && (
        <SelectionBar count={selected.size} error={act.error} onClear={() => setSelected(new Set())}
          actions={<>
            <BriefLink ids={ids} />
            <select aria-label="Move selected to" value="" disabled={act.busy}
                    onChange={(e) => e.target.value && done(act.setStatus(ids, e.target.value))}>
              <option value="">Move to…</option>
              {COLUMNS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
            </select>
            <button className="btn" disabled={act.busy} onClick={() => done(act.remove(ids))}>Remove</button>
          </>} />
      )}
    </div>
  );
}
