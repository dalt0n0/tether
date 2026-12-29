import { useEffect, useState } from "react";
import { api } from "../api";
import MfaSetup from "../components/MfaSetup";
import { Connections } from "../components/Providers";
import { useMe } from "../me";
import { alertsOn, alertsPossible, setAlerts } from "../activity";
import McpPage from "./Mcp";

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
      {me.mfa_enabled && me.require_mfa && <div className="muted small">Required on this server.</div>}
    </div>
  );
}

function Alerts() {
  const { can } = useMe();
  const [on, setOn] = useState(alertsOn());
  const [blocked, setBlocked] = useState(alertsPossible() && Notification.permission === "denied");
  if (!can("operator")) return null;
  return (
    <div className="card">
      <h3>Alerts on this browser {on ? <span className="pill green">on</span> : <span className="pill">off</span>}</h3>
      <div className="small">A desktop alert when one of your chats needs an approval, hits an error, or finishes something that took a while, unless you already have that chat in front of you. It shows the chat's name, never commands or output. Tether has to be open in a tab; nothing goes through an outside service.</div>
      {!alertsPossible() ? <div className="muted small">This browser only allows alerts from pages opened over HTTPS.</div>
        : blocked ? <div className="muted small">Notifications are blocked for this site. Allow them in the browser's site settings, then reload this page.</div>
        : on ? <button className="btn" onClick={() => { setAlerts(false); setOn(false); }}>Turn off</button>
        : <button className="btn primary" onClick={async () => {
            const p = await Notification.requestPermission();
            setBlocked(p === "denied");
            if (p === "granted") { setAlerts(true); setOn(true); }
          }}>Turn on</button>}
    </div>
  );
}

function Account() {
  const { me } = useMe();
  const [pw, setPw] = useState({ current: "", new: "" });
  if (me?.sso) return <div className="card muted small">You signed in with Microsoft Entra ID. Your password and two-factor are managed there.</div>;
  return (
    <>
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
    </>
  );
}

function MyProvider() {
  const { me } = useMe();
  if (me?.role === "viewer") {
    return <div className="card muted small">Viewers don't chat with the agent, so there's no model connection to set up.</div>;
  }
  if (me?.provider_mode !== "personal") {
    return <div className="card muted small">This server uses shared model connections set up by an admin, so there's nothing to add here.</div>;
  }
  const allowed: string[] = me.provider_allowed || [];
  return (
    <>
      <div className="muted small">Your chats use your own connection. Keys are stored encrypted and used only for your chats.</div>
      <Connections scope="personal" kinds={allowed} />
    </>
  );
}

export default function SettingsPage() {
  const [tab, setTab] = useState<"account" | "provider" | "mcp">("account");
  return (
    <div className="page narrow">
      <div className="page-head"><h1>Settings</h1>
        <span className="grow" />
        <div className="seg">
          <button className={tab === "account" ? "on" : ""} onClick={() => setTab("account")}>Account</button>
          <button className={tab === "provider" ? "on" : ""} onClick={() => setTab("provider")}>Model provider</button>
          <button className={tab === "mcp" ? "on" : ""} onClick={() => setTab("mcp")}>My MCP servers</button>
        </div>
      </div>
      {tab === "account" && <><Alerts /><Account /></>}
      {tab === "provider" && <MyProvider />}
      {tab === "mcp" && <McpPage scope="personal" embedded />}
    </div>
  );
}
