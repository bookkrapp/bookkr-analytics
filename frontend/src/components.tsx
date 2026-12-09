import { Fragment, ReactNode, createContext, useContext, useEffect, useRef, useState } from "react";
import {
  Bar, BarChart, CartesianGrid, LabelList, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { delta, fmtDate, fmtNum } from "./format";
import { chgText, useFilters } from "./filters";
import { apiFetch } from "./api";
import { G } from "./glossary";

/** ⓘ button: hover, focus or tap to read what a metric means. `k` is a glossary key, or pass `text`. */
export function Info({ k, text }: { k?: string; text?: string }) {
  const body = text ?? (k ? G[k] : undefined);
  const [pos, setPos] = useState<{ left: number; top: number; above: boolean } | null>(null);
  const [pinned, setPinned] = useState(false);
  const ref = useRef<HTMLSpanElement>(null);
  const show = () => {
    const r = ref.current?.getBoundingClientRect();
    if (!r) return;
    const W = 280;
    const left = Math.max(8, Math.min(r.left + r.width / 2 - W / 2, window.innerWidth - W - 8));
    const above = r.bottom + 140 > window.innerHeight;
    setPos({ left, top: above ? r.top - 6 : r.bottom + 6, above });
  };
  useEffect(() => {
    if (!pos) return;
    const close = (e: Event) => {
      if (e.type === "mousedown" && ref.current?.contains(e.target as Node)) return;
      setPos(null);
      setPinned(false);
    };
    document.addEventListener("mousedown", close);
    window.addEventListener("scroll", close, true);
    return () => {
      document.removeEventListener("mousedown", close);
      window.removeEventListener("scroll", close, true);
    };
  }, [pos]);
  if (!body) return null;
  return (
    <span className="info" ref={ref}
          onMouseEnter={show} onMouseLeave={() => !pinned && setPos(null)}>
      <button type="button" className="info-btn" aria-label="What does this mean?" aria-expanded={!!pos}
              onFocus={show} onBlur={() => !pinned && setPos(null)}
              onClick={(e) => { e.stopPropagation(); e.preventDefault(); setPinned(true); show(); }}>i</button>
      {pos && (
        <span className={`info-pop${pos.above ? " above" : ""}`} role="tooltip"
              style={{ left: pos.left, top: pos.top }}>{body}</span>
      )}
    </span>
  );
}

export function Card({ title, right, info, children }: { title?: ReactNode; right?: ReactNode; info?: string; children: ReactNode }) {
  return (
    <section className="card">
      {(title || right) && (
        <div className="card-head">
          {title ? <h2>{title}{info && <Info k={info} />}</h2> : <span />}
          {right}
        </div>
      )}
      {children}
    </section>
  );
}

export function Loading() {
  return <div className="loading">Loading…</div>;
}
export function ErrorBox({ error }: { error: string }) {
  return <div className="error">Couldn't load data: {error}</div>;
}
export function Empty({ text = "No data for this period." }: { text?: string }) {
  return <div className="empty">{text}</div>;
}

/** KPI tile for the synced (older) pages, which compute their own previous period and ignore the month toggle. */
export function Kpi({ label, value, cur, prev, sub, invert, info }: {
  label: string; value: ReactNode; cur?: number; prev?: number; sub?: ReactNode; invert?: boolean; info?: string;
}) {
  const d = delta(cur, prev);
  const good = d == null ? null : invert ? d < 0 : d > 0;
  return (
    <div className="kpi">
      <div className="label">{label}{info && <Info k={info} />}</div>
      <div className="value">{value}</div>
      <div className="sub">
        {d != null ? (
          <span className={d === 0 ? "" : good ? "up" : "down"}>
            {d > 0 ? "▲" : d < 0 ? "▼" : "■"} {Math.abs(d)}% vs previous period
          </span>
        ) : (
          sub ?? <span>&nbsp;</span>
        )}
      </div>
    </div>
  );
}

/** Inside a scope (Home while it updates live), a tile whose number changed since the last update flashes amber, as
 * on the TV Stats board. The scope is the range shown: a new range is a new page, not a change. null: no flashing. */
export const FlashScope = createContext<string | null>(null);

function useFlash(v: unknown): boolean {
  const scope = useContext(FlashScope);
  const last = useRef({ scope, v });
  const [on, setOn] = useState(false);
  useEffect(() => {
    const before = last.current;
    last.current = { scope, v };
    if (scope == null || before.scope !== scope || Object.is(before.v, v)) return;
    setOn(true);
    const t = setTimeout(() => setOn(false), 2000);
    return () => { clearTimeout(t); setOn(false); };
  }, [scope, v]);
  return on;
}

/** A number compared with the previous period, as the API sends it: { value, prev, change }. */
export type Cmp = { value: any; prev: any; change: string | null } | null | undefined;
/** A number for a tile that has nothing to compare it with (a "now" number). */
export const uncompared = (v: number | null | undefined): Cmp => (v == null ? null : { value: v, prev: null, change: null });

/**
 * KPI tile for a compared number. The change is neutral (no green/red): up isn't good for failures.
 * `onClick` makes the tile a drill-down.
 */
export function KpiC({ label, n, fmt = (v) => String(v ?? "—"), sub, info, onClick, tone }: {
  label: string; n: Cmp; fmt?: (v: any) => ReactNode; sub?: ReactNode; info?: string; onClick?: () => void;
  tone?: "bad" | "warn" | "good";
}) {
  const { vsLabel } = useFilters();
  const v = n?.value;
  const flash = useFlash(v) ? " flash" : "";
  const body = (
    <>
      <div className="label">{label}{info && <Info k={info} />}</div>
      <div className={`value${tone ? " tone-" + tone : ""}`}>{v === null || v === undefined ? "—" : fmt(v)}</div>
      <div className="sub">
        {n?.change ? <span className="chg" title={`Previous period: ${n.prev ?? "—"}`}>{chgText(n.change, vsLabel)}</span> : null}
        {sub && <span>{n?.change ? " · " : ""}{sub}</span>}
        {!n?.change && !sub && <span>&nbsp;</span>}
      </div>
    </>
  );
  return onClick ? (
    <button type="button" className={`kpi kpi-click${flash}`} onClick={onClick} title="Show the rows behind this number">{body}<span className="drill-hint">↘</span></button>
  ) : <div className={`kpi${flash}`}>{body}</div>;
}

export type DrillSpec = { title: string; path: string; params?: Record<string, any>; cols: TableCol[]; note?: ReactNode;
  rowLink?: (r: any) => string | null; useRange?: boolean };
export type TableCol = { key: string; label: string; num?: boolean; info?: string; render?: (r: any) => ReactNode };

/** Drill-down drawer: loads the rows behind a number and links each to its chat or detail page. */
export function DrillDrawer({ spec, onClose }: { spec: DrillSpec | null; onClose: () => void }) {
  const { rangeParams, excludeInternal } = useFilters();
  const [data, setData] = useState<any[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (!spec) return;
    setData(null); setErr(null);
    const qs = new URLSearchParams();
    const params: Record<string, any> = { ...(spec.useRange === false ? {} : rangeParams()), exclude_internal: excludeInternal, ...(spec.params ?? {}) };
    Object.entries(params).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== "") qs.set(k, String(v)); });
    apiFetch(`${spec.path}?${qs}`).then(async (r) => {
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail ?? r.statusText);
      setData(d.items ?? d);
    }).catch((e) => setErr(e.message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [spec]);
  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [onClose]);
  if (!spec) return null;
  return (
    <div className="drawer-back" onClick={onClose}>
      <aside className="drawer" onClick={(e) => e.stopPropagation()} role="dialog" aria-label={spec.title}>
        <div className="drawer-head">
          <h2>↘ {spec.title}</h2>
          <button className="btn" onClick={onClose}>Close</button>
        </div>
        {spec.note && <div className="muted small" style={{ marginBottom: 8 }}>{spec.note}</div>}
        {err ? <div className="error">{err}</div> : !data ? <Loading /> : (
          <>
            <div className="muted small" style={{ marginBottom: 6 }}>{data.length} rows{data.length >= 200 ? " (newest 200)" : ""} · click a row to open it</div>
            <Table rows={data} cols={spec.cols} onRow={spec.rowLink ? (r) => { const to = spec.rowLink!(r); if (to) window.open(to, "_blank"); } : undefined} />
          </>
        )}
      </aside>
    </div>
  );
}

export const SEV_LABEL: Record<string, string> = {
  critical: "Critical", warning: "Warning", info: "Info", ok: "OK", high: "High", medium: "Medium", low: "Low",
};
export function SevBadge({ sev }: { sev: string }) {
  return (
    <span className={`badge sev-${sev}`}>
      <span className="dot" />
      {SEV_LABEL[sev] ?? sev}
    </span>
  );
}

export type Series = { key: string; label: string; color: string };

function TT({ active, payload, label, fmt, labelFmt }: any) {
  if (!active || !payload?.length) return null;
  return (
    <div className="tt">
      <div className="tt-title">{labelFmt ? labelFmt(label) : label}</div>
      {payload.map((p: any) => (
        <div className="tt-row" key={p.dataKey}>
          <span>
            <i style={{ background: p.color }} />
            {p.name}
          </span>
          <b>{fmt ? fmt(p.value) : p.value}</b>
        </div>
      ))}
    </div>
  );
}

function Legend({ series }: { series: Series[] }) {
  if (series.length < 2) return null;
  return (
    <div className="chart-legend">
      {series.map((s) => (
        <span key={s.key}>
          <i style={{ background: s.color }} />
          {s.label}
        </span>
      ))}
    </div>
  );
}

const axisProps = {
  tick: { fill: "var(--text-muted)", fontSize: 11 },
  axisLine: { stroke: "var(--axis)" },
  tickLine: false,
} as const;

export function TimeLines({ data, x = "date", series, height = 240, fmt, yFmt }: {
  data: any[]; x?: string; series: Series[]; height?: number; fmt?: (v: number) => string; yFmt?: (v: number) => string;
}) {
  return (
    <>
      <Legend series={series} />
      <ResponsiveContainer width="100%" height={height}>
        <LineChart data={data} margin={{ top: 6, right: 12, left: 0, bottom: 0 }}>
          <CartesianGrid stroke="var(--grid)" vertical={false} />
          <XAxis dataKey={x} tickFormatter={fmtDate} {...axisProps} minTickGap={24} />
          <YAxis {...axisProps} axisLine={false} width={48} allowDecimals={false} tickFormatter={yFmt} />
          <Tooltip content={<TT fmt={fmt} labelFmt={fmtDate} />} cursor={{ stroke: "var(--axis)", strokeWidth: 1 }} />
          {series.map((s) => (
            <Line key={s.key} type="linear" dataKey={s.key} name={s.label} stroke={s.color}
                  strokeWidth={2} dot={data.length <= 12 ? { r: 3, strokeWidth: 0, fill: s.color } : false}
                  isAnimationActive={false} activeDot={{ r: 4, strokeWidth: 2, stroke: "var(--surface-1)" }} />
          ))}
        </LineChart>
      </ResponsiveContainer>
    </>
  );
}

export function Bars({ data, x, series, height = 240, stacked, fmt, xFmt, yFmt, layout = "horizontal", labels, allTicks }: {
  data: any[]; x: string; series: Series[]; height?: number; stacked?: boolean;
  fmt?: (v: number) => string; xFmt?: (v: any) => string; yFmt?: (v: number) => string; layout?: "horizontal" | "vertical";
  /** each bar's value written on it (the last series' when stacked) */
  labels?: boolean;
  /** every category named on the axis, none skipped to make room (a few bars only) */
  allTicks?: boolean;
}) {
  const vertical = layout === "vertical";
  return (
    <>
      <Legend series={series} />
      <ResponsiveContainer width="100%" height={height}>
        <BarChart data={data} layout={layout} margin={{ top: labels && !vertical ? 18 : 6, right: 12, left: 0, bottom: 0 }} barCategoryGap="25%">
          <CartesianGrid stroke="var(--grid)" vertical={vertical} horizontal={!vertical} />
          {vertical ? (
            <>
              <XAxis type="number" {...axisProps} allowDecimals={false} tickFormatter={yFmt} />
              <YAxis type="category" dataKey={x} {...axisProps} width={130} tickFormatter={xFmt} />
            </>
          ) : (
            <>
              <XAxis dataKey={x} {...axisProps} tickFormatter={xFmt} minTickGap={16} interval={allTicks ? 0 : undefined} />
              <YAxis {...axisProps} axisLine={false} width={48} allowDecimals={false} tickFormatter={yFmt} />
            </>
          )}
          <Tooltip content={<TT fmt={fmt} labelFmt={xFmt} />} cursor={{ fill: "var(--surface-2)" }} />
          {series.map((s, i) => {
            const last = i === series.length - 1;
            const r: [number, number, number, number] = vertical ? [0, 4, 4, 0] : [4, 4, 0, 0];
            return (
              <Bar key={s.key} dataKey={s.key} name={s.label} fill={s.color} stackId={stacked ? "a" : undefined}
                   radius={!stacked || last ? r : [0, 0, 0, 0]} stroke="var(--surface-1)" strokeWidth={stacked ? 2 : 0}
                   maxBarSize={36} isAnimationActive={false}>
                {labels && last && <LabelList dataKey={s.key} position={vertical ? "right" : "top"} className="bar-label"
                                              formatter={fmt ?? fmtNum} />}
              </Bar>
            );
          })}
        </BarChart>
      </ResponsiveContainer>
    </>
  );
}

export function Table({ cols, rows, onRow, empty, cards, expand }: {
  cols: { key: string; label: string; num?: boolean; info?: string; render?: (r: any) => ReactNode }[];
  rows: any[]; onRow?: (r: any) => void; empty?: string;
  /** At 800px and narrower, show each row as a stacked card (labels from the column headings). */
  cards?: boolean;
  /** Accordion: a ▸ on each row (or a click on the row outside its links and controls) opens this full-width panel below it. */
  expand?: (r: any) => ReactNode;
}) {
  const [open, setOpen] = useState<Set<unknown>>(new Set());
  if (!rows?.length) return <Empty text={empty} />;
  const keyOf = (r: any, i: number) => r.id ?? r.session_id ?? i;
  const flip = (k: unknown) => setOpen((s) => { const n = new Set(s); if (n.has(k)) n.delete(k); else n.add(k); return n; });
  return (
    <div className={`table-wrap${cards ? " cards-mobile" : ""}`}>
      <div className="table-scroll">
      <table>
        <thead>
          <tr>{expand && <th className="exp" aria-label="Details" />}{cols.map((c) => <th key={c.key} className={c.num ? "num" : ""}>{c.label}{c.info && <Info k={c.info} />}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((r, i) => {
            const k = keyOf(r, i);
            const isOpen = !!expand && open.has(k);
            return (
              <Fragment key={k}>
                <tr className={[onRow || expand ? "click" : "", isOpen ? "is-open" : ""].join(" ").trim()}
                    onClick={(e) => {
                      if (onRow) onRow(r);
                      else if (expand && !(e.target as HTMLElement).closest("a, button, input, select, label")) flip(k);
                    }}>
                  {expand && (
                    <td className="exp">
                      <button className="exp-btn" aria-expanded={isOpen} aria-label={isOpen ? "Hide details" : "Show details"}
                              onClick={(e) => { e.stopPropagation(); flip(k); }}>{isOpen ? "▾" : "▸"}</button>
                    </td>
                  )}
                  {cols.map((c) => (
                    <td key={c.key} className={c.num ? "num" : ""} data-label={c.label}>{c.render ? c.render(r) : r[c.key] ?? "—"}</td>
                  ))}
                </tr>
                {isOpen && <tr className="expand-row"><td colSpan={cols.length + 1}>{expand!(r)}</td></tr>}
              </Fragment>
            );
          })}
        </tbody>
      </table>
      </div>
    </div>
  );
}

/** A section that couldn't be read: muted text, the reason on hover. */
export const Broken = ({ why }: { why?: string }) => <div className="muted" title={why}>Couldn't read this</div>;

/** A tile whose section couldn't be read: "—", a plain sub, the reason on hover. */
export const BrokenKpi = ({ label, why }: { label: string; why?: string }) => (
  <div title={why}><KpiC label={label} n={null} sub="Couldn't read this" /></div>
);

/** The small "now" tag beside live numbers. */
export const NowTag = () => <span className="now-tag">now</span>;

/** Previous/Next with "a–b of N". The page keeps its own offset and gets the new one through onChange. */
export function Pager({ offset, total, limit, onChange, loading, prev = "Previous", next = "Next", noun, compact }: {
  offset: number; total?: number | null; limit: number; onChange: (offset: number) => void; loading?: boolean;
  prev?: string; next?: string; /** what is counted, for the empty "0 chats" text */ noun: string; /** tighter spacing */ compact?: boolean;
}) {
  return (
    <div style={{ display: "flex", gap: compact ? 8 : 10, alignItems: "center", marginTop: compact ? 10 : 12, flexWrap: "wrap" }}>
      <button className="btn" disabled={offset === 0 || loading} onClick={() => onChange(Math.max(0, offset - limit))}>{prev}</button>
      <button className="btn" disabled={total == null || offset + limit >= total || loading} onClick={() => onChange(offset + limit)}>{next}</button>
      <span className="muted small">
        {total ? `${fmtNum(offset + 1)}–${fmtNum(Math.min(offset + limit, total))} of ${fmtNum(total)}` : `0 ${noun}`}
      </span>
    </div>
  );
}
