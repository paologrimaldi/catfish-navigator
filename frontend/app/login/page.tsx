"use client";

import { useState } from "react";
import { api } from "@/lib/api";

/** Where to go afterwards. Only pages of this app, never another site. */
function destination() {
  const next = new URL(new URLSearchParams(window.location.search).get("next") ?? "/", window.location.origin);
  return next.origin === window.location.origin ? next.pathname : "/";
}

export default function Login() {
  const [creating, setCreating] = useState(false);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await (creating ? api.signUp : api.logIn)(email, password);
      window.location.assign(destination());
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  }

  return (
    <form className="form login" onSubmit={submit}>
      <h1>{creating ? "Create an account" : "Sign in"}</h1>
      <p className="muted">Your checks are only visible to you.</p>
      <label>
        Email
        <input type="email" required autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} />
      </label>
      <label>
        Password {creating && <span className="hint">at least 8 characters</span>}
        <input type="password" required minLength={creating ? 8 : undefined} value={password}
          autoComplete={creating ? "new-password" : "current-password"} onChange={(e) => setPassword(e.target.value)} />
      </label>
      {error && <p className="error" role="alert">{error}</p>}
      <button className="btn btn-primary" disabled={busy}>{creating ? "Create account" : "Sign in"}</button>
      <p className="small">
        {creating ? "Already have an account?" : "New here?"}{" "}
        <button type="button" className="link" onClick={() => { setCreating(!creating); setError(null); }}>
          {creating ? "Sign in" : "Create an account"}
        </button>
      </p>
    </form>
  );
}
