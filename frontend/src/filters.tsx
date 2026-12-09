import { createContext, useContext, useEffect, useState, ReactNode } from "react";
import { useLocation, useNavigate } from "react-router-dom";

/** The date range at the top: IST calendar presets plus a custom from/to (IST days). Lives in the URL (?range=7d or ?from=&to=). */
export type Preset = "today" | "yesterday" | "7d" | "30d" | "month" | "custom";
export const PRESETS: { key: Preset; label: string; days?: number }[] = [
  { key: "today", label: "Today" },
  { key: "yesterday", label: "Yesterday" },
  { key: "7d", label: "7 days", days: 7 },
  { key: "30d", label: "30 days", days: 30 },
  { key: "month", label: "This month" },
  { key: "custom", label: "Custom" },
];
const isPreset = (v: unknown): v is Preset => PRESETS.some((p) => p.key === v);

export type Compare = "same" | "full";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** IST now as {day of month, last month's short name, days in last month}. */
function istMonthInfo() {
  const ist = new Date(Date.now() + 5.5 * 3600_000);
  const y = ist.getUTCFullYear(), m = ist.getUTCMonth();
  return { day: ist.getUTCDate(), daysLast: new Date(Date.UTC(y, m, 0)).getUTCDate(), mon: MONTHS[(m + 11) % 12] };
}

const compareIn = (search: string): Compare | null => {
  const c = new URLSearchParams(search).get("compare");
  return c === null ? null : c === "full" ? "full" : "same";
};

/** "32% of Nov" is shown as it is; any other change gets the comparison text after it. */
export function chgText(change: string, vsLabel: string): string {
  return change.includes("% of ") ? change : `${change} ${vsLabel}`;
}

type Custom = { from: string; to: string };
type Filters = {
  preset: Preset;
  setPreset: (p: Preset) => void;
  custom: Custom;
  setCustom: (c: Custom) => void;
  /** Kept for old pages that still think in days: 7 or 30 (30 when the preset isn't a day count). */
  days: number;
  /** Always true: internal accounts are always excluded. */
  excludeInternal: true;
  refreshKey: number;
  bumpRefresh: () => void;
  /** Query parameters that send the range to the API. */
  rangeParams: () => Record<string, string | number>;
  rangeLabel: string;
  /** "same": this month vs last month up to the same day; "full": vs the complete last month. Only matters with preset "month". */
  compare: Compare;
  setCompare: (c: Compare) => void;
  /** Text after a change figure: "vs 1–9 Nov", "vs all of Nov", or "vs previous". */
  vsLabel: string;
  /** Short name of last month ("Nov"), for the toggle and "% of Nov". */
  lastMonth: string;
};

const Ctx = createContext<Filters | null>(null);

export function load<T>(key: string, fallback: T): T {
  try {
    const v = localStorage.getItem(key);
    return v === null ? fallback : (JSON.parse(v) as T);
  } catch {
    return fallback;
  }
}

/** A choice kept in this browser (JSON under `key`), `fallback` until one is made. */
export function useStored<T>(key: string, fallback: T): [T, (v: T) => void] {
  const [value, set] = useState<T>(() => load(key, fallback));
  return [value, (v: T) => {
    set(v);
    try { localStorage.setItem(key, JSON.stringify(v)); } catch { /* storage off: kept for this visit only */ }
  }];
}

const fmtDay = (d: string) => (d ? new Date(d + "T00:00:00").toLocaleDateString("en-IN", { day: "2-digit", month: "short" }) : "?");

/** What a query string says about the range, or null when it says nothing. */
function fromSearch(search: string): { preset: Preset; custom?: Custom } | null {
  const sp = new URLSearchParams(search);
  const from = sp.get("from"), to = sp.get("to"), range = sp.get("range");
  if (from && to) return { preset: "custom", custom: { from, to } };
  if (isPreset(range)) return { preset: range };
  return null;
}

/** The query string with the range written into it (other parameters kept). */
function withRange(search: string, preset: Preset, custom: Custom, compare: Compare): string {
  const sp = new URLSearchParams(search);
  sp.delete("range"); sp.delete("from"); sp.delete("to"); sp.delete("compare");
  if (compare === "full") sp.set("compare", "full");
  if (preset === "custom" && custom.from && custom.to) { sp.set("from", custom.from); sp.set("to", custom.to); }
  else sp.set("range", preset);
  const s = sp.toString();
  return s ? `?${s}` : "";
}

export function FiltersProvider({ children }: { children: ReactNode }) {
  const loc = useLocation();
  const navigate = useNavigate();
  const [preset, setPresetState] = useState<Preset>(() => {
    const saved = load<unknown>("ba.range", null);
    return fromSearch(window.location.search)?.preset ?? (isPreset(saved) ? saved : "today");
  });
  const [custom, setCustomState] = useState<Custom>(() => {
    const c = load<Custom>("ba.custom", { from: "", to: "" });
    return fromSearch(window.location.search)?.custom ?? c;
  });
  const [compare, setCompareState] = useState<Compare>(() => {
    return compareIn(window.location.search) ?? (load<unknown>("ba.compare", "same") === "full" ? "full" : "same");
  });
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    try {
      localStorage.setItem("ba.range", JSON.stringify(preset));
      localStorage.setItem("ba.custom", JSON.stringify(custom));
      localStorage.setItem("ba.compare", JSON.stringify(compare));
    } catch {
      /* storage unavailable */
    }
  }, [preset, custom, compare]);

  // URL <-> state. A range in the URL wins (an opened link); with none, the state is written there with replace.
  useEffect(() => {
    const u = fromSearch(loc.search);
    if (!u) {
      navigate({ pathname: loc.pathname, search: withRange(loc.search, preset, custom, compare) }, { replace: true });
      return;
    }
    const uc = compareIn(loc.search) ?? "same";
    if (uc !== compare) setCompareState(uc);
    if (u.preset !== preset) setPresetState(u.preset);
    if (u.custom && (u.custom.from !== custom.from || u.custom.to !== custom.to)) setCustomState(u.custom);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loc.pathname, loc.search]);

  const setPreset = (p: Preset) => {
    setPresetState(p);
    navigate({ pathname: loc.pathname, search: withRange(loc.search, p, custom, compare) }, { replace: true });
  };
  const setCustom = (c: Custom) => {
    setPresetState("custom");
    setCustomState(c);
    navigate({ pathname: loc.pathname, search: withRange(loc.search, "custom", c, compare) }, { replace: true });
  };

  const setCompare = (c: Compare) => {
    setCompareState(c);
    navigate({ pathname: loc.pathname, search: withRange(loc.search, preset, custom, c) }, { replace: true });
  };

  const p = PRESETS.find((x) => x.key === preset)!;
  const days = p.days ?? 30;
  const rangeParams = (): Record<string, string | number> => {
    if (preset === "custom") return custom.from && custom.to ? { from: custom.from, to: custom.to } : { range: "30d", days: 30 };
    if (preset === "month" && compare === "full") return { range: preset, days, compare: "full" };
    return { range: preset, days };
  };
  const mi = istMonthInfo();
  const vsLabel = preset !== "month" ? "vs previous"
    : compare === "full" ? `vs all of ${mi.mon}` : `vs 1–${Math.min(mi.day, mi.daysLast)} ${mi.mon}`;
  const rangeLabel = preset === "custom" ? `${fmtDay(custom.from)} – ${fmtDay(custom.to)}` : p.days ? `Last ${p.days} days` : p.label;
  return (
    <Ctx.Provider
      value={{
        preset, setPreset, custom, setCustom, days, excludeInternal: true,
        refreshKey, bumpRefresh: () => setRefreshKey((k) => k + 1),
        rangeParams, rangeLabel, compare, setCompare, vsLabel, lastMonth: mi.mon,
      }}
    >
      {children}
    </Ctx.Provider>
  );
}

export function useFilters() {
  const c = useContext(Ctx);
  if (!c) throw new Error("FiltersProvider missing");
  return c;
}
