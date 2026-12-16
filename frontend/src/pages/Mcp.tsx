import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { useMe } from "../me";

interface Server {
  id: number;
  name: string;
  transport: "stdio" | "http";
  command: string | null;
  args: string[];
  url: string | null;
  enabled: boolean;
  has_env: boolean;
  has_headers: boolean;
  auth_type: "none" | "headers" | "oauth";
  oauth_scope: string | null;
  oauth_client_id: string | null;
  has_client_secret: boolean;
  oauth: { signed_in: boolean; registered_client: boolean; client_id: string | null } | null;
  status: string;
  error: string;
  auth_url: string;
  tools: { name: string; description: string; read_only: boolean }[];
}

const EXAMPLES = [
  { name: "fetch", transport: "stdio", command: "uvx", args: "mcp-server-fetch", auth_type: "none" },
  { name: "filesystem", transport: "stdio", command: "npx", args: "-y @modelcontextprotocol/server-filesystem /data/files", auth_type: "none" },
  { name: "oauth-server", transport: "http", url: "https://mcp.example.com/mcp", auth_type: "oauth" },
  { name: "api-key-server", transport: "http", url: "https://mcp.example.com/mcp", auth_type: "headers" },
];

const STATUS: Record<string, [string, string]> = {
  ready: ["green", "connected"],
  needs_auth: ["warn", "sign-in needed"],
  starting: ["blue", "starting"],
  error: ["red", "error"],
  stopped: ["", "stopped"],
};

export default function McpPage({ scope = "shared", embedded = false }: { scope?: "shared" | "personal"; embedded?: boolean }) {
  const { can } = useMe();
  const personal = scope === "personal";
  const isAdmin = personal ? can("operator") : can("admin"); // may manage the servers in this list
  const [shared, setShared] = useState<Server[]>([]);
  const [servers, setServers] = useState<Server[]>([]);
  const [edit, setEdit] = useState<any>(null);
  const [err, setErr] = useState("");
  const [open, setOpen] = useState<number | null>(null);
  const [redirectUri, setRedirectUri] = useState("");
  const [copied, setCopied] = useState(false);
  const poll = useRef<number | null>(null);

  const load = () => api<Server[]>(`/api/mcp?scope=${scope}`).then(setServers);
  useEffect(() => {
    load();
    if (personal) api<Server[]>("/api/mcp?scope=shared").then(setShared);
    api("/api/mcp/oauth/redirect-uri").then((r) => setRedirectUri(r.redirect_uri));
  }, []);
  // While a sign-in is pending, refresh until it completes.
  useEffect(() => {
    const waiting = servers.some((s) => s.status === "needs_auth" || s.status === "starting");
    if (waiting && !poll.current) poll.current = window.setInterval(load, 2000);
    if (!waiting && poll.current) {
      clearInterval(poll.current);
      poll.current = null;
    }
  }, [servers]);
  useEffect(() => () => { if (poll.current) clearInterval(poll.current); }, []);

  const save = async () => {
    setErr("");
    const parseKV = (s: string) => s.trim() ? Object.fromEntries(s.split("\n").filter(Boolean).map((l) => {
      const i = l.indexOf("=");
      return [l.slice(0, i).trim(), l.slice(i + 1).trim()];
    })) : null;
    const body = {
      name: edit.name, transport: edit.transport, command: edit.command || null,
      args: (edit.args || "").match(/(?:[^\s"]+|"[^"]*")+/g)?.map((a: string) => a.replace(/^"|"$/g, "")) || [],
      url: edit.url || null, env: parseKV(edit.env || ""), headers: parseKV(edit.headers || ""), enabled: edit.enabled ?? true,
      auth_type: edit.transport === "http" ? edit.auth_type || "none" : "none",
      oauth_client_id: edit.oauth_client_id || null, oauth_client_secret: edit.oauth_client_secret || null,
      oauth_scope: edit.oauth_scope || null,
    };
    try {
      const r = await api(edit.id ? `/api/mcp/${edit.id}` : `/api/mcp?scope=${scope}`, { method: edit.id ? "PUT" : "POST", body });
      setEdit(null);
      const list = await api<Server[]>(`/api/mcp?scope=${scope}`);
      setServers(list);
      const s = list.find((x) => x.id === (edit.id || r.id));
      if (s?.status === "needs_auth" && s.auth_url) window.open(s.auth_url, "_blank", "noopener");
    } catch (e: any) {
      setErr(e.message);
    }
  };

  const signInAgain = async (s: Server) => {
    if (!confirm(`Sign out of ${s.name} and sign in again?`)) return;
    const r = await api(`/api/mcp/${s.id}/oauth/reset`, { method: "POST" });
    await load();
    if (r.auth_url) window.open(r.auth_url, "_blank", "noopener");
  };

  return (
    <div className={embedded ? "" : "page"}>
      <div className="page-head">
        {!embedded && <h1>{personal ? "My MCP servers" : "Shared MCP servers"}</h1>}
        <span className="muted">{personal
          ? "Remote MCP servers only your chats can use, signed in with your own account."
          : "Everyone's agent can use these. People can add their own under Settings."} Tools not marked read-only need approval in Approve mode.</span>
        <span className="grow" />
        {isAdmin && <button className="btn primary" onClick={() => setEdit({ transport: "http", auth_type: "oauth", enabled: true })}>+ Add server</button>}
      </div>
      {!servers.length && <div className="card muted">{personal ? "You haven't added any MCP servers." : "No shared MCP servers."}</div>}
      {servers.map((s) => {
        const [cls, label] = STATUS[s.status] || ["", s.status];
        return (
          <div key={s.id} className="card">
            <div className="row gap wrap">
              <span className={"status-dot" + (s.status === "ready" ? " on" : s.status === "error" ? " bad" : s.status === "needs_auth" ? " busy" : "")} />
              <b>{s.name}</b>
              <span className="pill">{s.transport}</span>
              {s.auth_type === "oauth" && <span className="pill blue">OAuth{s.oauth?.signed_in ? " · signed in" : ""}</span>}
              {s.auth_type === "headers" && <span className="pill">API key / headers</span>}
              <span className={"pill " + cls}>{label}</span>
              <span className="muted small grow">{s.transport === "stdio" ? `${s.command} ${s.args.join(" ")}` : s.url}</span>
              <span className="muted small">{s.tools.length} tools</span>
              {isAdmin && s.status === "needs_auth" && s.auth_url && (
                <a className="btn primary small" href={s.auth_url} target="_blank" rel="noopener">Sign in</a>
              )}
              <button className="btn ghost small" onClick={() => setOpen(open === s.id ? null : s.id)}>{open === s.id ? "Hide" : "Tools"}</button>
              {isAdmin && <>
              <button className="btn ghost small" onClick={() => api(`/api/mcp/${s.id}/restart`, { method: "POST" }).then(load)}>Restart</button>
              {s.auth_type === "oauth" && <button className="btn ghost small" onClick={() => signInAgain(s)}>Re-authenticate</button>}
              <button className="btn ghost small" onClick={() => setEdit({ ...s, args: s.args.join(" "), env: "", headers: "", oauth_client_secret: "" })}>Edit</button>
              <button className="btn ghost small danger-text" onClick={async () => { if (confirm(`Remove ${s.name}?`)) { await api(`/api/mcp/${s.id}`, { method: "DELETE" }); load(); } }}>Delete</button>
              </>}
            </div>
            {s.status === "needs_auth" && (
              <div className="warn small">Open “Sign in”, approve access at the provider, and this page updates when the sign-in completes.</div>
            )}
            {s.error && <div className="error small">{s.error}</div>}
            {open === s.id && (
              <table className="table">
                <tbody>
                  {s.tools.map((t) => (
                    <tr key={t.name}><td><code>{t.name}</code></td><td>{t.read_only ? <span className="pill green">read-only</span> : <span className="pill">may write</span>}</td><td className="muted small">{t.description}</td></tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        );
      })}

      {personal && shared.length > 0 && <>
        <h3>Shared with everyone</h3>
        <div className="card flush">
          <table className="table">
            <tbody>
              {shared.map((s) => (
                <tr key={s.id}><td><b>{s.name}</b></td><td><span className={"pill " + (STATUS[s.status]?.[0] || "")}>{STATUS[s.status]?.[1] || s.status}</span></td>
                  <td className="muted small">{s.tools.length} tools</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      </>}

      {edit && (
        <div className="modal-bg" onClick={() => setEdit(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h3>{edit.id ? `Edit ${edit.name}` : "Add MCP server"}</h3>
            {!edit.id && (
              <div className="row gap wrap small">
                <span className="muted">Examples:</span>
                {EXAMPLES.filter((x) => !personal || x.transport === "http").map((x) => <button key={x.name} className="btn ghost small" onClick={() => setEdit({ ...edit, ...x })}>{x.name}</button>)}
              </div>
            )}
            <div className="grid2">
              <label>Name<input value={edit.name || ""} onChange={(e) => setEdit({ ...edit, name: e.target.value })} placeholder="rmm" /></label>
              <label>Transport
                <select value={edit.transport} disabled={personal} onChange={(e) => setEdit({ ...edit, transport: e.target.value })}>
                  <option value="http">Remote (streamable HTTP)</option>
                  {!personal && <option value="stdio">Local process (stdio, runs in the container)</option>}
                </select>
              </label>
            </div>
            {edit.transport === "stdio" ? (
              <>
                <div className="grid2">
                  <label>Command<input value={edit.command || ""} onChange={(e) => setEdit({ ...edit, command: e.target.value })} placeholder="npx / uvx / python" /></label>
                  <label>Arguments<input value={edit.args || ""} onChange={(e) => setEdit({ ...edit, args: e.target.value })} /></label>
                </div>
                <label>Environment (KEY=value per line, stored encrypted{edit.has_env ? "; leave blank to keep" : ""})
                  <textarea rows={3} value={edit.env || ""} onChange={(e) => setEdit({ ...edit, env: e.target.value })} />
                </label>
              </>
            ) : (
              <>
                <label>Server URL<input value={edit.url || ""} onChange={(e) => setEdit({ ...edit, url: e.target.value })} placeholder="https://…/mcp" /></label>
                <label>Authentication
                  <select value={edit.auth_type || "none"} onChange={(e) => setEdit({ ...edit, auth_type: e.target.value })}>
                    <option value="oauth">OAuth (auto-discovered sign-in)</option>
                    <option value="headers">API key / custom headers</option>
                    <option value="none">None</option>
                  </select>
                </label>
                {edit.auth_type === "oauth" && (
                  <div className="card inset">
                    <div className="small">
                      Tether finds the sign-in server from the MCP server itself (protected-resource and authorization-server
                      metadata) and registers itself as a client automatically. After saving, a sign-in tab opens.
                    </div>
                    <label>Redirect URI (add this to the provider's app if it asks for one)
                      <div className="row gap">
                        <input readOnly value={redirectUri} />
                        <button className="btn small" onClick={() => { navigator.clipboard.writeText(redirectUri); setCopied(true); setTimeout(() => setCopied(false), 1500); }}>
                          {copied ? "Copied" : "Copy"}
                        </button>
                      </div>
                    </label>
                    <details open={!!edit.oauth_client_id}>
                      <summary className="small">The provider doesn't allow automatic registration (use your own client ID)</summary>
                      <div className="muted small">Create an app at the provider with the redirect URI above, then enter its ID here.</div>
                      <div className="grid2">
                        <label>Client ID<input value={edit.oauth_client_id || ""} onChange={(e) => setEdit({ ...edit, oauth_client_id: e.target.value })} /></label>
                        <label>Client secret{edit.has_client_secret ? " (stored, blank keeps it)" : " (if any)"}
                          <input type="password" value={edit.oauth_client_secret || ""} onChange={(e) => setEdit({ ...edit, oauth_client_secret: e.target.value })} />
                        </label>
                      </div>
                    </details>
                    <label>Scopes (optional, space separated; blank uses what the server advertises)
                      <input value={edit.oauth_scope || ""} onChange={(e) => setEdit({ ...edit, oauth_scope: e.target.value })} placeholder="e.g. monitoring management offline_access" />
                    </label>
                  </div>
                )}
                {edit.auth_type === "headers" && (
                  <label>Headers (Name=value per line, stored encrypted{edit.has_headers ? "; leave blank to keep" : ""})
                    <textarea rows={3} value={edit.headers || ""} onChange={(e) => setEdit({ ...edit, headers: e.target.value })} placeholder="Authorization=Bearer …" />
                  </label>
                )}
              </>
            )}
            <label className="check"><input type="checkbox" checked={edit.enabled ?? true} onChange={(e) => setEdit({ ...edit, enabled: e.target.checked })} /> Enabled</label>
            {err && <div className="error">{err}</div>}
            <div className="row gap">
              <button className="btn primary" onClick={save}>{edit.auth_type === "oauth" && edit.transport === "http" ? "Save & sign in" : "Save & start"}</button>
              <button className="btn ghost" onClick={() => setEdit(null)}>Cancel</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
