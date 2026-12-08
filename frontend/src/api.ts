import { useEffect, useRef, useState } from "react";
import { useFilters } from "./filters";

/** fetch that sends the session cookie and shows Login (event `ba:login`) when the API answers 401. */
export async function apiFetch(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
  const res = await fetch(input, { credentials: "same-origin", ...init });
  if (res.status === 401) window.dispatchEvent(new Event("ba:login"));
  return res;
}

export async function getJSON<T = any>(path: string, params: Record<string, any> = {}): Promise<T> {
  const qs = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
  });
  const url = qs.toString() ? `${path}?${qs}` : path;
  const res = await apiFetch(url);
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* not json */
    }
    throw new Error(`${res.status}: ${detail}`);
  }
  return res.json();
}

/** The answer's `range` is the one the request asked for (`rangeParams()`: a preset, or custom from/to): never show one range's numbers under another's selection. */
export const isFor = (range: any, want: Record<string, string | number>) =>
  want.from ? range?.preset === "custom" && range.from === want.from && range.to === want.to : range?.preset === want.range;

/** Responses kept per request URL: a repeat visit shows them at once, then re-fetches when older than CACHE_MS. */
const CACHE_MS = 20_000;
const cache = new Map<string, { data: unknown; at: number }>();
/** Forget everything (on login and logout, so one account's numbers never show to the next). */
export const clearApiCache = () => cache.clear();

/** Fetch an endpoint with the global range applied (and internal accounts excluded). */
export function useApi<T = any>(path: string, extra: Record<string, any> = {}, opts: { useDays?: boolean; pollMs?: number } = {}) {
  const { rangeParams, excludeInternal, refreshKey } = useFilters();
  const params = { ...(opts.useDays === false ? {} : rangeParams()), exclude_internal: excludeInternal, ...extra };
  const key = path + JSON.stringify(params) + "#" + refreshKey;
  const [data, setData] = useState<T | null>(() => (cache.get(key)?.data as T) ?? null);
  const [error, setError] = useState<string | null>(null);
  const [dataKey, setDataKey] = useState<string | null>(() => (cache.has(key) ? key : null));
  const [loading, setLoading] = useState(() => !cache.has(key));
  const paramsRef = useRef(params);
  paramsRef.current = params;
  const pollMs = opts.pollMs;
  useEffect(() => {
    let alive = true;
    const run = (quiet: boolean) => {
      if (!quiet) setLoading(true);
      getJSON<T>(path, paramsRef.current)
        .then((d) => {
          // a partly failed answer is not kept: the server keeps those for less time on purpose
          const partial = d && (d as any).errors && Object.keys((d as any).errors).length;
          if (!partial) cache.set(key, { data: d, at: Date.now() });
          if (alive) { setData(d); setDataKey(key); setError(null); }
        })
        .catch((e) => alive && setError(e.message))
        .finally(() => alive && setLoading(false));
    };
    const hit = cache.get(key);
    if (hit) {
      setData(hit.data as T); setDataKey(key); setError(null); setLoading(false);
      if (Date.now() - hit.at > CACHE_MS) run(true);
    } else run(false);
    const timer = pollMs ? setInterval(() => { if (document.visibilityState === "visible") run(true); }, pollMs) : undefined;
    return () => {
      alive = false;
      if (timer) clearInterval(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, pollMs]);
  /** fresh: the data on screen was fetched with the current params (false while a changed request is loading or failed). */
  return { data, error, loading, fresh: dataKey === key };
}
