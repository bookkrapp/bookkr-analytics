// One chat, read live (GET /api/chats/{id}): messages in order, the searches and bookings made in it, and its model calls.
// Text and cards arrive already masked.
import { useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useApi } from "../api";
import { Card, ErrorBox, Loading, Table } from "../components";
import { fmtINR, fmtIST, fmtNum } from "../format";

const label = (s?: string | null) => (s ? s.replace(/_/g, " ").toLowerCase() : "—");
const ROLE: Record<string, string> = { USER: "Customer", ASSISTANT: "Bookkr", SYSTEM: "System" };

function Message({ m }: { m: any }) {
  const [show, setShow] = useState(false);
  const role = ROLE[String(m.role).toUpperCase()] ?? label(m.role);
  const sum = m.card_summary;
  return (
    <div className={`msg${String(m.role).toUpperCase() === "USER" ? " user" : ""}`}>
      <div className="who">{role} · {fmtIST(m.at)}</div>
      {m.text ? <div className="body">{m.text}</div> : null}
      {(m.card_type || m.card != null || sum) && (
        <div style={{ marginTop: 4 }}>
          <span className="chip">{m.card_type ?? "card"}</span>{" "}
          {m.card != null ? (
            <button type="button" className="link-btn small" onClick={() => setShow(!show)}>{show ? "hide card" : "show card"}</button>
          ) : sum ? (
            <span className="muted small">
              {String(sum.type ?? m.card_type ?? "card").replace(/_/g, " ")}: {sum.items == null ? "too large to show" : `${fmtNum(sum.items)} options`}
            </span>
          ) : null}
          {show && m.card != null && <pre>{JSON.stringify(m.card, null, 1)}</pre>}
        </div>
      )}
    </div>
  );
}

export default function Chat() {
  const { id = "" } = useParams();
  const nav = useNavigate();
  const { data, error, loading } = useApi(`/api/chats/${encodeURIComponent(id)}`, {}, { useDays: false });
  const back = <button className="btn" onClick={() => (window.history.length > 1 ? nav(-1) : nav("/bookings/bookings"))}>← Back</button>;
  if (error && !data) return <div style={{ display: "grid", gap: 10 }}>{back}<ErrorBox error={error} /></div>;
  if (loading && !data) return <Loading />;
  if (!data) return null;
  const c = data.chat, errs: Record<string, string> = data.errors ?? {};
  const msgs: any[] | null = data.messages;
  const s = data.searches, bookings: any[] | null = data.bookings, llm: any[] | null = data.llm;
  const failed = Object.keys(errs);
  return (
    <div style={{ display: "grid", gap: 14 }}>
      <div>{back}</div>
      <Card title="Chat">
        {c ? (
          <div>
            Started {fmtIST(c.created_at)} · {c.user?.guest ? "guest" : "account"}
            {c.is_group ? ` · group chat, ${fmtNum(c.members)} members` : ""}
          </div>
        ) : <div className="muted">—</div>}
        {failed.length > 0 && (
          <div className="muted small" style={{ marginTop: 6 }} title={failed.map((k) => `${k}: ${errs[k]}`).join("\n")}>
            Couldn't read: {failed.join(", ")}
          </div>
        )}
      </Card>
      <div className="chat-layout">
        <Card title={`Messages${msgs ? ` (${fmtNum(msgs.length)})` : ""}`}>
          {msgs == null ? <div className="muted">—</div> : msgs.length === 0 ? <div className="muted">No messages.</div> : (
            <div style={{ display: "grid", gap: 8 }}>{msgs.map((m, i) => <Message key={i} m={m} />)}</div>
          )}
        </Card>
        <div style={{ display: "grid", gap: 14 }}>
          <Card title="Bookings">
            {bookings == null ? <div className="muted">—</div> : (
              <Table cards empty="No bookings from this chat." rows={bookings}
                onRow={(r) => nav(`/bookings/bookings?b=${r.product}:${encodeURIComponent(r.id)}`)} cols={[
                  { key: "product", label: "Product", render: (r) => (r.product === "hotels" ? "Hotel" : "Flight") },
                  { key: "status", label: "Status", render: (r) => label(r.status) },
                  { key: "amount_inr", label: "Amount", num: true, render: (r) => fmtINR(r.amount_inr) },
                  { key: "created_at", label: "Created", render: (r) => fmtIST(r.created_at) },
                ]} />
            )}
          </Card>
          <Card title="Flight searches">
            {s?.flights == null ? <div className="muted">—</div> : (
              <Table cards empty="None." rows={s.flights.map((r: any, i: number) => ({ ...r, id: i }))} cols={[
                { key: "route", label: "Route", render: (r) => `${r.from ?? "—"} → ${r.to ?? "—"}` },
                { key: "date", label: "Date", render: (r) => r.date ?? "—" },
                { key: "return_date", label: "Return", render: (r) => r.return_date ?? "—" },
                { key: "adults", label: "Adults", num: true },
                { key: "results", label: "Results", num: true, render: (r) => fmtNum(r.results) },
              ]} />
            )}
          </Card>
          <Card title="Hotel searches">
            {s?.hotels == null ? <div className="muted">—</div> : (
              <Table cards empty="None." rows={s.hotels.map((r: any, i: number) => ({ ...r, id: i }))} cols={[
                { key: "destination", label: "Destination", render: (r) => r.destination ?? "—" },
                { key: "check_in", label: "Check-in", render: (r) => r.check_in ?? "—" },
                { key: "check_out", label: "Check-out", render: (r) => r.check_out ?? "—" },
                { key: "results", label: "Results", num: true, render: (r) => fmtNum(r.results) },
              ]} />
            )}
          </Card>
          <Card title="Model calls">
            {llm == null ? <div className="muted">—</div> : (
              <Table cards empty="None recorded." rows={llm.map((r, i) => ({ ...r, id: i }))} cols={[
                { key: "task", label: "Task" },
                { key: "calls", label: "Calls", num: true },
                { key: "failures", label: "Failures", num: true },
                { key: "avg_ms", label: "Avg ms", num: true, render: (r) => fmtNum(r.avg_ms) },
              ]} />
            )}
          </Card>
        </div>
      </div>
    </div>
  );
}
