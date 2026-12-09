// New accounts per IST day for the last 7 days, today included (TV Stats' "daily joins"): on Home and Users › Sign-ups.
import { Bars, Broken, Card, NowTag } from "../components";
import { fmtWeekday } from "../format";

type Rows = { day: string; signups: number }[] | null | undefined;

export function SignupsWeekChart({ rows, why }: { rows: Rows; why?: string }) {
  if (rows == null) return <Broken why={why} />;
  return <Bars data={rows} x="day" xFmt={fmtWeekday} height={170} labels
               series={[{ key: "signups", label: "Sign-ups", color: "var(--series-1)" }]} />;
}

export function SignupsWeek({ rows, why }: { rows: Rows; why?: string }) {
  return (
    <Card title={<>Sign-ups per day <NowTag /></>} right={<span className="muted small">Last 7 days, whatever the range</span>}>
      <SignupsWeekChart rows={rows} why={why} />
    </Card>
  );
}
