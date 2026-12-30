import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, fmtDur, LiveSession } from "../api";
import { useMe } from "../me";
import TimeoutSelect, { minutes, useLimits } from "../components/TimeoutSelect";

interface Join {
  code: string;
  command: string;
  expires_at: number;
  idle_minutes: number;
  max_hours: number;
}
interface Waiting { host_id: number; name: string; started_by: string; last_seen: number; gives_up_at: number; now: number }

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
  const limits = useLimits();
  const [idle, setIdle] = useState<number | null>(null); // null: the default
  const [waiting, setWaiting] = useState<Waiting[]>([]);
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
    const [s, w] = await Promise.all([api<LiveSession[]>("/api/sessions"), api<Waiting[]>("/api/sessions/waiting")]);
    const at = s[0]?.now ?? w[0]?.now;
    if (at) skew.current = at - Date.now() / 1000;
    setWaiting(w);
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
      setJoin(await api<Join>("/api/join-codes", { body: { label, idle_minutes: idle } }));
    } catch (e: any) {
      setErr(e.message);
    }
  };
  const change = async (s: LiveSession, n: number) => {
    if (n === 0 && !confirm(`Keep ${s.name} open until you end it? Tether can run commands there for as long as its PowerShell window is open.`)) return;
    try {
      await api(`/api/hosts/${s.host_id}/session-limit`, { method: "PUT", body: { idle_minutes: n } });
    } catch (e: any) {
      alert(e.message);
    }
    load();
  };
  const end = async (s: { host_id: number; name: string }, question: string) => {
    if (!confirm(question)) return;
    await api(`/api/hosts/${s.host_id}/disconnect`, { method: "POST" });
    load();
  };
  const srvNow = now + skew.current;

  return (
    <div className="page">
      <div className="page-head">
        <h1>Sessions</h1>
        <span className="muted">Servers join by running a one-time command in an elevated PowerShell window. Nothing is installed and no credentials are stored.</span>
      </div>

      {can("operator") && <div className="card">
        <div className="row gap wrap">
          <b>Connect a server</b>
          <input className="grow" style={{ maxWidth: 360 }} placeholder="Name (optional, defaults to the computer name)" value={label} onChange={(e) => setLabel(e.target.value)} />
          {limits && <TimeoutSelect label="Timeout for this session" limits={limits} value={idle ?? limits.idle_minutes} onChange={(n) => { setIdle(n); setJoin(null); }} />}
          <button className="btn primary" onClick={newCode}>{join ? "New command" : "Create connect command"}</button>
        </div>
        {err && <div className="error">{err}</div>}
        {join && (
          <div className="join">
            <ol className="small">
              <li>On the server, open <b>PowerShell as administrator</b>.</li>
              <li>Paste and run this command. It works once and expires in{" "}
                <b className={"tnum " + (join.expires_at - srvNow < 60 ? "danger-text" : "")}>{join.expires_at > srvNow ? fmtDur(join.expires_at - srvNow) : "expired"}</b>.</li>
              {join.idle_minutes
                ? <li>Keep the window open while you work. The session ends after {minutes(join.idle_minutes)} without commands, after {minutes(join.max_hours * 60)} at most, when the window is closed, or on Ctrl+C.</li>
                : <li>Leave the window open. The session has no time limit and reconnects by itself if the connection drops. It ends when you end it here, when the window is closed, or when the server restarts or its user signs out.</li>}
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
          const idleLeft = (s.idle_closes_at ?? 0) - srvNow;
          return (
            <div key={s.host_id} className="card session">
              <div className="top">
                <span className={"seg-line" + (s.busy ? " busy" : "")} />
                <b>{s.name}</b>
                {s.info.Elevated === true || s.info.Elevated === "True" ? <span className="pill green">admin</span> : <span className="pill">not elevated</span>}
                {s.busy && <span className="pill green pulse">running</span>}
              </div>
              <div className="muted small">{s.info.OS} · {s.info.User}</div>
              <div className="muted small">From {s.peer} · started by {s.started_by} · {fmtDur(srvNow - s.connected_at)} ago</div>
              <div className="small">
                {s.idle_closes_at === null ? "Stays open until you end it" : <>
                  Closes when idle in <b className={"tnum " + (idleLeft < 300 ? "danger-text" : "")}>{s.busy ? "running now" : fmtDur(idleLeft)}</b>
                  <span className="muted"> (hard limit {fmtDur((s.max_closes_at ?? 0) - srvNow)})</span></>}
              </div>
              {can("operator") && limits && <TimeoutSelect label={`Timeout for ${s.name}`} limits={limits} value={s.idle_minutes} onChange={(n) => change(s, n)} />}
              {can("operator") && <div className="row gap">
                <button className="btn primary small" onClick={() => nav(`/chat?host=${s.host_id}`)}>Troubleshoot</button>
                <button className="btn small" onClick={() => nav(`/console/${s.host_id}`)}>Console</button>
                <span className="grow" />
                <button className="btn ghost small danger-text" onClick={() => end(s, `End the session on ${s.name}? The PowerShell window there will disconnect.`)}>End session</button>
              </div>}
            </div>
          );
        })}
      </div>

      {waiting.length > 0 && <>
        <h3>Reconnecting ({waiting.length})</h3>
        <p className="muted small">These lost their connection. They come back by themselves once the server can reach Tether, if the PowerShell window is still open there.</p>
        <div className="session-grid">
          {waiting.map((w) => (
            <div key={w.host_id} className="card session">
              <div className="top"><b>{w.name}</b></div>
              <div className="muted small">Last seen {fmtDur(srvNow - w.last_seen)} ago · started by {w.started_by} · stops trying in {fmtDur(w.gives_up_at - srvNow)}</div>
              {can("operator") && <div className="row gap"><span className="grow" />
                <button className="btn ghost small danger-text" onClick={() => end(w, `End the session on ${w.name}? It won't be able to reconnect.`)}>End session</button></div>}
            </div>
          ))}
        </div>
      </>}

    </div>
  );
}
