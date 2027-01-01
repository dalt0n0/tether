import { Fragment, useEffect, useRef, useState } from "react";
import { Link, NavLink, Navigate, useParams } from "react-router-dom";
import { api, fmtDur, fmtTime } from "../api";
import { ProvidersAdmin } from "../components/Providers";
import ModelSelect from "../components/ModelSelect";
import Users from "./Users";
import McpPage from "./Mcp";
import Audit from "./Audit";
import Backups from "./Backups";
import Updates from "./Updates";

const TABS = [
  ["users", "Users"],
  ["providers", "Model providers"],
  ["mcp", "Shared MCP servers"],
  ["sessions", "Active sessions"],
  ["usage", "Usage"],
  ["audit", "Audit log"],
  ["signin", "Sign-in"],
  ["agent", "Agent settings"],
  ["backups", "Backups"],
  ["updates", "Updates"],
] as const;

export default function Admin() {
  const { tab = "users" } = useParams();
  const tabs = useRef<HTMLElement>(null);
  useEffect(() => { tabs.current?.querySelector(".tab.active")?.scrollIntoView({ block: "nearest", inline: "nearest" }); }, [tab]);
  if (!TABS.some(([t]) => t === tab)) return <Navigate to="/admin/users" replace />;
  return (
    <div className="admin">
      <nav className="tabs" aria-label="Admin sections" ref={tabs}>
        {TABS.map(([t, label]) => (
          <NavLink key={t} to={`/admin/${t}`} className={({ isActive }) => "tab" + (isActive ? " active" : "")}>{label}</NavLink>
        ))}
      </nav>
      {tab === "users" && <Users />}
      {tab === "providers" && <div className="page narrow"><div className="page-head"><h1>Model providers</h1></div><ProvidersAdmin /></div>}
      {tab === "mcp" && <McpPage scope="shared" />}
      {tab === "sessions" && <AllSessions />}
      {tab === "usage" && <Usage />}
      {tab === "audit" && <Audit />}
      {tab === "signin" && <SignIn />}
      {tab === "agent" && <AgentSettings />}
      {tab === "backups" && <Backups onChange={() => window.dispatchEvent(new Event("tether-update-checked"))} />}
      {tab === "updates" && <Updates onChecked={() => window.dispatchEvent(new Event("tether-update-checked"))} />}
    </div>
  );
}

function AllSessions() {
  const [rows, setRows] = useState<any[]>([]);
  const [now, setNow] = useState(Date.now() / 1000);
  const load = () => api<any[]>("/api/admin/sessions").then(setRows);
  useEffect(() => {
    load();
    const a = setInterval(load, 5000), b = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => { clearInterval(a); clearInterval(b); };
  }, []);
  const skew = rows[0] ? rows[0].now - Date.now() / 1000 : 0;
  return (
    <div className="page">
      <div className="page-head"><h1>Active sessions</h1>
        <span className="muted">Every open connect-back session. Only the person who started a session can use it; you can end any of them.</span></div>
      <div className="card flush">
        <table className="table">
          <thead><tr><th>Server</th><th>Owner</th><th>From</th><th>Started</th><th>Idle closes in</th><th /></tr></thead>
          <tbody>
            {rows.map((s) => (
              <tr key={s.host_id}>
                <td><span className={"status-dot " + (s.waiting ? "" : s.busy ? "busy" : "on")} /> <b>{s.name}</b><div className="muted small">{s.info?.OS}</div></td>
                <td>{s.owner}</td>
                <td className="small">{s.peer}<div className="muted small">{s.info?.User}</div></td>
                <td className="small">{s.waiting ? "" : `${fmtDur(now + skew - s.connected_at)} ago`}</td>
                <td className="small">{s.waiting ? "Reconnecting" : s.busy ? "running" : s.idle_closes_at ? fmtDur(s.idle_closes_at - now - skew) : "Stays open"}</td>
                <td><button className="btn ghost small danger-text" onClick={async () => {
                  if (!confirm(`End ${s.owner}'s session on ${s.name}? Their PowerShell window disconnects.`)) return;
                  await api(`/api/hosts/${s.host_id}/disconnect`, { method: "POST" });
                  load();
                }}>End session</button></td>
              </tr>
            ))}
            {!rows.length && <tr><td colSpan={6} className="muted">No servers are connected right now.</td></tr>}
          </tbody>
        </table>
      </div>
    </div>
  );
}

const n = (x: number) => (x >= 1e6 ? `${(x / 1e6).toFixed(1)}M` : x >= 1e3 ? `${(x / 1e3).toFixed(1)}k` : String(x || 0));
const share = (part: number, whole: number) => (part && whole ? `${Math.round((100 * part) / whole)}%` : "–");

function Usage() {
  const [days, setDays] = useState(30);
  const [d, setD] = useState<any>(null);
  const [openUser, setOpenUser] = useState<number | null>(null);
  const load = () => api(`/api/admin/usage?days=${days}`).then(setD);
  useEffect(() => { load(); }, [days]);
  if (!d) return <div className="page muted">Loading…</div>;
  return (
    <div className="page">
      <div className="page-head"><h1>Usage</h1>
        <span className="grow" />
        <div className="seg">{[7, 30, 90].map((x) => <button key={x} className={days === x ? "on" : ""} onClick={() => setDays(x)}>{x} days</button>)}</div>
      </div>
      <div className="card flush">
        <table className="table">
          <thead><tr><th>Person</th><th>Role</th><th className="num">Input tokens</th><th className="num">Cached</th><th className="num">Output tokens</th>
            <th className="num">Model calls</th><th className="num">Chats</th><th className="num">Commands</th><th className="num">Denied</th><th>Live</th><th>Last sign-in</th><th /></tr></thead>
          <tbody>
            {d.users.map((u: any) => (
              <Fragment key={u.id}>
              <tr className={u.disabled ? "muted" : ""}>
                <td><b>{u.display_name || u.username}</b>{u.display_name && <div className="muted small">{u.username}</div>}</td>
                <td className="small">{u.role}{u.disabled ? " · disabled" : ""}</td>
                <td className="num">{n(u.input_tokens)}</td><td className="num">{share(u.cached_tokens, u.input_tokens)}</td><td className="num">{n(u.output_tokens)}</td>
                <td className="num">{u.model_calls}</td><td className="num">{u.conversations}</td>
                <td className="num">{u.commands}</td><td className="num">{u.denied}</td>
                <td>{u.live_sessions ? <span className="pill green">{u.live_sessions}</span> : ""}</td>
                <td className="small">{u.last_login ? fmtTime(u.last_login) : "never"}</td>
                <td><button className="btn ghost small" aria-expanded={openUser === u.id}
                  onClick={() => setOpenUser(openUser === u.id ? null : u.id)}>{openUser === u.id ? "Hide chats" : "View chats"}</button></td>
              </tr>
              {openUser === u.id && <tr className="sub"><td colSpan={12}><UserChats uid={u.id} name={u.display_name || u.username} onChange={load} /></td></tr>}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted small">Cached is the share of the input the provider read from its prompt cache, which it charges less for.</p>
      <h3>By person, provider and model</h3>
      <div className="card flush">
        <table className="table">
          <thead><tr><th>Person</th><th>Provider</th><th>Model</th><th className="num">Input</th><th className="num">Cached</th><th className="num">Output</th><th className="num">Calls</th></tr></thead>
          <tbody>
            {d.by_model.map((r: any, i: number) => (
              <tr key={i}><td>{r.username}</td><td className="small">{r.provider || "hatz"}</td><td className="small mono">{r.model}</td>
                <td className="num">{n(r.input)}</td><td className="num">{share(r.cached, r.input)}</td><td className="num">{n(r.output)}</td><td className="num">{r.calls}</td></tr>
            ))}
            {!d.by_model.length && <tr><td colSpan={7} className="muted">No model usage in this period.</td></tr>}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function UserChats({ uid, name, onChange }: { uid: number; name: string; onChange: () => void }) {
  const [rows, setRows] = useState<any[] | null>(null);
  const load = () => api<any[]>(`/api/conversations?owner=${uid}`).then(setRows);
  useEffect(() => { load(); }, [uid]);
  if (!rows) return <div className="muted small">Loading…</div>;
  if (!rows.length) return <div className="muted small">{name} has no chats.</div>;
  return (
    <table className="table inner">
      <thead><tr><th>Chat</th><th>Server</th><th>Last activity</th><th /></tr></thead>
      <tbody>
        {rows.map((c) => (
          <tr key={c.id}>
            <td>{c.running && <span className="live-dot" />} <Link to={`/chat/${c.id}`}>{c.title}</Link></td>
            <td className="small">{c.host_name || "None"}</td>
            <td className="small">{fmtTime(c.updated_at)}</td>
            <td><button className="btn ghost small danger-text" onClick={async () => {
              if (!confirm(`Delete ${name}'s chat "${c.title}"?\n\nIt can't be recovered. The audit log records the deletion.`)) return;
              await api(`/api/conversations/${c.id}`, { method: "DELETE" });
              load(); onChange();
            }}>Delete</button></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function SignIn() {
  const [s, setS] = useState<any>(null);
  const [secret, setSecret] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  useEffect(() => { api("/api/admin/sso").then(setS); }, []);
  if (!s) return <div className="page muted">Loading…</div>;
  const save = async () => {
    setErr(""); setMsg("");
    try {
      setS(await api("/api/admin/sso", { method: "PUT", body: { ...s, client_secret: secret } }));
      setSecret("");
      setMsg("Saved.");
    } catch (e: any) { setErr(e.message); }
  };
  return (
    <div className="page narrow">
      <div className="page-head"><h1>Sign-in</h1></div>
      <div className="card">
        <h3>Microsoft Entra ID</h3>
        <div className="small">Register an app in Entra (Microsoft Entra admin center &gt; App registrations), single tenant, with this
          redirect URI as a <b>Web</b> platform redirect. Create app roles <code>Tether.Admin</code>, <code>Tether.Operator</code> and
          <code> Tether.Viewer</code>, and assign people or groups to them.</div>
        <label>Redirect URI<input readOnly value={s.redirect_uri} onFocus={(e) => e.target.select()} /></label>
        {s.source === "env" && <div className="warn small">These values come from ENTRA_* in .env. Saving here moves them into the app; you can then remove them from .env.</div>}
        <div className="grid2">
          <label>Directory (tenant) ID<input value={s.tenant_id} onChange={(e) => setS({ ...s, tenant_id: e.target.value })} placeholder="00000000-0000-0000-0000-000000000000" /></label>
          <label>Application (client) ID<input value={s.client_id} onChange={(e) => setS({ ...s, client_id: e.target.value })} /></label>
        </div>
        <label>Client secret {s.has_client_secret ? <span className="pill green">stored</span> : <span className="pill">not set</span>}
          <input type="password" autoComplete="off" value={secret} onChange={(e) => setSecret(e.target.value)} placeholder={s.has_client_secret ? "Blank keeps the stored secret" : "The secret's Value, not its ID"} />
        </label>
        <label className="check"><input type="checkbox" checked={s.enabled} onChange={(e) => setS({ ...s, enabled: e.target.checked })} /> Show “Sign in with Microsoft”</label>
        <label>Password sign-in while Microsoft sign-in is on
          <select value={s.password_login} onChange={(e) => setS({ ...s, password_login: e.target.value })}>
            <option value="all">Everyone may still use a Tether password</option>
            <option value="admins">Admins only (break-glass)</option>
          </select>
        </label>
        <div className="muted small">Two-factor for password accounts is {s.require_mfa ? "required" : "optional"} (REQUIRE_MFA in .env).</div>
        {err && <div className="error">{err}</div>}
        <div className="row gap"><button className="btn primary" onClick={save}>Save</button><span className="ok small">{msg}</span></div>
      </div>
    </div>
  );
}

function AgentSettings() {
  const [s, setS] = useState<any>(null);
  const [patterns, setPatterns] = useState("");
  const [search, setSearch] = useState<any>(null);
  const [testing, setTesting] = useState(false);
  const [tested, setTested] = useState<{ ok: boolean; text: string } | null>(null);
  const [msg, setMsg] = useState("");
  useEffect(() => {
    api("/api/settings").then((r) => { setS(r); setPatterns((r.always_confirm || []).join("\n")); });
    api("/api/admin/search").then(setSearch);
  }, []);
  const saveSearch = async () => setSearch(await api("/api/admin/search", { method: "PUT", body: {
    engine: search.engine, searxng_url: search.searxng_url, brave_key: search.brave_key || null } }));
  const testSearch = async () => {
    setTesting(true);
    setTested(null);
    try {
      await saveSearch();
      const r = await api("/api/admin/search/test", { method: "POST" });
      setTested({ ok: true, text: `Works: ${r.results} results.` });
    } catch (e: any) { setTested({ ok: false, text: e.message }); }
    setTesting(false);
  };
  if (!s) return <div className="page muted">Loading…</div>;
  const save = async () => {
    const r = await api("/api/settings", { method: "PUT", body: {
      default_model: s.default_model || null, default_connection_id: s.default_model === "tether:auto" ? null : s.default_connection_id ?? null, auto_approve_readonly: s.auto_approve_readonly, enable_web_search: s.enable_web_search,
      web_search_max_uses: Number(s.web_search_max_uses), max_steps: Number(s.max_steps), command_timeout: Number(s.command_timeout),
      system_prompt_extra: s.system_prompt_extra, always_confirm: patterns.split("\n").map((p) => p.trim()).filter(Boolean),
      auto_models: s.auto_models?.fast && s.auto_models?.strong ? s.auto_models : null, compact_at: Number(s.compact_at),
      compact_tokens: Math.round(Number(s.compact_tokens)), output_chars: Math.round(Number(s.output_chars)),
      session_idle_minutes: Math.round(Number(s.session_idle_minutes)), session_max_hours: Math.round(Number(s.session_max_hours)),
      allow_persistent_sessions: !!s.allow_persistent_sessions,
    } }).catch((e) => { setMsg(""); alert(e.message); return null; });
    if (!r) return;
    setS(r);
    if (search) try { await saveSearch(); } catch (e: any) { setMsg(""); alert(e.message); return; }
    setMsg("Saved.");
    setTimeout(() => setMsg(""), 2500);
  };
  return (
    <div className="page narrow">
      <div className="page-head"><h1>Agent settings</h1></div>
      <div className="card">
        <h3>Models</h3>
        <label>Default model for new chats<ModelSelect sharedOnly value={s.default_model || ""} connectionId={s.default_connection_id}
          onChange={(m, c) => setS({ ...s, default_model: m, default_connection_id: c })} /></label>
        <p className="muted small">With none picked, a new chat starts on the first model of the first connection its person can use.</p>
      </div>
      <div className="card">
        <h3>Web search</h3>
        <label className="check"><input type="checkbox" checked={!!s.enable_web_search} onChange={(e) => setS({ ...s, enable_web_search: e.target.checked })} /> Allow web search (off in each chat until turned on there)</label>
        <label>Web searches per message<input type="number" min={1} max={10} value={s.web_search_max_uses} onChange={(e) => setS({ ...s, web_search_max_uses: e.target.value })} /></label>
        {search && <>
          <label>Search with
            <select value={search.engine} onChange={(e) => setSearch({ ...search, engine: e.target.value })}>
              {Object.entries(search.engines as Record<string, string>).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          </label>
          <p className="muted small">{search.engine === "model" ? "Works with Hatz AI and Anthropic connections only. The other two work with every provider."
            : search.engine === "searxng" ? "A search server you run yourself, free and without an account. The README shows how to add one next to Tether."
            : "Needs an API key from Brave. Searches are billed by Brave to that key."}</p>
          {search.engine === "searxng" && <label>SearXNG address<input value={search.searxng_url} placeholder="http://searxng:8080"
            onChange={(e) => setSearch({ ...search, searxng_url: e.target.value })} /></label>}
          {search.engine === "brave" && <label>Brave Search API key<input type="password" autoComplete="off" value={search.brave_key || ""}
            placeholder={search.has_key ? "Saved. Type a new one to replace it" : ""} onChange={(e) => setSearch({ ...search, brave_key: e.target.value })} /></label>}
          {search.engine !== "model" && <div className="row gap"><button className="btn" disabled={testing} onClick={testSearch}>{testing ? "Searching…" : "Save and test search"}</button>
            {tested && <span className={"small " + (tested.ok ? "ok" : "danger-text")} role="status">{tested.text}</span>}</div>}
        </>}
      </div>
      <div className="card">
        <h3>Tether Auto</h3>
        <p className="muted small">Pair a fast model with a strong one and people can pick <b>Tether Auto</b> in any chat. This is Tether's
          own switch, separate from any provider's "auto" model (Hatz has one; you can use it as either model here). A turn starts on the fast
          model for quick questions and on the strong one for diagnosis or change work; the strong model takes over when a command fails or is
          denied, and always plans changes. If one model errors, the other answers. Both come from shared connections.</p>
        <div className="grid2">
          <label>Fast model<ModelSelect sharedOnly allowAuto={false} value={s.auto_models?.fast?.model || "Pick a model"} connectionId={s.auto_models?.fast?.connection_id}
            onChange={(m, c) => setS({ ...s, auto_models: { ...(s.auto_models || {}), fast: { model: m, connection_id: c } } })} /></label>
          <label>Strong model<ModelSelect sharedOnly allowAuto={false} value={s.auto_models?.strong?.model || "Pick a model"} connectionId={s.auto_models?.strong?.connection_id}
            onChange={(m, c) => setS({ ...s, auto_models: { ...(s.auto_models || {}), strong: { model: m, connection_id: c } } })} /></label>
        </div>
        {s.auto_models && <div><button className="btn ghost small" onClick={() => setS({ ...s, auto_models: null })}>Turn Tether Auto off</button></div>}
      </div>
      <div className="card">
        <h3>Long chats and token use</h3>
        <label>Summarise the older part of a chat once it fills this share of the model's context window
          <select value={String(s.compact_at)} onChange={(e) => setS({ ...s, compact_at: e.target.value })}>
            {[0.5, 0.6, 0.7, 0.8, 0.9].map((v) => <option key={v} value={String(v)}>{Math.round(v * 100)}%</option>)}
          </select>
        </label>
        <div className="grid2">
          <label>…or once the model reads this many tokens per step<input type="number" min={20000} max={2000000} step={10000} value={s.compact_tokens}
            onChange={(e) => setS({ ...s, compact_tokens: e.target.value })} /></label>
          <label>Most characters of one command's output the model gets<input type="number" min={4000} max={60000} step={1000} value={s.output_chars}
            onChange={(e) => setS({ ...s, output_chars: e.target.value })} /></label>
        </div>
        <p className="muted small">Longer output reaches the model as its start and end; people can open all of it in the chat.</p>
        <p className="muted small">The summary keeps the request, findings, changes made and open questions; the full chat stays visible to
          people. Anyone can also type /compact in a chat.</p>
      </div>
      <div className="card">
        <h3>Server sessions</h3>
        <div className="grid2">
          <label>Close after this many minutes without commands, unless the engineer picks another time<input type="number" min={5} max={10080} value={s.session_idle_minutes}
            onChange={(e) => setS({ ...s, session_idle_minutes: e.target.value })} /></label>
          <label>Close after this many hours no matter what (also the longest timeout an engineer can pick)<input type="number" min={1} max={168} value={s.session_max_hours}
            onChange={(e) => setS({ ...s, session_max_hours: e.target.value })} /></label>
        </div>
        <label className="check"><input type="checkbox" checked={!!s.allow_persistent_sessions} onChange={(e) => setS({ ...s, allow_persistent_sessions: e.target.checked })} /> Allow sessions that stay open until someone ends them</label>
        <p className="muted small">These have neither limit and reconnect by themselves after a network drop or a Tether update. Until one is ended, Tether can
          run commands on that server, usually as an administrator. Turning this off puts open ones back on the limits above.</p>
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
      <div className="row gap"><button className="btn primary" onClick={save}>Save settings</button><span className="ok">{msg}</span></div>
    </div>
  );
}
