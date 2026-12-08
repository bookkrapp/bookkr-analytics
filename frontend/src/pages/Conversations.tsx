// Conversations (spec 5.14): the chats created in the range, newest first, 50 per page. Each row opens /chats/:id.
import { useEffect, useRef } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useApi } from "../api";
import { useFilters } from "../filters";
import { JOURNEYS } from "../journeys";
import { Card, ErrorBox, Loading, Table } from "../components";
import { fmtIST, fmtNum } from "../format";
import { PageHeader } from "../nav";

const PAGE = 50;
type Flag = "any" | "yes" | "no";
const FLAGS: { v: Flag; label: string }[] = [{ v: "any", label: "Any" }, { v: "yes", label: "Yes" }, { v: "no", label: "No" }];

const PRODUCTS = [{ v: "any", label: "Any" }, { v: "flights", label: "Flights" }, { v: "hotels", label: "Hotels" }];
const JOURNEY_CHIPS = [{ v: "any", label: "Any" }, ...JOURNEYS.map((j) => ({ v: j.v, label: `${j.icon} ${j.label}` }))];

function Chips({ label, value, onPick, options = FLAGS }: { label: string; value: string; onPick: (v: string) => void; options?: { v: string; label: string }[] }) {
  return (
    <span style={{ display: "inline-flex", gap: 8, alignItems: "center" }}>
      <span className="muted small">{label}</span>
      <span className="seg" role="group" aria-label={label}>
        {options.map((f) => <button key={f.v} className={value === f.v ? "on" : ""} onClick={() => onPick(f.v)}>{f.label}</button>)}
      </span>
    </span>
  );
}

export default function Conversations() {
  const nav = useNavigate();
  const [sp, setSp] = useSearchParams();
  const flag = (k: string): Flag => (sp.get(k) === "yes" ? "yes" : sp.get(k) === "no" ? "no" : "any");
  const booked = flag("booked"), group = flag("group");
  const pick = (k: string, options: { v: string }[]) => (options.some((o) => o.v === sp.get(k)) ? sp.get(k)! : "any");
  const journey = pick("journey", JOURNEY_CHIPS), product = pick("product", PRODUCTS);
  // A new range starts on the first page: the offset is dropped from the URL in an effect, and read as 0 meanwhile.
  const rangeKey = JSON.stringify(useFilters().rangeParams());
  const seenRange = useRef(rangeKey);
  const rangeChanged = seenRange.current !== rangeKey;
  const offset = rangeChanged ? 0 : Math.max(0, Number(sp.get("offset")) || 0);
  useEffect(() => {
    if (seenRange.current === rangeKey) return;
    seenRange.current = rangeKey;
    if (sp.has("offset")) {
      const n = new URLSearchParams(sp);
      n.delete("offset");
      setSp(n, { replace: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rangeKey]);
  const set = (k: string, v: string | null) => {
    const n = new URLSearchParams(sp);
    v && v !== "any" && v !== "0" ? n.set(k, v) : n.delete(k);
    if (k !== "offset") n.delete("offset"); // a new filter starts on the first page
    setSp(n);
  };
  const { data, error, loading, fresh } = useApi("/api/chats", { booked, group, journey, product, offset });
  const head = <PageHeader path="/conversations" />;

  const body = () => {
    // useApi keeps the last answer while a new one loads or fails: only show data fetched with the current params
    if (error && !fresh) return <ErrorBox error={error} />;
    if (!data || !fresh || loading) return <Loading />;
    if (!data.rows) return <span className="muted" title={data.errors?.list}>Couldn't read this</span>;
    const last = Math.min(offset + data.rows.length, data.total);
    return (
      <>
        <Table cards rows={data.rows} empty="No chats match these filters."
               onRow={(r) => nav(`/chats/${r.id}`)}
               cols={[
                 { key: "created_at", label: "Started", render: (r) => fmtIST(r.created_at) },
                 { key: "user", label: "User", render: (r) => (r.user?.guest ? `Guest ${r.user.id_short ?? ""}` : r.user?.id_short ?? "—") },
                 { key: "messages", label: "Messages", num: true },
                 { key: "searches", label: "Searches", num: true },
                 { key: "booked", label: "Booked", render: (r) => (r.booked ? `Yes${r.product_booked ? ` (${r.product_booked})` : ""}` : "—") },
                 { key: "is_group", label: "Group", render: (r) => (r.is_group ? "Group" : "—") },
               ]} />
        <div style={{ display: "flex", gap: 10, alignItems: "center", marginTop: 12, flexWrap: "wrap" }}>
          <button className="btn" disabled={offset === 0} onClick={() => set("offset", String(Math.max(0, offset - PAGE)))}>← Newer</button>
          <button className="btn" disabled={offset + PAGE >= data.total} onClick={() => set("offset", String(offset + PAGE))}>Older →</button>
          <span className="muted small">{data.total ? `${fmtNum(offset + 1)}–${fmtNum(last)} of ${fmtNum(data.total)}` : "0 chats"}</span>
        </div>
      </>
    );
  };

  return (
    <div style={{ display: "grid", gap: 14 }}>
      {head}
      <Card>
        <div style={{ display: "flex", gap: 16, flexWrap: "wrap", marginBottom: 12 }}>
          <Chips label="Booked" value={booked} onPick={(v) => set("booked", v)} />
          <Chips label="Group chat" value={group} onPick={(v) => set("group", v)} />
          <Chips label="Product booked" value={product} options={PRODUCTS} onPick={(v) => set("product", v)} />
        </div>
        <div style={{ display: "flex", gap: 16, flexWrap: "wrap", marginBottom: 12 }}>
          <Chips label="Journey" value={journey} options={JOURNEY_CHIPS} onPick={(v) => set("journey", v)} />
        </div>
        {body()}
      </Card>
    </div>
  );
}
