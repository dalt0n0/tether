import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, fmtDur, LiveSession } from "../api";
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
  const [join, setJoin] = useState<Join | null>(null);
  const [label, setLabel] = useState("");
  const [copied, setCopied] = useState(false);
  const [err, setErr] = useState("");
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
    const s = await api<LiveSession[]>("/api/sessions");
    if (s[0]) skew.current = s[0].now - Date.now() / 1000;
    for (const x of s) {
      if (!seen.current.has(x.host_id) && join) setJustJoined(x.name);
    }
    seen.current = new Set(s.map((x) => x.host_id));
    setLive(s);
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
                <b className={"tnum " + (join.expires_at - srvNow < 60 ? "danger-text" : "")}>{join.expires_at > srvNow ? fmtDur(join.expires_at - srvNow) : "expired"}</b>.</li>
              <li>Keep the window open while you work. The session ends after {join.idle_minutes} minutes without commands, after {join.max_hours} hours at most, when the window is closed, or on Ctrl+C.</li>
            </ol>
            <div className="cmdbox">
              <code>{join.command}</code>
              <button className="btn small" onClick={() => { navigator.clipboard.writeText(join.command); setCopied(true); setTimeout(() => setCopied(false), 1500); }}>
                {copied ? "Copied" : "Copy"}
              </button>
            </div>
            {justJoined ? <div className="ok small">{justJoined} connected.</div> : join.expires_at > srvNow && <div className="muted small">Waiting for the server to connect…</div>}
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
              <div className="top">
                <span className={"seg-line" + (s.busy ? " busy" : "")} />
                <b>{s.name}</b>
                {s.info.Elevated === true || s.info.Elevated === "True" ? <span className="pill green">admin</span> : <span className="pill warn">not elevated</span>}
                {s.busy && <span className="pill green pulse">running</span>}
              </div>
              <div className="muted small">{s.info.OS} · {s.info.User}</div>
              <div className="muted small">From {s.peer} · started by {s.started_by} · {fmtDur(srvNow - s.connected_at)} ago</div>
              <div className="small">
                Closes when idle in <b className={"tnum " + (idleLeft < 300 ? "danger-text" : "")}>{s.busy ? "running now" : fmtDur(idleLeft)}</b>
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

    </div>
  );
}
