// Bookings › Payments: Razorpay attempts, success rate, reasons and refunds (GET /api/bookings/payments and /payments/list).
import { useState } from "react";
import { useApi } from "../api";
import { Card, ErrorBox, KpiC, Loading, Table, TimeLines } from "../components";
import { useFilters } from "../filters";
import { fmtINR, fmtIST, fmtNum } from "../format";
import { Chips, isFor } from "./bookingsShared";

const METHODS: [string, string][] = [["all", "All methods"], ["upi", "UPI"], ["card", "Card"], ["netbanking", "Netbanking"], ["other", "Other"]];
const STATUSES: [string, string][] = [["all", "All"], ["succeeded", "Succeeded"], ["failed", "Failed"], ["pending", "Pending"]];
const PAGE = 50;

export default function PaymentsTab({ openDetail }: { openDetail: (product: string, id: string) => void }) {
  const { rangeParams } = useFilters();
  const [method, setMethod] = useState("all");
  const [status, setStatus] = useState("all");
  const fk = JSON.stringify([method, status, rangeParams()]);
  const [page, setPage] = useState({ fk, offset: 0 });
  const offset = page.fk === fk ? page.offset : 0;
  const setOffset = (o: number) => setPage({ fk, offset: o });
  const { data, error, loading } = useApi("/api/bookings/payments");
  const list = useApi("/api/bookings/payments/list", {
    offset, ...(method !== "all" ? { method } : {}), ...(status !== "all" ? { status } : {}) });

  let top = null;
  if (error && !data) top = <ErrorBox error={error} />;
  else if (loading && !data) top = <Loading />;
  else if (data && !isFor(data.range, rangeParams())) top = loading || !error ? <Loading /> : <ErrorBox error={error} />;
  else if (data) {
    const n = data.numbers, errs: Record<string, string> = data.errors ?? {};
    const bm = n?.by_method ?? {};
    const chart = data.daily && data.daily.length >= 2 ? data.daily : null;
    top = (
      <>
        {n ? (
          <>
            <div className="kpis">
              <KpiC label="Payment attempts" n={n.attempts} fmt={fmtNum} />
              <KpiC label="Success rate" n={n.success_pct} fmt={(v) => `${v}%`} />
              <KpiC label="Succeeded" n={n.succeeded} fmt={fmtNum} />
              <KpiC label="Failed" n={n.failed} fmt={fmtNum} />
              <KpiC label="Pending" n={n.pending} fmt={fmtNum} />
            </div>
            <Card title="By method" right={<span className="muted small">click a row to filter the attempts</span>}>
              <Table cards rows={Object.entries(bm).map(([k, v]: [string, any]) => ({ id: k, method: k, ...v }))}
                onRow={(r) => setMethod(r.method)} cols={[
                  { key: "method", label: "Method", render: (r) => METHODS.find(([k]) => k === r.method)?.[1] ?? r.method },
                  { key: "attempts", label: "Attempts", num: true, render: (r) => fmtNum(r.attempts?.value) },
                  { key: "succeeded", label: "Succeeded", num: true, render: (r) => fmtNum(r.succeeded?.value) },
                  { key: "rate", label: "Success", num: true, render: (r) => (r.attempts?.value ? `${Math.round(100 * (r.succeeded?.value ?? 0) / r.attempts.value)}%` : "—") },
                ]} />
            </Card>
          </>
        ) : <ErrorBox error={errs.numbers ?? "numbers couldn't be read"} />}
        <div className="cols2">
          <Card title="Why payments failed">
            {data.reasons == null ? <div className="muted">Couldn't read this</div> : (
              <Table cards rows={data.reasons.map((r: any, i: number) => ({ ...r, id: i }))} empty="No failures in this range." cols={[
                { key: "label", label: "Reason", render: (r) => <span className="wrap">{r.label}</span> },
                { key: "count", label: "Attempts", num: true, render: (r) => fmtNum(r.count) },
              ]} />
            )}
          </Card>
          <Card title="Refunds">
            {data.refunds == null ? <div className="muted">Couldn't read this</div> : (
              <>
                <div>{fmtNum(data.refunds.count)} refunds · {fmtINR(data.refunds.inr)}</div>
                <div className="muted small">
                  {Object.entries(data.refunds.by_status ?? {}).map(([k, v]) => `${k.toLowerCase()} ${v}`).join(" · ") || "—"}
                </div>
              </>
            )}
          </Card>
        </div>
        {chart && (
          <Card title="Attempts per day">
            <TimeLines data={chart} x="day" height={220} series={[
              { key: "attempts", label: "Attempts", color: "var(--series-1)" },
              { key: "succeeded", label: "Succeeded", color: "var(--series-2)" }]} />
          </Card>
        )}
      </>
    );
  }

  const L = list.data;
  return (
    <div style={{ display: "grid", gap: 14 }}>
      {top}
      <Card title="Payment attempts">
        <div style={{ display: "grid", gap: 8, marginBottom: 10 }}>
          <Chips value={method} options={METHODS} onChange={setMethod} />
          <Chips value={status} options={STATUSES} onChange={setStatus} />
        </div>
        {!list.fresh ? (list.error ? <ErrorBox error={list.error} /> : <Loading />) : !L ? <Loading /> : L.rows == null ? (
          <ErrorBox error={Object.values(L.errors ?? {})[0] as string ?? "the list couldn't be read"} />
        ) : (
          <div>
            <Table cards rows={L.rows.map((r: any, i: number) => ({ ...r, id: i }))} empty="No attempts match these filters."
              onRow={(r) => r.product && r.booking_id && openDetail(r.product, r.booking_id)} cols={[
                { key: "at", label: "Time", render: (r) => fmtIST(r.at) },
                { key: "method", label: "Method" },
                { key: "status", label: "Status" },
                { key: "amount_inr", label: "Amount", num: true, render: (r) => fmtINR(r.amount_inr) },
                { key: "error", label: "Error", render: (r) => <span className="wrap">{r.error ?? "—"}</span> },
                { key: "booking", label: "Booking", render: (r) => (r.product && r.booking_id ? (r.product === "hotels" ? "hotel ↗" : "flight ↗") : "—") },
              ]} />
            <div style={{ display: "flex", gap: 8, alignItems: "center", marginTop: 10, flexWrap: "wrap" }}>
              <button className="btn" disabled={offset === 0 || list.loading} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Previous</button>
              <button className="btn" disabled={L.total == null || offset + PAGE >= L.total || list.loading} onClick={() => setOffset(offset + PAGE)}>Next</button>
              <span className="muted small">{L.total ? `${fmtNum(offset + 1)}–${fmtNum(Math.min(offset + PAGE, L.total))} of ${fmtNum(L.total)}` : "0 attempts"}</span>
            </div>
          </div>
        )}
      </Card>
    </div>
  );
}
