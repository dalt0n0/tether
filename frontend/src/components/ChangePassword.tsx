import { useState } from "react";
import { api } from "../api";

/** First sign-in with a one-time password: choose a real one before anything else. */
export default function ChangePassword({ onDone }: { onDone: () => void }) {
  const [current, setCurrent] = useState("");
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [err, setErr] = useState("");
  return (
    <form className="mfa" onSubmit={async (e) => {
      e.preventDefault();
      setErr("");
      if (pw !== pw2) return setErr("The new passwords don't match");
      try {
        await api("/api/password", { body: { current, new: pw } });
        onDone();
      } catch (e: any) { setErr(e.message); }
    }}>
      <label>One-time password<input type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} autoFocus /></label>
      <label>New password (12+ characters)<input type="password" autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} /></label>
      <label>Repeat new password<input type="password" autoComplete="new-password" value={pw2} onChange={(e) => setPw2(e.target.value)} /></label>
      {err && <div className="error">{err}</div>}
      <button className="btn primary" disabled={pw.length < 12}>Set password</button>
    </form>
  );
}
