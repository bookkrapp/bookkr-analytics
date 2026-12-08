// Bookings: numbers, one chart and the list of bookings, read live (GET /api/bookings, /api/bookings/list).
// Filters live in the URL (?product=&status=&user=&b=product:id) so Home tiles, the user link and chats can link here.
import { ReactNode, useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { isFor, useApi } from "../api";
import { Card, ErrorBox, Loading, Pager, Table, TimeLines } from "../components";
import type { Cmp } from "../components";
import { chgText, useFilters } from "../filters";
import { fmtINR, fmtINRShort, fmtIST, fmtNum, humanize } from "../format";
import { PageHeader, useSub } from "../nav";
import { Chips } from "./bookingsShared";
import { BookingDetail } from "./BookingDetail";
import PaymentsTab from "./PaymentsTab";
import DemandTab from "./DemandTab";

const STATUS: [string, string][] = [["all", "All attempts"], ["confirmed", "Confirmed"], ["pending", "Pending"],
  ["failed", "Failed"], ["cancelled", "Cancelled"], ["abandoned", "Abandoned"]];
const PRODUCT: [string, string][] = [["all", "Both"], ["flights", "Flights"], ["hotels", "Hotels"]];
const PAGE = 50;
const METRIC: ["count" | "gbv", string][] = [["count", "Count"], ["gbv", "GBV"]];

export default function Bookings() {
  const sub = useSub("/bookings");
  const { sub: key } = useParams();
  const [sp, setSp] = useSearchParams();
  const open = sp.get("b");
  const [oProduct, oId] = open ? [open.slice(0, open.indexOf(":")), open.slice(open.indexOf(":") + 1)] : [null, null];
  const setParam = (changes: Record<string, string | null>, replace = false) => {
    const n = new URLSearchParams(sp);
    Object.entries(changes).forEach(([k, v]) => (v === null ? n.delete(k) : n.set(k, v)));
    setSp(n, { replace });
  };
  const openDetail = (product: string, id: string) => setParam({ b: `${product}:${id}` });
  return (
    <>
      <PageHeader path="/bookings" sub={sub} />
      {sub.key === "payments" ? <PaymentsTab openDetail={openDetail} />
        : sub.key === "demand" ? <DemandTab />
        : <BookingsTab key={key ?? "bookings"} sp={sp} setParam={setParam} openDetail={openDetail} />}
      {open && oProduct && oId && (
        <BookingDetail product={oProduct} id={oId} onOpen={openDetail} onClose={() => setParam({ b: null }, true)} />
      )}
    </>
  );
}

function Pair({ name, f, h, fmt, sub, hint }: {
  name: string; f: Cmp; h: Cmp | null; fmt: (v: any) => ReactNode; sub?: boolean; /** what the row counts, on hover */ hint?: string;
}) {
  const { vsLabel } = useFilters();
  const cell = (c: Cmp) => c == null || c.value == null ? "—" : fmt(c.value);
  const chg = (c: Cmp) => (c?.change ? <span className="chg">{chgText(c.change, vsLabel)}</span> : null);
  return (
    <>
      <div title={hint}>{name}</div>
      <div className="r">{cell(f)}{chg(f)}</div>
      <div className="r">{sub ? "—" : cell(h)}{!sub && chg(h)}</div>
    </>
  );
}

function BookingsTab({ sp, setParam, openDetail }: {
  sp: URLSearchParams; setParam: (c: Record<string, string | null>) => void; openDetail: (p: string, id: string) => void;
}) {
  const { rangeParams } = useFilters();
  const product = PRODUCT.some(([k]) => k === sp.get("product")) ? sp.get("product")! : "all";
  const status = STATUS.some(([k]) => k === sp.get("status")) ? sp.get("status")! : "confirmed";
  const user = sp.get("user");
  // The page offset is tied to the filters it was chosen under, so a filter or range change is back on page 1 in the same render.
  // A user's list is all of their bookings, whenever they were made: the range doesn't apply to it.
  const fk = JSON.stringify([product, status, user, user ? null : rangeParams()]);
  const [page, setPage] = useState({ fk, offset: 0 });
  const offset = page.fk === fk ? page.offset : 0;
  const setOffset = (o: number) => setPage({ fk, offset: o });
  const [metric, setMetric] = useState<"count" | "gbv">("count");

  const { data, error, loading } = useApi("/api/bookings");
  const list = useApi("/api/bookings/list", { product, status, offset, ...(user ? { user } : {}) }, { useDays: !user });

  const numbers = (() => {
    if (error && !data) return <ErrorBox error={error} />;
    if (loading && !data) return <Loading />;
    if (!data) return null;
    if (!isFor(data.range, rangeParams())) return loading || !error ? <Loading /> : <ErrorBox error={error} />;
    const n = data.numbers ?? {};
    const errs: Record<string, string> = data.errors ?? {};
    if (!n.flights && !n.hotels) return <ErrorBox error={Object.values(errs)[0] ?? "numbers couldn't be read"} />;
    const F = n.flights ?? {}, H = n.hotels ?? {};
    const chart = data.daily && data.daily.length >= 2 ? data.daily : null;
    const pick = (k: string) => (metric === "gbv" ? `${k}_gbv` : k);
    return (
      <>
        <Card title="Numbers" right={<span className="muted small">{data.range?.label}</span>}>
          <div className="nums-grid">
            <div className="h" /><div className="h r">Flights</div><div className="h r">Hotels</div>
            <Pair name="Confirmed" f={F.confirmed} h={H.confirmed} fmt={fmtNum} />
            <Pair name="Flights booked" f={F.flights_booked} h={null} fmt={fmtNum} sub
                  hint="One per direction of travel in the confirmed bookings: one-way 1, return 2 (a connection counts once)" />
            <Pair name="Tickets booked" f={F.tickets_booked} h={null} fmt={fmtNum} sub
                  hint="A seat for one traveller on one flight: 2 travellers on a return trip = 4" />
            <Pair name="Room nights" f={null} h={H.room_nights} fmt={fmtNum}
                  hint="Nights × rooms in the confirmed hotel bookings: 1 night in 4 rooms = 4" />
            <Pair name="GBV" f={F.gbv} h={H.gbv} fmt={fmtINR} />
            <Pair name="Card / UPI" f={F.card} h={H.card} fmt={fmtINR} />
            <Pair name="Wallet" f={F.wallet} h={H.wallet} fmt={fmtINR} />
            <Pair name="Used the wallet" f={F.with_wallet} h={H.with_wallet} fmt={fmtNum} />
            <Pair name="Average" f={F.avg} h={H.avg} fmt={fmtINR} />
            <Pair name="Cancelled" f={F.cancelled} h={H.cancelled} fmt={fmtNum} />
            <Pair name="Failed" f={F.failed} h={H.failed} fmt={fmtNum} />
            <Pair name="Abandoned" f={F.abandoned} h={null} fmt={fmtNum} sub />
          </div>
          {Object.keys(errs).length > 0 && (
            <div className="muted small" style={{ marginTop: 8 }} title={Object.entries(errs).map(([k, v]) => `${k}: ${v}`).join("\n")}>
              Some parts couldn't be read: {Object.keys(errs).join(", ")}
            </div>
          )}
        </Card>
        {chart && (
          <Card title="Confirmed per day" right={
            <Chips value={metric} options={METRIC} onChange={(v) => setMetric(v === "gbv" ? "gbv" : "count")} />}>
            <TimeLines data={chart} x="day" height={220} fmt={metric === "gbv" ? fmtINR : undefined}
              yFmt={metric === "gbv" ? fmtINRShort : undefined}
              series={[{ key: pick("flights"), label: "Flights", color: "var(--series-1)" },
                       { key: pick("hotels"), label: "Hotels", color: "var(--series-2)" }]} />
          </Card>
        )}
      </>
    );
  })();

  const L = list.data;
  const total: number | null = L?.total ?? null;
  const rows: any[] = L?.rows ?? [];
  return (
    <div style={{ display: "grid", gap: 14 }}>
      {numbers}
      <Card title="Bookings">
        <div style={{ display: "grid", gap: 8, marginBottom: 10 }}>
          <Chips value={status} options={STATUS} onChange={(v) => setParam({ status: v })} />
          <Chips value={product} options={PRODUCT} onChange={(v) => setParam({ product: v })} />
          {user && (
            <div className="chips">
              <button type="button" className="chip-btn on" onClick={() => setParam({ user: null })}>This user's bookings, all time ✕</button>
            </div>
          )}
        </div>
        {!list.fresh ? (list.error ? <ErrorBox error={list.error} /> : <Loading />) : !L ? <Loading /> : L.rows == null ? (
          <ErrorBox error={Object.values(L.errors ?? {})[0] as string ?? "the list couldn't be read"} />
        ) : (
          <div>
            <Table cards rows={rows} empty={user ? "No bookings match these filters." : "No bookings match these filters in this range."} onRow={(r) => openDetail(r.product, r.id)} cols={[
              { key: "created_at", label: "Created", render: (r) => fmtIST(r.created_at) },
              { key: "product", label: "Product", render: (r) => (r.product === "hotels" ? "Hotel" : "Flight") },
              { key: "route", label: "Route / hotel", render: (r) => <span className="wrap">{r.route ?? "—"}{r.airline ? ` · ${r.airline}` : ""}</span> },
              { key: "travellers", label: "Travellers", num: true, render: (r) => r.travellers ?? "—" },
              { key: "amount_inr", label: "Amount", num: true, render: (r) => fmtINR(r.amount_inr) },
              { key: "wallet_inr", label: "Wallet", num: true, render: (r) => (r.wallet_inr ? fmtINR(r.wallet_inr) : "—") },
              { key: "status", label: "Status", render: (r) => (
                <span title={r.failure_reason ?? undefined}>{humanize(r.status)}
                  {r.failure_reason && <div className="muted small wrap">{r.failure_reason}</div>}</span>) },
              { key: "user", label: "User", render: (r) => (r.guest ? `guest ${r.user}` : r.user) },
              { key: "chat", label: "Chat", render: (r) => (r.chat_session_id ? "yes" : "—") },
            ]} />
            <Pager offset={offset} total={total} limit={PAGE} onChange={setOffset} loading={list.loading} noun="bookings" compact />
          </div>
        )}
      </Card>
    </div>
  );
}
