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
};

const Ctx = createContext<Filters | null>(null);

function load<T>(key: string, fallback: T): T {
  try {
    const v = localStorage.getItem(key);
    return v === null ? fallback : (JSON.parse(v) as T);
  } catch {
    return fallback;
  }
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
function withRange(search: string, preset: Preset, custom: Custom): string {
  const sp = new URLSearchParams(search);
  sp.delete("range"); sp.delete("from"); sp.delete("to");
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
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    try {
      localStorage.setItem("ba.range", JSON.stringify(preset));
      localStorage.setItem("ba.custom", JSON.stringify(custom));
    } catch {
      /* storage unavailable */
    }
  }, [preset, custom]);

  // URL <-> state. A range in the URL wins (an opened link); with none, the state is written there with replace.
  useEffect(() => {
    const u = fromSearch(loc.search);
    if (!u) {
      navigate({ pathname: loc.pathname, search: withRange(loc.search, preset, custom) }, { replace: true });
      return;
    }
    if (u.preset !== preset) setPresetState(u.preset);
    if (u.custom && (u.custom.from !== custom.from || u.custom.to !== custom.to)) setCustomState(u.custom);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loc.pathname, loc.search]);

  const setPreset = (p: Preset) => {
    setPresetState(p);
    navigate({ pathname: loc.pathname, search: withRange(loc.search, p, custom) }, { replace: true });
  };
  const setCustom = (c: Custom) => {
    setPresetState("custom");
    setCustomState(c);
    navigate({ pathname: loc.pathname, search: withRange(loc.search, "custom", c) }, { replace: true });
  };

  const p = PRESETS.find((x) => x.key === preset)!;
  const days = p.days ?? 30;
  const rangeParams = (): Record<string, string | number> => {
    if (preset === "custom") return custom.from && custom.to ? { from: custom.from, to: custom.to } : { range: "30d", days: 30 };
    return { range: preset, days };
  };
  const rangeLabel = preset === "custom" ? `${fmtDay(custom.from)} – ${fmtDay(custom.to)}` : p.days ? `Last ${p.days} days` : p.label;
  return (
    <Ctx.Provider
      value={{
        preset, setPreset, custom, setCustom, days, excludeInternal: true,
        refreshKey, bumpRefresh: () => setRefreshKey((k) => k + 1),
        rangeParams, rangeLabel,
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
