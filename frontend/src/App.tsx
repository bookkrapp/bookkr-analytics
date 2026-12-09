import { useEffect, useState, type ReactElement } from "react";
import { NavLink, Navigate, Route, Routes, useLocation, useParams } from "react-router-dom";
import { apiFetch, clearApiCache, getJSON } from "./api";
import { PRESETS, useFilters, useStored } from "./filters";
import { NAV, NAV_NEW } from "./nav";
import Login from "./pages/Login";
import Overview from "./pages/Overview";
import Ops from "./pages/Ops";
import SupportLive from "./pages/SupportLive";
import Conversations from "./pages/Conversations";
import Groups from "./pages/Groups";
import Ask from "./pages/Ask";
import Users from "./pages/Users";
import FrictionReview from "./pages/FrictionReview";
import Friction from "./pages/Friction";
import FrictionIssue from "./pages/FrictionIssue";
import Growth from "./pages/Growth";
import Quality from "./pages/Quality";
import Tracker from "./pages/Tracker";
import Home from "./pages/Home";
import TechAI from "./pages/TechAI";
import Board from "./pages/Board";
import BoardRemoved from "./pages/BoardRemoved";
import ServicesHealth from "./pages/ServicesHealth";
import UsersLive from "./pages/UsersLive";
import Bookings from "./pages/Bookings";
import Chat from "./pages/Chat";
import FunnelLive from "./pages/FunnelLive";

const MAX_CUSTOM_DAYS = 92;
/** Today's date in IST (a fixed +05:30), as YYYY-MM-DD. */
const istToday = () => new Date(Date.now() + 5.5 * 3600_000).toISOString().slice(0, 10);

/** Date range picker for the top bar: presets, plus Custom with two IST dates. */
function RangePicker() {
  const { preset, setPreset, custom, setCustom, compare, setCompare, lastMonth } = useFilters();
  const [draft, setDraft] = useState(custom);
  const [err, setErr] = useState<string | null>(null);
  const today = istToday();
  useEffect(() => setDraft(custom), [custom.from, custom.to]);
  const apply = () => {
    if (!draft.from || !draft.to) return;
    if (draft.from > draft.to) return setErr("From must be before To");
    if ((Date.parse(draft.to) - Date.parse(draft.from)) / 86400000 + 1 > MAX_CUSTOM_DAYS) return setErr(`Pick at most ${MAX_CUSTOM_DAYS} days`);
    setErr(null);
    setCustom(draft);
  };
  return (
    <div style={{ display: "inline-flex", gap: 8, alignItems: "center", flexWrap: "wrap", maxWidth: "100%" }}>
      <div className="seg" role="group" aria-label="Date range">
        {PRESETS.map((r) => (
          <button key={r.key} className={preset === r.key ? "on" : ""} onClick={() => setPreset(r.key)}>{r.label}</button>
        ))}
      </div>
      {preset === "month" && (
        <div className="seg" role="group" aria-label="Compare this month with">
          <button className={compare === "same" ? "on" : ""} onClick={() => setCompare("same")}>vs {lastMonth} till today</button>
          <button className={compare === "full" ? "on" : ""} onClick={() => setCompare("full")}>vs all of {lastMonth}</button>
        </div>
      )}
      {preset === "custom" && (
        <form className="custom-range" onSubmit={(e) => { e.preventDefault(); apply(); }}>
          <input type="date" value={draft.from} max={draft.to || today} onChange={(e) => setDraft({ ...draft, from: e.target.value })} aria-label="From (IST)" />
          <span className="muted small">to</span>
          <input type="date" value={draft.to} min={draft.from || undefined} max={today} onChange={(e) => setDraft({ ...draft, to: e.target.value })} aria-label="To (IST)" />
          <button className="btn" type="submit" disabled={!draft.from || !draft.to}>Apply</button>
          {err && <span className="down small" role="alert">{err}</span>}
        </form>
      )}
    </div>
  );
}

function SyncStatus() {
  const { bumpRefresh } = useFilters();
  const [meta, setMeta] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const load = () => getJSON("/api/meta").then(setMeta).catch(() => setMeta(null));
  useEffect(() => {
    load();
  }, []);
  useEffect(() => {
    if (!busy) return;
    const t = setInterval(async () => {
      const m = await getJSON("/api/meta");
      setMeta(m);
      if (!m.sync_running) {
        setBusy(false);
        bumpRefresh();
      }
    }, 1500);
    return () => clearInterval(t);
  }, [busy]);
  const synced = meta?.sync?.synced_at;
  // synced_at is UTC; shift to IST for display
  const local = synced ? new Date(new Date(synced + "Z").getTime()).toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }) : null;
  return (
    <span className="muted small" style={{ display: "inline-flex", gap: 8, alignItems: "center" }}>
      {meta?.last_sync_error ? <span className="down">Sync failed: {meta.last_sync_error}</span> : null}
      {local ? <>Data up to {local} (newer days aren't in this copy)</> : "No data synced yet"}
      <button
        className="btn"
        disabled={busy}
        onClick={async () => {
          setBusy(true);
          await apiFetch("/api/sync", { method: "POST" }).catch(() => setBusy(false));
        }}
      >
        {busy ? "Syncing…" : "Refresh data"}
      </button>
    </span>
  );
}

const OLD_TABS: Record<string, string> = { priorities: "brief" };

/** /overview → /overview/summary, keeping the query string (and mapping old ?tab= links). */
function FirstSub({ path }: { path: string }) {
  const loc = useLocation();
  const sp = new URLSearchParams(loc.search);
  const s = NAV.find((x) => x.path === path)!;
  const tab = sp.get("tab") ?? (path === "/friction" && sp.get("day") ? "queue" : null);
  sp.delete("tab");
  const want = tab && s.subs.some((x) => x.key === (OLD_TABS[tab] ?? tab)) ? (OLD_TABS[tab] ?? tab) : s.subs[0].key;
  const qs = sp.toString();
  return <Navigate to={`${path}/${want}${qs ? `?${qs}` : ""}`} replace />;
}

/** Friction Finder tools that Tech & AI issues doesn't cover; they stay open (linked from Tech & AI). */
const FRICTION_TOOLS = new Set(["patterns", "queue", "rules"]);

/** /friction/123 is a chat in the review queue (linked from issues); the tools above stay; the rest is Tech & AI issues now. */
function FrictionOrReview() {
  const { sub } = useParams();
  const loc = useLocation();
  if (sub && /^\d+$/.test(sub)) return <FrictionReview />;
  if (sub && FRICTION_TOOLS.has(sub)) return <Friction />;
  return <Navigate to={{ pathname: "/tech/technical", search: loc.search }} replace />;
}

/** Old synced-copy pages and the live page that replaced each. Not listed (Ops › Outcomes, Quality › Operations): the
 * old page still opens, from its address only. */
const LIVE_FOR: Record<string, string> = {
  "/overview/summary": "/home", "/overview/bookings": "/bookings/bookings", "/overview/demand": "/bookings/demand",
  "/ops/attention": "/home", "/ops/payments": "/bookings/payments", "/ops/support": "/support",
  "/growth/signups": "/people/signups", "/growth/sources": "/people/signups", "/growth/wallet": "/people/wallet",
  "/users/activity": "/people/activity", "/users/retention": "/people/activity", "/users/behaviour": "/people/activity",
  "/quality/ratings": "/tech/quality", "/quality/errors": "/tech/quality",
};

function OldOrLive({ section, page }: { section: string; page: ReactElement }) {
  const { sub } = useParams();
  const loc = useLocation();
  const live = LIVE_FOR[`${section}/${sub}`];
  return live ? <Navigate to={{ pathname: live, search: loc.search }} replace /> : page;
}

/** The old /conversations/:id address is the live chat page now. */
function ToChat() {
  const { id } = useParams();
  const loc = useLocation();
  return <Navigate to={{ pathname: `/chats/${id}`, search: loc.search }} replace />;
}

/** Paths of the old pages, which read the synced copy (Refresh data belongs to them only). */
const isOldPath = (p: string) => NAV.some((s) => s.path !== "/friction" && (p === s.path || p.startsWith(s.path + "/")));
/** Not shown in the menu: unused (spec §14). Their addresses still open. */
const MENU_HIDDEN = new Set(["/ask", "/tracker", "/friction", "/quality", "/growth", "/users", "/overview", "/ops"]);
const SUB_HIDDEN = new Set(["/ops/outcomes", "/overview/bookings", "/overview/demand", "/ops/payments", "/ops/support", "/ops/attention"]);
/** Pages with their own period picker, or no period at all: the range bar at the top would do nothing there. */
const noRangeBar = (p: string) => p.startsWith("/friction") || p.startsWith("/board") || p.startsWith("/services") || /^\/(conversations|chats)\/[^/]+/.test(p);

type Auth = { state: "checking" | "login" | "app" | "error"; login: boolean };

export default function App() {
  const [auth, setAuth] = useState<Auth>({ state: "checking", login: false });
  const check = () => {
    setAuth({ state: "checking", login: false });
    fetch("/api/auth/me", { credentials: "same-origin" })
      .then(async (r) => {
        if (r.status === 401) return setAuth({ state: "login", login: true });
        if (!r.ok) throw new Error(String(r.status));
        const j = await r.json().catch(() => ({}));
        setAuth({ state: "app", login: !!j.login });
      })
      .catch(() => setAuth({ state: "error", login: false }));
  };
  useEffect(check, []);
  // any 401 from the API (an expired session) shows Login
  useEffect(() => {
    const on = () => { clearApiCache(); setAuth({ state: "login", login: true }); };
    window.addEventListener("ba:login", on);
    return () => window.removeEventListener("ba:login", on);
  }, []);

  if (auth.state === "checking") return <div className="login-wrap muted">Loading…</div>;
  if (auth.state === "error")
    return <div className="login-wrap"><div className="card login-card"><div className="down">Couldn't reach the server.</div><button className="btn" onClick={check}>Try again</button></div></div>;
  if (auth.state === "login") return <Login onDone={() => { clearApiCache(); setAuth({ state: "app", login: true }); }} />;
  const logout = async () => {
    // a 401 here means the session is already gone, which is what we wanted
    await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" }).catch(() => undefined);
    clearApiCache();
    setAuth({ state: "login", login: true });
  };
  return <Shell login={auth.login} onLogout={logout} />;
}

function Shell({ login, onLogout }: { login: boolean; onLogout: () => void }) {
  const loc = useLocation();
  const [menuOpen, setMenuOpen] = useState(false);
  // Narrow screens open the menu over the page (menuOpen); wider ones show it beside the page or hide it (kept).
  // CSS shows the buttons for the screen's width.
  const [sidebarHidden, setSidebarHidden] = useStored("ba.sidebarHidden", false);
  useEffect(() => setMenuOpen(false), [loc.pathname]);
  const old = isOldPath(loc.pathname);
  const toHome = <Navigate to={{ pathname: "/home", search: loc.search }} replace />;
  return (
    <div className={`shell${menuOpen ? " menu-open" : ""}${sidebarHidden ? " sidebar-hidden" : ""}`}>
      <aside className="sidebar">
        <div className="brand">
          <span>Bookr Analyst<small>Internal analytics</small></span>
          <button type="button" className="menu-hide wide" title="Hide the menu" aria-label="Hide the menu"
                  onClick={() => setSidebarHidden(true)}>«</button>
          <button type="button" className="menu-hide narrow" title="Close the menu" aria-label="Close the menu"
                  onClick={() => setMenuOpen(false)}>«</button>
        </div>
        <nav className="nav" onClick={(e) => { if ((e.target as HTMLElement).closest("a")) setMenuOpen(false); }}>
          {NAV_NEW.map((s) => {
            const open = loc.pathname === s.path || loc.pathname.startsWith(s.path + "/");
            return (
              <div key={s.path}>
                <NavLink to={s.path} className={open ? "active" : ""}><span><span aria-hidden className="nav-ico">{s.icon}</span>{s.label}</span></NavLink>
                {open && s.subs.length > 0 && (
                  <div className="nav-subs">
                    {s.subs.map((x, i) => (
                      <NavLink key={x.key} to={`${s.path}/${x.key}`}
                               className={({ isActive }) => (isActive || (i === 0 && loc.pathname === s.path) ? "active" : "")}>{x.label}</NavLink>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
          {NAV.some((s) => !MENU_HIDDEN.has(s.path)) && <div className="section">From the synced copy</div>}
          {NAV.filter((s) => !MENU_HIDDEN.has(s.path)).map((s) => {
            const open = loc.pathname === s.path || loc.pathname.startsWith(s.path + "/");
            return (
              <div key={s.path}>
                {s.path === "/friction" && <div className="section">Model improvement</div>}
                <NavLink to={s.path} className={open ? "active" : ""}><span><span aria-hidden className="nav-ico">{s.icon}</span>{s.label}</span></NavLink>
                {open && s.subs.length > 0 && (
                  <div className="nav-subs">
                    {s.subs.filter((x) => !SUB_HIDDEN.has(`${s.path}/${x.key}`)).map((x, i) => (
                      <NavLink key={x.key} to={`${s.path}/${x.key}`}
                               className={({ isActive }) => (isActive || (i === 0 && loc.pathname === s.path) ? "active" : "")}>
                        {x.label}
                      </NavLink>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </nav>
        {login && <div className="sidebar-foot"><button className="btn" onClick={onLogout}>Log out</button></div>}
      </aside>
      <div className="menu-scrim" onClick={() => setMenuOpen(false)} />
      <div className="main">
        <header className="topbar">
          <div className="controls">
            <button className="btn menu-btn" onClick={() => setMenuOpen((o) => !o)} aria-expanded={menuOpen}>☰ Menu</button>
            <button className="btn menu-show" onClick={() => setSidebarHidden(false)} aria-expanded={false}>☰ Menu</button>
            {!noRangeBar(loc.pathname) && <RangePicker />}
          </div>
          {old && <SyncStatus />}
        </header>
        <main className="content">
          <Routes>
            <Route path="/" element={toHome} />
            <Route path="/home" element={<Home />} />
            <Route path="/people" element={<Navigate to={{ pathname: "/people/signups", search: loc.search }} replace />} />
            <Route path="/people/:sub" element={<UsersLive />} />
            <Route path="/bookings" element={<Navigate to={{ pathname: "/bookings/bookings", search: loc.search }} replace />} />
            <Route path="/bookings/:sub" element={<Bookings />} />
            <Route path="/chats/:id" element={<Chat />} />
            <Route path="/tech" element={<Navigate to={{ pathname: "/tech/technical", search: loc.search }} replace />} />
            <Route path="/tech/:sub" element={<TechAI />} />
            <Route path="/board" element={<Board />} />
            <Route path="/services" element={<ServicesHealth />} />
            <Route path="/tech/services" element={<Navigate to={{ pathname: "/services", search: loc.search }} replace />} />
            <Route path="/board/removed" element={<BoardRemoved />} />
            <Route path="/friction" element={<Navigate to={{ pathname: "/tech/technical", search: loc.search }} replace />} />
            <Route path="/conversion" element={<FunnelLive />} />
            {/* the synced-copy Funnel and its sub-pages became the live one */}
            <Route path="/funnel" element={<Navigate to={{ pathname: "/conversion", search: loc.search }} replace />} />
            <Route path="/funnel/:sub" element={<Navigate to={{ pathname: "/conversion", search: loc.search }} replace />} />
            {/* each dashboard opens on its first sub-page; old links like /friction?tab=queue keep working */}
            {NAV.filter((s) => s.subs.length && s.path !== "/friction").map((s) => (
              <Route key={s.path} path={s.path} element={<FirstSub path={s.path} />} />
            ))}
            <Route path="/overview/:sub" element={<OldOrLive section="/overview" page={<Overview />} />} />
            <Route path="/ops/:sub" element={<OldOrLive section="/ops" page={<Ops />} />} />
            <Route path="/users/:sub" element={<OldOrLive section="/users" page={<Users />} />} />
            <Route path="/growth/:sub" element={<OldOrLive section="/growth" page={<Growth />} />} />
            <Route path="/quality/:sub" element={<OldOrLive section="/quality" page={<Quality />} />} />
            <Route path="/tracker" element={<Tracker />} />
            <Route path="/support" element={<SupportLive />} />
            <Route path="/groups-live" element={<Groups />} />
            <Route path="/conversations" element={<Conversations />} />
            <Route path="/conversations/:id" element={<ToChat />} />
            <Route path="/ask" element={<Ask />} />
            <Route path="/friction/issue/:id" element={<FrictionIssue />} />
            <Route path="/friction/:sub" element={<FrictionOrReview />} />
            <Route path="*" element={toHome} />
          </Routes>
        </main>
      </div>
    </div>
  );
}
