import { FormEvent, useState } from "react";

/** The Bookkr admin login. The API checks it against Bookkr and sets an HttpOnly cookie. */
export default function Login({ onDone }: { onDone: () => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/auth/login", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: email.trim(), password }),
      });
      if (res.ok) {
        onDone();
        return;
      }
      let detail = "";
      try {
        detail = (await res.json()).detail;
      } catch {
        /* not json */
      }
      setError(typeof detail === "string" && detail ? detail : `Login failed (${res.status})`);
    } catch {
      setError("Couldn't reach the server. Check your connection and try again.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login-wrap">
      <form className="card login-card" onSubmit={submit}>
        <div className="brand" style={{ padding: 0 }}>
          Bookr Analyst<small>Internal analytics</small>
        </div>
        <label className="login-field">
          <span className="small muted">Email</span>
          <input type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required autoFocus />
        </label>
        <label className="login-field">
          <span className="small muted">Password</span>
          <input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
        </label>
        {error && <div className="down small" role="alert">{error}</div>}
        <button className="btn primary" type="submit" disabled={busy || !email || !password}>{busy ? "Logging in…" : "Log in"}</button>
      </form>
    </div>
  );
}
