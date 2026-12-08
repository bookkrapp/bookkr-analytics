// Bookings › Demand: what people search for against what they book (GET /api/bookings/demand).
import { useApi } from "../api";
import { Card, ErrorBox, KpiC, Loading, Table } from "../components";
import { useFilters } from "../filters";
import { fmtNum } from "../format";
import { isFor } from "./bookingsShared";

function Top({ title, rows, head, missing }: { title: string; rows: any[] | null | undefined; head: string; missing?: string }) {
  return (
    <Card title={title}>
      {rows == null ? <div className="muted" title={missing}>Couldn't read this</div> : (
        <Table cards rows={rows.map((r, i) => ({ ...r, id: i }))} empty="Nothing in this range." cols={[
          { key: "label", label: head, render: (r) => <span className="wrap">{r.label}</span> },
          { key: "n", label: "Count", num: true, render: (r) => fmtNum(r.n) },
        ]} />
      )}
    </Card>
  );
}

export default function DemandTab() {
  const { rangeParams } = useFilters();
  const { data, error, loading } = useApi("/api/bookings/demand");
  if (error && !data) return <ErrorBox error={error} />;
  if (loading && !data) return <Loading />;
  if (!data) return null;
  if (!isFor(data.range, rangeParams())) return loading || !error ? <Loading /> : <ErrorBox error={error} />;
  const n = data.numbers, errs: Record<string, string> = data.errors ?? {};
  const per = (v: any) => `${v}`;
  return (
    <div style={{ display: "grid", gap: 14 }}>
      {n ? (
        <div className="kpis">
          <KpiC label="Flight searches" n={n.flight_searches} fmt={fmtNum} />
          <KpiC label="Hotel searches" n={n.hotel_searches} fmt={fmtNum} />
          <KpiC label="Flights booked per 100 searches" n={n.flights_per_100} fmt={per} />
          <KpiC label="Hotels booked per 100 searches" n={n.hotels_per_100} fmt={per} />
        </div>
      ) : <ErrorBox error={errs.numbers ?? "numbers couldn't be read"} />}
      <div className="cols2">
        <Top title="Flight routes searched" head="Route" rows={data.routes?.searched} missing={errs.routes_searched} />
        <Top title="Flight routes booked" head="Route" rows={data.routes?.booked} missing={errs.routes_booked} />
        <Top title="Airlines booked" head="Airline" rows={data.airlines_booked} missing={errs.airlines_booked} />
        <div />
        <Top title="Cities searched" head="City" rows={data.cities?.searched} missing={errs.cities_searched} />
        <Top title="Hotels booked" head="Hotel" rows={data.cities?.booked} missing={errs.hotels_booked} />
      </div>
    </div>
  );
}
