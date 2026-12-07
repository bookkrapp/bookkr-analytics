import { useEffect, useState } from "react";
import { NavLink, Navigate, Route, Routes, useLocation, useParams } from "react-router-dom";
import { clearApiCache } from "./api";
import { PRESETS, useFilters } from "./filters";
import { NAV, NAV_NEW } from "./nav";
import Login from "./pages/Login";
import SessionDetail from "./pages/SessionDetail";
import Friction from "./pages/Friction";
import FrictionReview from "./pages/FrictionReview";
import FrictionIssue from "./pages/FrictionIssue";
import Home from "./pages/Home";

const MAX_CUSTOM_DAYS = 92;
/** Today's date in IST (a fixed +05:30), as YYYY-MM-DD. */
const istToday = () => new Date(Date.now() + 5.5 * 3600_000).toISOString().slice(0, 10);

/** Date range picker for the top bar: presets, plus Custom with two IST dates. */
function RangePicker() {
  const { preset, setPreset, custom, setCustom } = useFilters();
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
    <div style={{ display: "inline-flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
      <div className="seg" role="group" aria-label="Date range">
        {PRESETS.map((r) => (
          <button key={r.key} className={preset === r.key ? "on" : ""} onClick={() => setPreset(r.key)}>{r.label}</button>
        ))}
      </div>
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

const OLD_TABS: Record<string, string> = { priorities: "brief" };

/** /friction → /friction/brief, keeping the query string (and mapping old ?tab= links). */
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

/** /friction/brief etc. are sub-pages; /friction/123 is a chat in the review queue. */
function FrictionOrReview() {
  const { sub } = useParams();
  return sub && /^\d+$/.test(sub) ? <FrictionReview /> : <Friction />;
}

/** The old pages that read the synced copy are hidden: plans 2–6 bring them back as live pages. Friction Finder
 * stays (it reads its own store and has its own period picker); a chat it links to still opens. */
const MENU_KEEP = ["/friction"];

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
  useEffect(() => setMenuOpen(false), [loc.pathname]);
  const rangeApplies = loc.pathname === "/home";  // the only page that reads the date range at the top
  const toHome = <Navigate to={{ pathname: "/home", search: loc.search }} replace />;
  return (
    <div className={`shell${menuOpen ? " menu-open" : ""}`}>
      <aside className="sidebar">
        <div className="brand">
          Bookr Analyst<small>Internal analytics</small>
        </div>
        <nav className="nav" onClick={(e) => { if ((e.target as HTMLElement).closest("a")) setMenuOpen(false); }}>
          {NAV_NEW.map((s) => (
            <NavLink key={s.path} to={s.path} className={loc.pathname === s.path ? "active" : ""}><span><span aria-hidden className="nav-ico">{s.icon}</span>{s.label}</span></NavLink>
          ))}
          {NAV.filter((s) => MENU_KEEP.includes(s.path)).map((s) => {
            const open = loc.pathname === s.path || loc.pathname.startsWith(s.path + "/");
            return (
              <div key={s.path}>
                {s.path === "/friction" && <div className="section">Model improvement</div>}
                <NavLink to={s.path} className={open ? "active" : ""}><span><span aria-hidden className="nav-ico">{s.icon}</span>{s.label}</span></NavLink>
                {open && s.subs.length > 0 && (
                  <div className="nav-subs">
                    {s.subs.map((x, i) => (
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
            {rangeApplies && <RangePicker />}
          </div>
        </header>
        <main className="content">
          <Routes>
            <Route path="/" element={toHome} />
            <Route path="/home" element={<Home />} />
            {/* Friction Finder opens on its first sub-page; old links like /friction?tab=queue keep working */}
            <Route path="/friction" element={<FirstSub path="/friction" />} />
            {/* a chat, opened from Friction Finder; the old pages' paths now land on Home */}
            <Route path="/conversations/:id" element={<SessionDetail />} />
            <Route path="/friction/issue/:id" element={<FrictionIssue />} />
            <Route path="/friction/:sub" element={<FrictionOrReview />} />
            <Route path="*" element={toHome} />
          </Routes>
        </main>
      </div>
    </div>
  );
}
