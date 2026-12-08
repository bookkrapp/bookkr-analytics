// Funnel (live, spec §5.8): how far chats get, from the first message to a booking, and where they stop. Read live
// for the chats started in the range. The headline and the stages load with the page; the other sections load the
// first time they are opened. The journey filter applies to the stages and to speed & effort.
import { KeyboardEvent, ReactNode, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { getJSON, useApi } from "../api";
import { Card, ErrorBox, Info, KpiC, Loading, Table } from "../components";
import type { Cmp, TableCol } from "../components";
import { useFilters } from "../filters";
import { fmtIST, fmtNum, fmtPct } from "../format";
import JourneyPick, { useJourney } from "../JourneyPick";
import { JOURNEY_LABEL } from "../journeys";
import { PageHeader } from "../nav";
import { isFor } from "./Home";

// "Booked" here counts chats STARTED in the range that have a confirmed booking (whenever it was made), so it differs
// from the Bookings page, which counts bookings created in the range.
const STAGE_INFO: Record<number, string> = { 2: "stage_engaged", 3: "stage_intent", 5: "fl_results", 6: "fl_booked", 7: "fl_booked" };
const STEP_LABEL: Record<string, string> = {
  fare: "Fare chosen", travellers: "Traveller details", review: "Review", extras: "Extras (baggage, meals)",
  seats: "Seats", rules: "Fare rules", payment: "Payment",
};
const stepLabel = (s?: string | null) => (s ? STEP_LABEL[s] ?? s : "—");
/** A number shown on a tile but not compared with the previous period. */
const one = (value: any): Cmp => ({ value, prev: null, change: null });
const perHundred = (v: number) => v.toFixed(1);
const share = (part?: number | null, whole?: number | null) => (part != null && whole ? `${((100 * part) / whole).toFixed(1)}%` : "—");
const journeyName = (j: string) => (j ? JOURNEY_LABEL[j] ?? j : "all journeys");

/** A section that couldn't be read; the reason shows on hover. */
const Broken = ({ error }: { error?: string }) => <div className="muted" title={error}>Couldn't read this</div>;

type ListSpec = { title: string; path: string; params: Record<string, any>; cols: TableCol[]; link: (r: any) => string | null };

const CHAT_COLS: TableCol[] = [
  { key: "created_at", label: "Started", render: (r) => fmtIST(r.created_at) },
  { key: "user", label: "User", render: (r) => <>{r.user?.id_short}{r.user?.guest && <span className="tag">guest</span>}</> },
  { key: "messages", label: "Messages", num: true },
  { key: "searches", label: "Searches", num: true },
  { key: "booked", label: "Booked", render: (r) => r.product_booked ?? "—" },
  { key: "is_group", label: "Group", render: (r) => (r.is_group ? "yes" : "") },
];
const ATTEMPT_COLS: TableCol[] = [
  { key: "started_at", label: "Started", render: (r) => fmtIST(r.started_at) },
  { key: "last_step", label: "Last step", render: (r) => stepLabel(r.last_step) },
  { key: "steps_seen", label: "Steps seen", num: true },
  { key: "payment_opened", label: "Payment opened", render: (r) => (r.payment_opened ? "yes" : "no") },
  { key: "minutes", label: "Minutes", num: true },
  { key: "platform", label: "Platform" },
  { key: "chat", label: "Chat", render: (r) => (r.chat_session_id ? "Open →" : "—") },
];

/** The rows behind a number, 50 a page; a row opens its chat. */
function ListDrawer({ spec, onClose }: { spec: ListSpec; onClose: () => void }) {
  const { rangeParams } = useFilters();
  const nav = useNavigate();
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    setPage(null); setErr(null);
    getJSON(spec.path, { ...rangeParams(), ...spec.params, offset })
      .then((d) => alive && setPage(d))
      .catch((e) => alive && setErr(e.message));
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [offset]);
  useEffect(() => {
    const esc = (e: globalThis.KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [onClose]);
  const listError = page?.errors?.list;
  return (
    <div className="drawer-back" onClick={onClose}>
      <aside className="drawer" onClick={(e) => e.stopPropagation()} role="dialog" aria-label={spec.title}>
        <div className="drawer-head">
          <h2>↘ {spec.title}</h2>
          <button className="btn" onClick={onClose}>Close</button>
        </div>
        {err ? <ErrorBox error={err} /> : !page ? <Loading /> : listError ? <Broken error={listError} /> : (
          <>
            <div className="muted small" style={{ marginBottom: 6 }}>{fmtNum(page.total)} in all · click a row to open its chat</div>
            <Table cards rows={page.rows} cols={spec.cols} empty="Nothing here."
                   onRow={(r) => { const to = spec.link(r); if (to) nav(to); }} />
            {page.total > page.limit && (
              <div className="pager">
                <span className="muted small">{fmtNum(offset + 1)}–{fmtNum(Math.min(offset + page.limit, page.total))} of {fmtNum(page.total)}</span>
                <button className="btn" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - page.limit))}>← Newer</button>
                <button className="btn" disabled={offset + page.limit >= page.total} onClick={() => setOffset(offset + page.limit)}>Older →</button>
              </div>
            )}
          </>
        )}
      </aside>
    </div>
  );
}

/** A card that loads its section the first time it is opened, and keeps it. An open fold starts its request only once the page's main answer for the current range has arrived (`ready`), so a
 *  range change doesn't start the main reads and every open fold's reads at the same moment. */
function Fold({ title, info, ready, children }: { title: string; info?: string; ready: boolean; children: ReactNode }) {
  const [opened, setOpened] = useState(false);
  return (
    <details className="card fold" onToggle={(e) => e.currentTarget.open && setOpened(true)}>
      <summary><h2>{title}{info && <Info k={info} />}</h2></summary>
      {opened && (ready ? children : <Loading />)}
    </details>
  );
}

/** One bar of a funnel; with `onOpen` the row opens the rows behind it. */
function Bar({ label, info, note, n, top, pct, color, onOpen }: {
  label: ReactNode; info?: string; note?: ReactNode; n: number; top: number; pct?: number | null; color?: string; onOpen?: () => void;
}) {
  const open = onOpen && {
    role: "button", tabIndex: 0, onClick: onOpen,
    onKeyDown: (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onOpen(); } },
  };
  return (
    <div className={`funnel-row${onOpen ? " click" : ""}`} {...open}>
      <div>{label}{info && <Info k={info} />}{note && <div className="muted small">{note}</div>}</div>
      <div className="funnel-bar"><div style={{ width: `${(100 * n) / Math.max(top, 1)}%`, ...(color ? { background: color } : {}) }} /></div>
      <div className="funnel-num">{fmtNum(n)}<span className="muted">{pct != null ? `${pct}%` : ""}</span></div>
    </div>
  );
}

/** A section read by /api/funnel/part, or null while the answer is for another range or journey. */
function usePart(name: string, journey = "") {
  const { rangeParams } = useFilters();
  const { data, error, loading } = useApi("/api/funnel/part", { name, journey: journey || undefined });
  const fresh = data && isFor(data.range, rangeParams()) && (data.journey ?? "") === journey ? data : null;
  const wait = loading || !error ? <Loading /> : <ErrorBox error={error} />;
  return { part: fresh, wait, broken: fresh && !fresh.data ? <Broken error={fresh.errors?.[name]} /> : null };
}

function Effort({ journey }: { journey: string }) {
  const { part, wait, broken } = usePart("effort", journey);
  if (!part) return wait;
  if (broken) return broken;
  const e = part.data;
  const ofChats = (c: Cmp) => `${fmtPct(c?.value)} of chats`;
  return (
    <>
      <div className="muted small" style={{ marginBottom: 8 }}>{journeyName(journey)}</div>
      <div className="kpis">
        <KpiC label="Chats" n={e.chats} fmt={fmtNum} />
        <KpiC label="Messages a user typed" n={e.avg_user_msgs} info="avg_user_msgs" sub="average a chat" />
        <KpiC label="Messages before the first search" n={e.median_msgs_to_search} info="msgs_to_search" sub="median" />
        <KpiC label="Minutes to the first search" n={e.median_minutes_to_search} info="minutes_to_search" sub="median" />
        <KpiC label="Chats with no search" n={e.no_search} fmt={fmtNum} info="fl_no_search" sub={ofChats(e.no_search_pct)} />
        <KpiC label="Flow never settled" n={e.unresolved} fmt={fmtNum} info="unresolved" sub={ofChats(e.unresolved_pct)} />
        <KpiC label="Chats with a failure message" n={e.with_failures} fmt={fmtNum} info="failure_msgs" sub={ofChats(e.with_failures_pct)} />
      </div>
    </>
  );
}

const SIDE_ROWS: [string, string][] = [
  ["chats", "Chats"], ["people", "People"], ["avg_user_msgs", "Messages a user typed (average)"],
  ["searched", "Searched"], ["flight_searched", "Searched flights"], ["hotel_searched", "Searched hotels"],
  ["results_shown", "Results shown"], ["booking_attempted", "Booking attempted"], ["booked", "Booked"],
];

function Steps({ steps }: { steps: any[] }) {
  return <>{steps.map((s) => <Bar key={s.key} label={s.label} n={s.chats} top={steps[0]?.chats} pct={s.pct_of_prev} />)}</>;
}

function Planning() {
  const { part, wait, broken } = usePart("planning");
  if (!part) return wait;
  if (broken) return broken;
  const { sides, planned_steps, direct_steps, people } = part.data;
  const { planned, direct } = sides;
  return (
    <div style={{ display: "grid", gap: 14 }}>
      <div className="kpis">
        <KpiC label="Trip-planning chats" n={one(planned.chats)} fmt={fmtNum} info="planned_chats" sub={`${fmtNum(planned.people)} people`} />
        <KpiC label="Direct-search chats" n={one(direct.chats)} fmt={fmtNum} info="direct_chats" sub={`${fmtNum(direct.people)} people`} />
        <KpiC label="Planning chats booked" n={one(planned.booked_pct)} fmt={fmtPct} sub={`${fmtNum(planned.booked)} chats`} />
        <KpiC label="Direct chats booked" n={one(direct.booked_pct)} fmt={fmtPct} sub={`${fmtNum(direct.booked)} chats`} />
        <KpiC label="People who did both" n={one(people.both)} fmt={fmtNum} info="plan_both_users"
              sub={`${fmtNum(people.planned_only)} only planned · ${fmtNum(people.direct_only)} only searched`} />
      </div>
      <div className="grid g2">
        <Card title="Trip planning, step by step" info="plan_funnel"><Steps steps={planned_steps} /></Card>
        <Card title="Direct search, step by step"><Steps steps={direct_steps} /></Card>
      </div>
      <Table cards rows={SIDE_ROWS.map(([k, label]) => ({ id: k, label, planned: planned[k], direct: direct[k] }))} cols={[
        { key: "label", label: "" },
        { key: "planned", label: "Trip planning", num: true, render: (r) => fmtNum(r.planned) },
        { key: "direct", label: "Searched directly", num: true, render: (r) => fmtNum(r.direct) },
      ]} />
      <div className="muted small">
        {fmtNum(sides.unclear.chats)} chats whose journey isn't clear yet are on neither side. Not compared with the previous period.
      </div>
    </div>
  );
}

function Checkout({ open }: { open: (s: ListSpec) => void }) {
  const [product, setProduct] = useState<"flight" | "hotel">("flight");
  const { part, wait, broken } = usePart("checkout");
  if (!part) return wait;
  if (broken) return broken;
  const p = part.data[product];
  const attempts = (step: string | null, title: string): ListSpec => ({
    title, path: "/api/funnel/checkout", params: { product, step: step ?? undefined }, cols: ATTEMPT_COLS,
    link: (r) => (r.chat_session_id ? `/chats/${r.chat_session_id}` : null),
  });
  const steps: any[] = p.steps;
  return (
    <div style={{ display: "grid", gap: 14 }}>
      <div className="journey-pick" role="group" aria-label="Product">
        <span className="muted small">Product:</span>
        {([["flight", "✈️ Flights"], ["hotel", "🏨 Hotels"]] as const).map(([k, l]) => (
          <button key={k} className={product === k ? "on" : ""} onClick={() => setProduct(k)}>{l}</button>
        ))}
      </div>
      <div className="kpis">
        <KpiC label="Checkout attempts" n={one(p.attempts)} fmt={fmtNum} sub={`from ${fmtNum(p.chats)} chats`}
              onClick={() => open(attempts(null, `All ${product} checkout attempts`))} />
        <KpiC label="Reached payment" n={one(p.payment_opened)} fmt={fmtNum} sub={`${share(p.payment_opened, p.attempts)} of attempts`} />
        <KpiC label="Confirmed bookings" n={one(p.confirmed)} fmt={fmtNum} sub="in the range" />
      </div>
      <Card title={`Checkout steps · ${product === "flight" ? "flights" : "hotels"}`} info="fl_checkout"
            right={<span className="muted small">% of the step before · click a step</span>}>
        {steps.length === 0 ? <div className="muted">No checkout steps in this range.</div> : steps.map((s, i) => (
          <Bar key={s.step} label={stepLabel(s.step)} n={s.viewed} top={p.attempts} color="var(--series-2)"
               pct={i ? Math.round((1000 * s.viewed) / Math.max(steps[i - 1].viewed, 1)) / 10 : null}
               note={`${fmtNum(s.completed)} completed${s.skipped ? ` · ${fmtNum(s.skipped)} skipped` : ""} · ${fmtNum(s.ended_here)} ended here`}
               onOpen={() => open(attempts(s.step, `Attempts that ended at: ${stepLabel(s.step)}`))} />
        ))}
      </Card>
    </div>
  );
}

const HEADLINE: [string, (h: any) => Cmp, (v: any) => ReactNode, string][] = [
  ["Chats", (h) => h.chats, fmtNum, "fl_chats"],
  ["Flight searches", (h) => h.flight_searches, fmtNum, "flight_searches"],
  ["Hotel searches", (h) => h.hotel_searches, fmtNum, "hotel_searches"],
  ["Flight bookings per 100 searches", (h) => h.bookings_per_100?.flights, perHundred, "fl_per_100"],
  ["Hotel bookings per 100 searches", (h) => h.bookings_per_100?.hotels, perHundred, "fl_per_100"],
];

export default function FunnelLive() {
  const { rangeParams } = useFilters();
  const [journey, setJourney] = useJourney();
  const [drill, setDrill] = useState<ListSpec | null>(null);
  const { data, error, loading } = useApi("/api/funnel", { journey: journey || undefined });
  // useApi keeps the last answer while another range or journey loads: never show it under the new choice. Only the
  // headline and the stages wait here; the sections below stay open and wait on their own.
  const fresh = data && isFor(data.range, rangeParams()) ? data : null;
  const current = fresh && (fresh.journey ?? "") === journey ? fresh : null;
  const wait = loading || !error ? <Loading /> : <ErrorBox error={error} />;
  // open folds wait for the main answer, but not for ever: if it failed, they load their own parts anyway
  const foldsReady = !!current || (!loading && !!error);
  const errors: Record<string, string> = fresh?.errors ?? {};
  const h = fresh?.headline;
  const stages: any[] | null = current?.stages ?? null;
  const stageList = (s: any): ListSpec => ({
    title: `${s.stage === 7 ? "Chats that booked" : `Chats that stopped at: ${s.label}`} · ${journeyName(journey)}`,
    path: "/api/funnel/stage", params: { stage: s.stage, journey: journey || undefined }, cols: CHAT_COLS,
    link: (r) => `/chats/${r.id}`,
  });

  return (
    <>
      <PageHeader path="/conversion" />
      <div style={{ display: "grid", gap: 14 }}>
        <div className="muted small">How far do chats get, from the first message to a booking, and where do they stop?{fresh && ` · ${fresh.range?.label}`}</div>

        {!fresh ? wait : (
          <div className="kpis">
            {HEADLINE.map(([label, pick, fmt, info]) => h
              ? <KpiC key={label} label={label} n={pick(h)} fmt={fmt} info={info} />
              : <div key={label} title={errors.headline}><KpiC label={label} n={null} sub="Couldn't read this" /></div>)}
          </div>
        )}

        <div>
          <JourneyPick journey={journey} set={setJourney} />
          <div className="muted small">The journey applies to the conversion stages and to speed & effort.</div>
        </div>

        <Card title={`Conversion stages · ${journeyName(journey)}`} info="fl_stages"
              right={<span className="muted small">% of the stage before · click a stage</span>}>
          {!current ? wait : stages ? stages.map((s) => (
            <Bar key={s.stage} label={s.label} info={STAGE_INFO[s.stage]} n={s.chats} top={stages[0].chats} pct={s.pct_of_prev}
                 note={s.stage === 7 ? `${fmtPct(s.pct_of_start)} of chats` : `${fmtNum(s.stopped)} stopped here`}
                 onOpen={() => setDrill(stageList(s))} />
          )) : <Broken error={errors.stages} />}
        </Card>

        <Fold title="Journeys compared" info="fl_journeys" ready={foldsReady}>
          {!fresh ? wait : fresh.journeys ? (
            <Table cards rows={fresh.journeys} onRow={(r) => setJourney(r.journey)} cols={[
              { key: "journey", label: "Journey", render: (r) => JOURNEY_LABEL[r.journey] ?? r.journey },
              { key: "chats", label: "Chats", num: true, render: (r) => fmtNum(r.chats) },
              { key: "booked", label: "Booked", num: true, render: (r) => fmtNum(r.booked) },
              { key: "booked_pct", label: "Booked %", num: true, render: (r) => fmtPct(r.booked_pct) },
            ]} />
          ) : <Broken error={errors.journeys} />}
        </Fold>
        <Fold title="Speed & effort" ready={foldsReady}><Effort journey={journey} /></Fold>
        <Fold title="Trip planning vs direct search" info="fl_planning" ready={foldsReady}><Planning /></Fold>
        <Fold title="Checkout steps" ready={foldsReady}><Checkout open={setDrill} /></Fold>

        {fresh && <div className="muted small">{fmtNum(fresh.excluded_accounts)} team and test accounts left out</div>}
      </div>
      {drill && <ListDrawer key={`${drill.path}?${JSON.stringify(drill.params)}`} spec={drill} onClose={() => setDrill(null)} />}
    </>
  );
}
