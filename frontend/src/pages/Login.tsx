import { useEffect, useState } from "react";
import { api } from "../api";
import { Mark } from "../components/Icon";

export default function Login({ onDone }: { onDone: () => void }) {
  const [username, setU] = useState("admin");
  const [password, setP] = useState("");
  const [totp, setTotp] = useState("");
  const [needCode, setNeedCode] = useState(false);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [cfg, setCfg] = useState<{ entra: boolean; password_login: string } | null>(null);
  const [showPw, setShowPw] = useState(false);
  useEffect(() => {
    api("/api/auth/config").then(setCfg).catch(() => setCfg({ entra: false, password_login: "all" }));
    const q = new URLSearchParams(location.search);
    const e = q.get("sso_error");
    if (e) { setErr(e); history.replaceState(null, "", "/"); }
  }, []);
  const pwForm = !cfg?.entra || cfg.password_login === "all" || showPw;
  return (
    <div className="center">
      <form
        className="card login"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setErr("");
          try {
            await api("/api/login", { body: { username, password, totp: needCode ? totp : undefined } });
            onDone();
          } catch (e: any) {
            if (e.message === "mfa_required") setNeedCode(true);
            else setErr(e.message);
          } finally {
            setBusy(false);
          }
        }}
      >
        <div className="brand big">
          <Mark size={28} /> Tether
        </div>
        {cfg?.entra && !needCode && (
          <a className="btn primary sso" href="/api/auth/entra/start">
            <svg viewBox="0 0 21 21" width="16" height="16" aria-hidden="true"><path fill="#f25022" d="M1 1h9v9H1z" /><path fill="#7fba00" d="M11 1h9v9h-9z" /><path fill="#00a4ef" d="M1 11h9v9H1z" /><path fill="#ffb900" d="M11 11h9v9h-9z" /></svg>
            Sign in with Microsoft
          </a>
        )}
        {cfg?.entra && !pwForm && (
          <button type="button" className="btn ghost small" onClick={() => setShowPw(true)}>Admin sign-in with password</button>
        )}
        {cfg?.entra && pwForm && !needCode && <div className="muted small center-text">or with a Tether password</div>}
        {!pwForm ? null : !needCode ? (
          <>
            <label>
              Username
              <input value={username} onChange={(e) => setU(e.target.value)} autoComplete="username" />
            </label>
            <label>
              Password
              <input type="password" value={password} onChange={(e) => setP(e.target.value)} autoComplete="current-password" autoFocus />
            </label>
          </>
        ) : (
          <label>
            Authentication code
            <input inputMode="numeric" autoComplete="one-time-code" maxLength={7} value={totp} onChange={(e) => setTotp(e.target.value)} autoFocus placeholder="6-digit code from your app" />
          </label>
        )}
        {err && <div className="error">{err}</div>}
        {pwForm && <button className={"btn " + (cfg?.entra ? "" : "primary")} disabled={busy}>
          {busy ? "Signing in…" : needCode ? "Verify" : "Sign in"}
        </button>}
      </form>
    </div>
  );
}
