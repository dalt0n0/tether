import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, fmtDur, fmtTime, Host, LiveSession, Mode } from "../api";
import { useMe } from "../me";

interface Join {
  code: string;
  command: string;
  expires_at: number;
  idle_minutes: number;
  max_hours: number;
}

function useNow() {
  const [now, setNow] = useState(Date.now() / 1000);
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(t);
  }, []);
  return now;
}

export default function Sessions() {
  const { can } = useMe();
  const nav = useNavigate();
  const now = useNow();
  const [live, setLive] = useState<LiveSession[]>([]);
  const [hosts, setHosts] = useState<Host[]>([]);
  const [join, setJoin] = useState<Join | null>(null);
  const [label, setLabel] = useState("");
  const [copied, setCopied] = useState(false);
  const [err, setErr] = useState("");
  const [edit, setEdit] = useState<Host | null>(null);
  const skew = useRef(0); // server clock minus browser clock
  const seen = useRef<Set<number>>(new Set());
  const [justJoined, setJustJoined] = useState<string>("");
  const [params, setParams] = useSearchParams();
  useEffect(() => {
    const n = params.get("new");
    if (n !== null) {
      setParams({}, { replace: true });
      setJustJoined("");
      api<Join>("/api/join-codes", { body: { label: n.trim() } }).then(setJoin).catch((e) => setErr(e.message));
    }
  }, [params]);

  const load = async () => {
    const [s, h] = await Promise.all([api<LiveSession[]>("/api/sessions"), api<Host[]>("/api/hosts")]);
    if (s[0]) skew.current = s[0].now - Date.now() / 1000;
    for (const x of s) {
      if (!seen.current.has(x.host_id) && join) setJustJoined(x.name);
    }
    seen.current = new Set(s.map((x) => x.host_id));
    setLive(s);
    setHosts(h);
  };
  useEffect(() => {
    load();
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [join]);

  const newCode = async () => {
    setErr("");
    setJustJoined("");
    try {
      setJoin(await api<Join>("/api/join-codes", { body: { label } }));
    } catch (e: any) {
      setErr(e.message);
    }
  };
  const srvNow = now + skew.current;
  const startChat = async (hid: number) => {
    const c = await api("/api/conversations", { body: { host_id: hid } });
    nav(`/chat/${c.id}`);
  };

  return (
    <div className="page">
      <div className="page-head">
        <h1>Sessions</h1>
        <span className="muted">Servers join by running a one-time command in an elevated PowerShell window. Nothing is installed and no credentials are stored.</span>
      </div>

      {can("operator") && <div className="card">
        <div className="row gap wrap">
          <b>Connect a server</b>
          <input className="grow" style={{ maxWidth: 280 }} placeholder="Name (optional, defaults to the computer name)" value={label} onChange={(e) => setLabel(e.target.value)} />
          <button className="btn primary" onClick={newCode}>{join ? "New command" : "Create connect command"}</button>
        </div>
        {err && <div className="error">{err}</div>}
        {join && (
          <div className="join">
            <ol className="small">
              <li>On the server, open <b>PowerShell as administrator</b>.</li>
              <li>Paste and run this command. It works once and expires in{" "}
                <b className={join.expires_at - srvNow < 60 ? "danger-text" : ""}>{join.expires_at > srvNow ? fmtDur(join.expires_at - srvNow) : "expired"}</b>.</li>
              <li>Keep the window open while you work. The session ends after {join.idle_minutes} minutes without commands, after {join.max_hours} hours at most, when the window is closed, or on Ctrl+C.</li>
            </ol>
            <div className="cmdbox">
              <code>{join.command}</code>
              <button className="btn small" onClick={() => { navigator.clipboard.writeText(join.command); setCopied(true); setTimeout(() => setCopied(false), 1500); }}>
                {copied ? "Copied" : "Copy"}
              </button>
            </div>
            {justJoined ? <div className="ok small">✓ {justJoined} connected.</div> : join.expires_at > srvNow && <div className="muted small">Waiting for the server to connect…</div>}
          </div>
        )}
      </div>}

      <h3>Open sessions ({live.length})</h3>
      {!live.length && <div className="card muted">No servers are connected right now.</div>}
      <div className="session-grid">
        {live.map((s) => {
          const idleLeft = s.idle_closes_at - srvNow;
          return (
            <div key={s.host_id} className="card session">
              <div className="row gap">
                <span className={"status-dot " + (s.busy ? "busy" : "on")} />
                <b>{s.name}</b>
                {s.info.Elevated === true || s.info.Elevated === "True" ? <span className="pill green">admin</span> : <span className="pill warn">not elevated</span>}
                {s.busy && <span className="pill blue">running</span>}
              </div>
              <div className="muted small">{s.info.OS} · {s.info.User}</div>
              <div className="muted small">From {s.peer} · started by {s.started_by} · {fmtDur(srvNow - s.connected_at)} ago</div>
              <div className="small">
                Closes when idle in <b className={idleLeft < 300 ? "danger-text" : ""}>{s.busy ? "—" : fmtDur(idleLeft)}</b>
                <span className="muted"> (hard limit {fmtDur(s.max_closes_at - srvNow)})</span>
              </div>
              {can("operator") && <div className="row gap">
                <button className="btn primary small" onClick={() => startChat(s.host_id)}>Troubleshoot</button>
                <button className="btn small" onClick={() => nav(`/console/${s.host_id}`)}>Console</button>
                <span className="grow" />
                <button className="btn ghost small danger-text" onClick={async () => {
                  if (confirm(`End the session on ${s.name}? The PowerShell window there will disconnect.`)) {
                    await api(`/api/hosts/${s.host_id}/disconnect`, { method: "POST" });
                    load();
                  }
                }}>End session</button>
              </div>}
            </div>
          );
        })}
      </div>

      <h3>Known servers</h3>
      <div className="card flush">
        <table className="table">
          <thead><tr><th>Name</th><th>OS</th><th>Tags</th><th>Default mode</th><th>Last seen</th><th /></tr></thead>
          <tbody>
            {hosts.map((h) => (
              <tr key={h.id}>
                <td><span className={"status-dot" + (h.connected ? " on" : "")} /> {h.name}<div className="muted small">{h.address}</div></td>
                <td className="small">{h.last_info?.OS}</td>
                <td className="small">{h.tags}</td>
                <td className="small">{h.default_mode || "-"}</td>
                <td className="small">{h.connected ? "connected" : h.last_seen ? fmtTime(h.last_seen) : "-"}</td>
                <td className="row gap">
                  {can("operator") && <button className="btn ghost small" onClick={() => setEdit(h)}>Edit</button>}
                  {can("admin") && <button className="btn ghost small danger-text" onClick={async () => {
                    if (confirm(`Forget ${h.name}? This ends its session if one is open.`)) {
                      await api(`/api/hosts/${h.id}`, { method: "DELETE" });
                      load();
                    }
                  }}>Forget</button>}
                </td>
              </tr>
            ))}
            {!hosts.length && <tr><td colSpan={6} className="muted">Servers appear here after they connect once.</td></tr>}
          </tbody>
        </table>
      </div>

      {edit && (
        <div className="modal-bg" onClick={() => setEdit(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h3>{edit.address}</h3>
            <label>Name<input value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /></label>
            <label>Tags<input value={edit.tags || ""} onChange={(e) => setEdit({ ...edit, tags: e.target.value })} placeholder="client-a, sql, prod" /></label>
            <label>Notes for the agent<textarea rows={4} value={edit.notes || ""} onChange={(e) => setEdit({ ...edit, notes: e.target.value })} placeholder="Role, known quirks, what not to touch…" /></label>
            <label>Default approval mode
              <select value={edit.default_mode || ""} onChange={(e) => setEdit({ ...edit, default_mode: (e.target.value || null) as Mode | null })}>
                <option value="">Use the global default</option>
                <option value="approve">Approve changes</option>
                <option value="auto">Auto</option>
                <option value="readonly">Read-only</option>
              </select>
            </label>
            <div className="row gap">
              <button className="btn primary" onClick={async () => {
                try {
                  await api(`/api/hosts/${edit.id}`, { method: "PUT", body: edit });
                  setEdit(null);
                  load();
                } catch (e: any) { alert(e.message); }
              }}>Save</button>
              <button className="btn ghost" onClick={() => setEdit(null)}>Cancel</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
