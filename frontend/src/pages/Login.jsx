import { useState } from "react";
import { api, auth } from "../api.js";

const TITLES = { report: "Dashboard & reports sign in", register: "Registration sign in" };

export default function Login({ role, onDone }) {
  const [u, setU] = useState("");
  const [p, setP] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setErr("");
    try {
      const { token } = await api.login(u, p, role);
      auth.set(role, token);
      onDone();
    } catch (ex) {
      setErr(ex.message);
    }
    setBusy(false);
  };

  return (
    <form className="panel narrow" onSubmit={submit}>
      <h2>{TITLES[role]}</h2>
      <label>ID<input value={u} onChange={(e) => setU(e.target.value)} autoFocus required /></label>
      <label>Password<input type="password" value={p} onChange={(e) => setP(e.target.value)} required /></label>
      {err && <p className="error">{err}</p>}
      <button className="primary" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
    </form>
  );
}
