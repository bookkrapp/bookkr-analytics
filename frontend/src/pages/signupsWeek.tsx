// New accounts per IST day for the last 7 days, today included (TV Stats' "daily joins"): on Home and Users › Sign-ups.
import { Bars, Broken } from "../components";
import { fmtWeekday } from "../format";

export function SignupsWeekChart({ rows, why }: { rows: { day: string; signups: number }[] | null | undefined; why?: string }) {
  if (rows == null) return <Broken why={why} />;
  return <Bars data={rows} x="day" xFmt={fmtWeekday} height={170} labels allTicks
               series={[{ key: "signups", label: "Sign-ups", color: "var(--series-1)" }]} />;
}
