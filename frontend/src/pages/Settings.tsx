import { useEffect, useState } from "react";
import { api } from "../api";
import ModelSelect from "../components/ModelSelect";
import MfaSetup from "../components/MfaSetup";
import { useMe } from "../me";

function TwoFactor() {
  const [me, setMe] = useState<any>(null);
  const [setup, setSetup] = useState(false);
  const [off, setOff] = useState({ password: "", code: "" });
  const load = () => api("/api/me").then(setMe);
  useEffect(() => { load(); }, []);
  if (!me) return null;
  return (
    <div className="card">
      <h3>Two-factor sign-in {me.mfa_enabled ? <span className="pill green">on</span> : <span className="pill warn">off</span>}</h3>
      {!me.mfa_enabled && !setup && <>
        <div className="small">Ask for a code from an authenticator app at every sign-in. Strongly recommended, since this app can run commands on your servers.</div>
        <button className="btn primary" onClick={() => setSetup(true)}>Set up</button>
      </>}
      {setup && <MfaSetup onDone={() => { setSetup(false); load(); }} onCancel={() => setSetup(false)} />}
      {me.mfa_enabled && !me.require_mfa && (
        <div className="row gap wrap">
          <input type="password" placeholder="Password" value={off.password} onChange={(e) => setOff({ ...off, password: e.target.value })} />
          <input inputMode="numeric" placeholder="Current code" value={off.code} onChange={(e) => setOff({ ...off, code: e.target.value })} />
          <button className="btn ghost danger-text" onClick={async () => {
            try { await api("/api/mfa/disable", { body: off }); setOff({ password: "", code: "" }); load(); } catch (e: any) { alert(e.message); }
          }}>Turn off</button>
        </div>
      )}
      {me.mfa_enabled && me.require_mfa && <div className="muted small">Required on this server (REQUIRE_MFA).</div>}
    </div>
  );
}

export default function SettingsPage() {
  const { can, me } = useMe();
  const isAdmin = can("admin");
  const [s, setS] = useState<any>(null);
  const [key, setKey] = useState("");
  const [patterns, setPatterns] = useState("");
  const [msg, setMsg] = useState("");
  const [pw, setPw] = useState({ current: "", new: "" });
  useEffect(() => {
    api("/api/settings").then((r) => {
      setS(r);
      setPatterns((r.always_confirm || []).join("\n"));
    });
  }, []);
  if (!s) return <div className="page muted">Loading…</div>;

  const save = async () => {
    const body: any = {
      default_model: s.default_model, auto_approve_readonly: s.auto_approve_readonly, enable_web_search: s.enable_web_search,
      max_steps: Number(s.max_steps), command_timeout: Number(s.command_timeout), system_prompt_extra: s.system_prompt_extra,
      always_confirm: patterns.split("\n").map((p) => p.trim()).filter(Boolean),
    };
    if (key) body.hatz_api_key = key;
    const r = await api("/api/settings", { method: "PUT", body });
    setS(r);
    setKey("");
    setMsg("Saved.");
    setTimeout(() => setMsg(""), 2500);
  };

  return (
    <div className="page narrow">
      <div className="page-head"><h1>Settings</h1></div>
      {!isAdmin && <div className="card muted small">Server settings can only be changed by an admin. Your own sign-in settings are below.</div>}
      <fieldset className="plain" disabled={!isAdmin}>
      <div className="card">
        <h3>Hatz AI</h3>
        <label>API key {s.has_api_key ? <span className="pill green">set ({s.api_key_source})</span> : <span className="pill red">missing</span>}
          <input type="password" value={key} onChange={(e) => setKey(e.target.value)} placeholder="Paste a key to override HATZ_API_KEY (stored encrypted in the database)" />
        </label>
        <label>Default model<ModelSelect value={s.default_model || "sonnet"} onChange={(m) => setS({ ...s, default_model: m })} /></label>
        <label className="check"><input type="checkbox" checked={!!s.enable_web_search} onChange={(e) => setS({ ...s, enable_web_search: e.target.checked })} /> Allow the Hatz web search tool (off in each chat until turned on there)</label>
      </div>
      <div className="card">
        <h3>Safety</h3>
        <label className="check"><input type="checkbox" checked={!!s.auto_approve_readonly} onChange={(e) => setS({ ...s, auto_approve_readonly: e.target.checked })} /> In Approve mode, run commands classified as read-only without asking</label>
        <label>Always ask for approval when a command matches one of these patterns (regex, one per line), in every mode
          <textarea rows={10} className="mono" value={patterns} onChange={(e) => setPatterns(e.target.value)} />
        </label>
        <div className="grid2">
          <label>Max agent steps per message<input type="number" value={s.max_steps} onChange={(e) => setS({ ...s, max_steps: e.target.value })} /></label>
          <label>Default command timeout (seconds)<input type="number" value={s.command_timeout} onChange={(e) => setS({ ...s, command_timeout: e.target.value })} /></label>
        </div>
      </div>
      <div className="card">
        <h3>Agent instructions</h3>
        <label>Added to the system prompt for every conversation (your environment, conventions, change policy)
          <textarea rows={6} value={s.system_prompt_extra || ""} onChange={(e) => setS({ ...s, system_prompt_extra: e.target.value })}
            placeholder="We are an MSP. Never reboot servers between 07:00 and 19:00 local time. Ticket numbers look like T-12345…" />
        </label>
      </div>
      {isAdmin && <div className="row gap"><button className="btn primary" onClick={save}>Save settings</button><span className="ok">{msg}</span></div>}
      </fieldset>
      {me?.sso ? <div className="card muted small">You signed in with Microsoft Entra ID. Your password and two-factor are managed there.</div> : <>
      <TwoFactor />
      <div className="card">
        <h3>Change password</h3>
        <div className="grid2">
          <label>Current<input type="password" value={pw.current} onChange={(e) => setPw({ ...pw, current: e.target.value })} /></label>
          <label>New (12+ characters)<input type="password" value={pw.new} onChange={(e) => setPw({ ...pw, new: e.target.value })} /></label>
        </div>
        <button className="btn" onClick={async () => {
          try { await api("/api/password", { body: pw }); setPw({ current: "", new: "" }); alert("Password changed. Other sign-ins were ended."); }
          catch (e: any) { alert(e.message); }
        }}>Change password</button>
      </div>
      </>}
    </div>
  );
}
